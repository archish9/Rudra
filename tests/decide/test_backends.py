"""Backend selection by capability: MLX, then torch, else None."""

import logging
import sys
import types
from types import SimpleNamespace

from rudra.decide import backends
from rudra.decide.backends import select_backend, select_backend_with_reason


class _Fake:
    def __init__(self, name: str) -> None:
        self.name = name

    def predict(self, state, questions, min_confidence):
        return {}


def _cfg(backend: str = "auto", **decide):
    return SimpleNamespace(decide=SimpleNamespace(backend=backend, **decide))


def test_select_prefers_mlx_when_usable(monkeypatch):
    monkeypatch.setattr(backends, "_try_mlx", lambda cfg: (_Fake("mlx"), None))
    monkeypatch.setattr(backends, "_try_torch", lambda cfg: (_Fake("torch"), None))
    assert select_backend(_cfg()).name == "mlx"


def test_select_falls_through_to_torch_when_no_mlx(monkeypatch):
    monkeypatch.setattr(backends, "_try_mlx", lambda cfg: (None, None))
    monkeypatch.setattr(backends, "_try_torch", lambda cfg: (_Fake("torch"), None))
    assert select_backend(_cfg()).name == "torch"


def test_select_returns_none_when_nothing_available(monkeypatch):
    monkeypatch.setattr(backends, "_try_mlx", lambda cfg: (None, None))
    monkeypatch.setattr(backends, "_try_torch", lambda cfg: (None, None))
    assert select_backend(_cfg()) is None


def test_off_and_single_backend_overrides(monkeypatch):
    monkeypatch.setattr(backends, "_try_mlx", lambda cfg: (_Fake("mlx"), None))
    monkeypatch.setattr(backends, "_try_torch", lambda cfg: (_Fake("torch"), None))
    assert select_backend(_cfg("off")) is None
    assert select_backend(_cfg("torch")).name == "torch"
    assert select_backend(_cfg("mlx")).name == "mlx"
    assert select_backend(SimpleNamespace()).name == "mlx"


def test_load_failure_means_not_this_backend(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("checkpoint download failed")

    monkeypatch.setattr(backends, "_importable", lambda module: True)
    monkeypatch.setattr(backends, "_load_mlx", boom)
    monkeypatch.setattr(backends, "_load_torch", boom)
    assert select_backend(_cfg()) is None


def test_mlx_predict_uses_the_gated_decide_call(monkeypatch):
    calls = {}
    values = {"q": {"noul": 0.1, "abstention": "passed"}}

    def fake_decide(agent, state, **kwargs):
        calls.update(kwargs)
        return types.SimpleNamespace(values=values)

    stub = types.ModuleType("laya_mlx")
    stub.decide = fake_decide
    monkeypatch.setitem(sys.modules, "laya_mlx", stub)

    out = backends._AgentBackend("mlx", object()).predict("s", {"q": {}}, 0.75)
    assert out is values
    assert calls["return_details"] is True and calls["min_confidence"] == 0.75


# --- the torch loader (OPEN-281) ---------------------------------------------
#
# The stub has the shape of laya 0.6.0's real entry point, `laya.load(
# model_id_or_path, device=...)` (laya/agent.py:2228). The stub it replaces had
# an `onnx_agent` attribute laya 0.6.0 does not have, which is how the broken call
# survived every test. tests/decide/test_laya_torch_contract.py checks the real
# signature wherever laya is installed.


def _torch_only(monkeypatch, load):
    """Make `laya` the stub below and `laya_mlx` absent (an ImportError)."""
    stub = types.ModuleType("laya")
    stub.load = load
    monkeypatch.setitem(sys.modules, "laya", stub)
    monkeypatch.setitem(sys.modules, "laya_mlx", None)


def _recording_load(calls, agent="AGENT"):
    def load(model_id_or_path=None, device=None, **kwargs):
        calls.append((model_id_or_path, device, kwargs))
        return agent

    return load


def test_torch_loads_the_configured_model_on_the_configured_device(monkeypatch):
    calls = []
    _torch_only(monkeypatch, _recording_load(calls))
    backend, why = select_backend_with_reason(_cfg(torch_model="org/yukti-rudra", device="cpu"))
    assert why is None
    assert backend.name == "torch"
    assert backend.model_id == "org/yukti-rudra"
    assert calls == [("org/yukti-rudra", "cpu", {})]


def test_device_auto_lets_laya_choose(monkeypatch):
    calls = []
    _torch_only(monkeypatch, _recording_load(calls))
    select_backend(_cfg(torch_model="m", device="auto"))
    assert calls == [("m", None, {})]


def test_torch_defaults_to_the_base_checkpoint(monkeypatch):
    calls = []
    _torch_only(monkeypatch, _recording_load(calls))
    backend = select_backend(_cfg())
    assert calls == [("convaiinnovations/laya", None, {})]
    assert backend.model_id == "convaiinnovations/laya"


def test_a_torch_load_failure_is_a_warning_with_the_reason(monkeypatch, caplog):
    def load(model_id_or_path=None, device=None, **kwargs):
        raise RuntimeError("weights missing")

    _torch_only(monkeypatch, load)
    with caplog.at_level(logging.DEBUG, logger="rudra.decide.backends"):
        backend, why = select_backend_with_reason(_cfg(torch_model="m"))
    assert backend is None
    assert "torch" in why and "RuntimeError" in why and "weights missing" in why
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings and "weights missing" in warnings[0].getMessage()


def test_an_uninstalled_build_is_not_a_failure(monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "laya", None)
    monkeypatch.setitem(sys.modules, "laya_mlx", None)
    with caplog.at_level(logging.DEBUG, logger="rudra.decide.backends"):
        assert select_backend_with_reason(_cfg()) == (None, None)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def _load_records(caplog):
    return [
        r.event
        for r in caplog.records
        if isinstance(getattr(r, "event", None), dict) and r.event.get("kind") == "decide_load"
    ]


def test_a_load_writes_what_it_loaded_where_and_how_long(monkeypatch, caplog):
    calls = []
    _torch_only(monkeypatch, _recording_load(calls, agent=SimpleNamespace(device="cuda")))
    with caplog.at_level(logging.DEBUG, logger="rudra.decide.backends"):
        select_backend(_cfg(torch_model="org/m"))
    (record,) = _load_records(caplog)
    assert record["ok"] is True
    assert record["backend"] == "torch"
    assert record["model_id"] == "org/m"
    assert record["device"] == "cuda"
    assert isinstance(record["seconds"], float)


def test_a_failed_load_writes_its_error(monkeypatch, caplog):
    def load(model_id_or_path=None, device=None, **kwargs):
        raise OSError("no space left")

    _torch_only(monkeypatch, load)
    with caplog.at_level(logging.DEBUG, logger="rudra.decide.backends"):
        select_backend(_cfg(torch_model="org/m"))
    (record,) = _load_records(caplog)
    assert record["ok"] is False
    assert record["error"] == "OSError: no space left"


# --- laya_installed: importability only, no laya needed ---------------------


def _fake_modules(monkeypatch, present: set[str]) -> None:
    for name in ("laya", "laya_mlx"):
        if name in present:
            monkeypatch.setitem(sys.modules, name, SimpleNamespace())
        else:
            monkeypatch.setitem(sys.modules, name, None)  # import raises ImportError


def test_laya_build_names_the_torch_build(monkeypatch):
    _fake_modules(monkeypatch, {"laya"})
    assert backends.laya_build(_cfg("auto")) == "torch"


def test_laya_installed_mlx_only(monkeypatch):
    _fake_modules(monkeypatch, {"laya_mlx"})
    assert backends.laya_installed(_cfg("auto")) is True
    assert backends.laya_installed(_cfg("mlx")) is True
    assert backends.laya_installed(_cfg("torch")) is False


def test_laya_installed_torch_only(monkeypatch):
    _fake_modules(monkeypatch, {"laya"})
    assert backends.laya_installed(_cfg("auto")) is True
    assert backends.laya_installed(_cfg("torch")) is True
    assert backends.laya_installed(_cfg("mlx")) is False


def test_laya_installed_neither(monkeypatch):
    _fake_modules(monkeypatch, set())
    for choice in ("auto", "mlx", "torch", "off"):
        assert backends.laya_installed(_cfg(choice)) is False


def test_off_still_requires_laya_installed(monkeypatch):
    _fake_modules(monkeypatch, {"laya"})
    assert backends.laya_installed(_cfg("off")) is True
    _fake_modules(monkeypatch, set())
    assert backends.laya_installed(_cfg("off")) is False


def test_laya_installed_never_loads(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("load called")

    monkeypatch.setitem(sys.modules, "laya_mlx", SimpleNamespace(load=boom))
    monkeypatch.setitem(sys.modules, "laya", SimpleNamespace(load=boom))
    assert backends.laya_installed(_cfg()) is True
