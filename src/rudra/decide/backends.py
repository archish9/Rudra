"""Capability-based backend selection for the decision layer.

Order is MLX, then torch, else None. Selection asks what can be imported and
loaded, never which OS this is. Every laya import lives inside the function
that needs it, so ``import rudra.decide`` works without laya installed.

The two builds (OPEN-281):

- ``mlx``: ``laya-mlx``, imported as ``laya_mlx``, Apple Silicon. Loads
  ``[decide] mlx_repo``.
- ``torch``: ``laya``, every other machine. Loads ``[decide] torch_model`` (a
  Hub repo id or a local checkpoint directory) through ``laya.load`` on
  ``[decide] device``. This backend was called ``onnx`` and called
  ``laya.onnx_agent()``, which laya 0.6.0 does not have, so it never loaded; laya's
  real ONNX runtime needs an exported ``.onnx`` graph that is published
  nowhere (scripts/evidence/open281-laya-linux-2026-12-31/). The config loader
  maps ``backend = "onnx"`` and ``onnx_model`` to these names.

A build that is not installed is not a failure; a build that is installed and
does not load is one, and says so: a WARNING, a ``decide_load`` record, and the
reason handed back to the caller, which puts it in front of the user.

``predict`` is synchronous and may block on a model forward pass; callers
decide about threading.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Protocol, runtime_checkable

log = logging.getLogger("rudra.decide.backends")

DEFAULT_MLX_REPO = "convaiinnovations/laya"
DEFAULT_TORCH_MODEL = "convaiinnovations/laya"

# The diagnostic record one backend load writes, loaded or not (CLAUDE.md §8a:
# a first load downloads ~850 MB, which is a number a "why is it slow" needs).
DECIDE_LOAD_KIND = "decide_load"


@runtime_checkable
class DecideBackend(Protocol):
    name: str
    model_id: str

    def predict(self, state: Any, questions: dict, min_confidence: float) -> dict: ...

    def load_calibration(self, path: str) -> None: ...

    def fit(self, rows, question_set: dict, out_dir): ...


class _AgentBackend:
    """Holds a loaded laya agent and delegates ``predict`` to it."""

    def __init__(self, name: str, agent: Any, model_id: str = "") -> None:
        self.name = name
        self._agent = agent
        self.model_id = model_id

    @property
    def device(self) -> str | None:
        """Where the model runs, as laya reports it (torch: ``cuda``/``cpu``); else None."""
        device = getattr(self._agent, "device", None)
        return None if device is None else str(device)

    def load_calibration(self, path: str) -> None:
        """Install a saved calibration onto the agent (temperatures/binning)."""
        self._agent.load_calibration(path)

    def fit(self, rows, question_set: dict, out_dir):
        """Fit calibration from labelled ``rows`` and save under ``out_dir``.

        Keeps the raw laya agent encapsulated: ``fit_calibration`` needs the
        agent itself (``fit_temperatures``/``save_calibration``), which only
        this wrapper holds.
        """
        from rudra.decide.fit import fit_calibration  # noqa: PLC0415 - avoid import cycle

        return fit_calibration(
            self._agent, rows, question_set, out_dir, backend=self.name, model_id=self.model_id
        )

    def predict(self, state: Any, questions: dict, min_confidence: float) -> dict:
        """Gated prediction: ``{qid: answer}`` with ``abstention`` populated.

        Plain ``agent.predict`` omits the ``abstention`` key, which the
        normalizer reads as abstain; only the gated ``decide`` carries it.
        """
        return self.predict_with_usage(state, questions, min_confidence)[0]

    def predict_with_usage(
        self, state: Any, questions: dict, min_confidence: float
    ) -> tuple[dict, dict | None]:
        """``predict``'s values, plus laya's own ``usage`` for the call (OPEN-238).

        laya cuts an over-long state to the room its question leaves and says
        so only here: ``state_tokens``, ``state_tokens_dropped`` and
        ``truncated_questions`` (laya-mlx 0.8.1 ``runtime.py:774-784``, carried
        on ``DecisionResult.usage``, ``structured.py:67``). ``None`` when the
        result carries no usage, which is "not measured", never "nothing
        dropped".
        """
        if self.name == "mlx":
            import laya_mlx

            result = laya_mlx.decide(
                self._agent,
                state,
                questions=questions,
                return_details=True,
                min_confidence=min_confidence,
            )
            return result.values, getattr(result, "usage", None)
        # The torch build. laya 0.6.0's `decide` result carries `usage`
        # (state_tokens 31, measured 2026-12-31, OPEN-281); absent, it reads as None.
        import laya

        result = laya.decide(
            self._agent,
            state,
            questions=questions,
            return_details=True,
            min_confidence=min_confidence,
        )
        return result.values, getattr(result, "usage", None)


def _decide_setting(cfg: Any, field: str, default: Any) -> Any:
    # cfg.decide does not exist until the config task lands; read defensively.
    return getattr(getattr(cfg, "decide", None), field, default)


def _load_mlx(cfg: Any) -> Any:
    import laya_mlx  # guarded: laya is an optional extra

    repo = _decide_setting(cfg, "mlx_repo", DEFAULT_MLX_REPO)
    return laya_mlx.load(repo)


def _load_torch(cfg: Any) -> Any:
    import laya

    model = _decide_setting(cfg, "torch_model", DEFAULT_TORCH_MODEL)
    device = _decide_setting(cfg, "device", "auto")
    return laya.load(model, device=None if device == "auto" else device)


def _try(
    cfg: Any, name: str, module: str, load: Any, model_id: str
) -> tuple[DecideBackend | None, str | None]:
    """``(backend, None)`` loaded; ``(None, None)`` not installed; ``(None, why)`` failed."""
    if not _importable(module):
        return None, None
    started = time.perf_counter()
    try:
        backend = _AgentBackend(name, load(cfg), model_id)
    except Exception as exc:  # a checkpoint/download/device failure, or a broken dependency
        error = f"{type(exc).__name__}: {exc}"
        log.warning("laya %s backend did not load (model %s): %s", name, model_id, error)
        _record_load(name, model_id, None, time.perf_counter() - started, error)
        return None, f"{name}: {error}"
    _record_load(name, model_id, backend.device, time.perf_counter() - started, None)
    return backend, None


def _record_load(
    name: str, model_id: str, device: str | None, seconds: float, error: str | None
) -> None:
    try:
        log.info(
            DECIDE_LOAD_KIND,
            extra={
                "event": {
                    "kind": DECIDE_LOAD_KIND,
                    "backend": name,
                    "model_id": model_id,
                    "device": device,
                    "seconds": round(seconds, 3),
                    "ok": error is None,
                    "error": error,
                }
            },
        )
    except Exception:  # noqa: BLE001 - a diagnostic must never fail a load
        pass


def _try_mlx(cfg: Any) -> tuple[DecideBackend | None, str | None]:
    repo = _decide_setting(cfg, "mlx_repo", DEFAULT_MLX_REPO)
    return _try(cfg, "mlx", "laya_mlx", _load_mlx, repo)


def _try_torch(cfg: Any) -> tuple[DecideBackend | None, str | None]:
    model = _decide_setting(cfg, "torch_model", DEFAULT_TORCH_MODEL)
    return _try(cfg, "torch", "laya", _load_torch, model)


def select_backend_with_reason(cfg: Any) -> tuple[DecideBackend | None, str | None]:
    """The first usable backend, and why none loaded when one was installed.

    ``(backend, None)``: loaded. ``(None, None)``: nothing to use -- ``off``, or
    no build installed. ``(None, why)``: a build was installed and did not load;
    ``why`` names the backend and the error, for the user to read.
    """
    choice = _decide_setting(cfg, "backend", "auto")
    if choice == "off":
        return None, None
    failures: list[str] = []
    for name, attempt in (("mlx", _try_mlx), ("torch", _try_torch)):
        if choice not in ("auto", name):
            continue
        backend, why = attempt(cfg)
        if backend is not None:
            return backend, None
        if why:
            failures.append(why)
    return None, "; ".join(failures) or None


def select_backend(cfg: Any) -> DecideBackend | None:
    """Return the first usable backend, or None when the layer must stay off."""
    return select_backend_with_reason(cfg)[0]


def _importable(module: str) -> bool:
    """True iff ``import module`` succeeds. Imports only; never loads a model."""
    try:
        __import__(module)
    except Exception as exc:  # ImportError, or a broken native dependency
        log.debug("%s not importable: %s", module, exc)
        return False
    return True


def laya_build(cfg: Any) -> str | None:
    """Which laya build is importable here ("mlx" / "torch"), else None.

    Honours a forced ``backend``; "off" still probes, because off means
    installed-but-unused. Never calls ``load``.
    """
    choice = _decide_setting(cfg, "backend", "auto")
    if choice in ("auto", "off", "mlx") and _importable("laya_mlx"):
        return "mlx"
    if choice in ("auto", "off", "torch") and _importable("laya"):
        return "torch"
    return None


def laya_installed(cfg: Any) -> bool:
    """True iff a laya package usable for ``cfg`` is importable on this machine."""
    return laya_build(cfg) is not None
