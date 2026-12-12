"""The capped compaction-summary middleware (OPEN-191).

Nothing caps the summary today: deepagents hands the role model to
`create_summarization_middleware`, whose `.invoke` carries no output bound, so
the summary decodes to whatever length the model stops at (555 / 595 / 595
tokens measured, ~885 s at 0.504 s/token). This item replaces that middleware,
by name, with the same class built from a model whose output cap is overridden
to a small value.

The cap must reach the WIRE as body-level `max_tokens` on the self-hosted
providers (OPEN-200): a top-level `max_tokens` is serialised as
`max_completion_tokens`, which Vaayu ignores, so a cap set the ordinary way
would be a no-op on the target engine. These tests therefore assert the wire
payload, exactly as tests/llm/test_output_caps.py does -- not a client
attribute, which is what let the OPEN-200 gap through.

This module is interim: OPEN-195 replaces the summary with a locally-assembled
state block and deletes summary_cap.py.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage

from rudra.config import AgentConfig
from rudra.llm import build_model
from rudra.middleware.summary_cap import (
    DEFAULT_SUMMARY_MAX_TOKENS,
    SUMMARY_MIDDLEWARE_NAME,
    capped_summarization_middleware,
)
from tests.test_llm_factory import make_config


def _vaayu_cfg(role: str = "coder") -> Any:
    """A Config whose role points at vaayu (no key needed). The role model
    carries its OPEN-190 role cap in extra_body, which the summary cap must
    override rather than sit beside."""
    cfg = make_config(
        provider="vaayu",
        model="vaayu",
        base_url="http://localhost:8000/v1",
        api_key_env=None,
        max_output_tokens=None,
    )
    return replace(cfg, agent=AgentConfig(verbose=False))


def _model(role: str = "coder", *, session_id: str | None = None) -> Any:
    return build_model(role, _vaayu_cfg(role), session_id=session_id)


def _backend(tmp_path: Path) -> Any:
    from deepagents.backends.filesystem import FilesystemBackend

    return FilesystemBackend(root_dir=str(tmp_path), virtual_mode=True)


def _wire_max_tokens(model: Any) -> int | None:
    """The body-level `max_tokens` the openai client will actually send.

    The self-hosted entries route the cap through extra_body so it leaves as
    raw body `max_tokens` (OPEN-200); asserting `model.max_tokens` is exactly
    what let that gap through, so this reads the request payload instead.
    """
    payload = model._get_request_payload([HumanMessage("hi")], stop=None)
    extra_body = payload.get("extra_body") or {}
    return extra_body.get("max_tokens", payload.get("max_tokens"))


def test_the_default_cap_is_two_hundred_and_fifty() -> None:
    assert DEFAULT_SUMMARY_MAX_TOKENS == 250


def test_the_middleware_keeps_the_replaceable_name(tmp_path: Path) -> None:
    mw = capped_summarization_middleware(
        _model(), _backend(tmp_path), max_tokens=250, provider="vaayu"
    )
    assert mw.name == SUMMARY_MIDDLEWARE_NAME


def test_the_summary_cap_reaches_the_wire_as_body_max_tokens(tmp_path: Path) -> None:
    mw = capped_summarization_middleware(
        _model(), _backend(tmp_path), max_tokens=250, provider="vaayu"
    )
    assert _wire_max_tokens(mw.model) == 250


def test_the_cap_beats_a_role_default_already_on_the_model(tmp_path: Path) -> None:
    # the coder model carries max_tokens=2000 in extra_body (OPEN-190); the
    # summary cap must win (§11.5: an explicit bind beats the role default).
    model = _model("coder")
    assert _wire_max_tokens(model) == 2000
    mw = capped_summarization_middleware(
        model, _backend(tmp_path), max_tokens=250, provider="vaayu"
    )
    assert _wire_max_tokens(mw.model) == 250


def test_the_agents_own_model_is_not_mutated(tmp_path: Path) -> None:
    model = _model("coder")
    capped_summarization_middleware(model, _backend(tmp_path), max_tokens=250, provider="vaayu")
    # model_copy, never in-place: the role model keeps its own 2000 cap, so the
    # agent's real calls are unaffected by the summary's smaller bound.
    assert _wire_max_tokens(model) == 2000


def test_the_session_id_survives_the_cap(tmp_path: Path) -> None:
    # Vaayu keys its prefix cache on session_id, carried in the same extra_body
    # the cap overrides. Clobbering it would evict the run's cache.
    model = _model("coder", session_id="run-coder-abc")
    mw = capped_summarization_middleware(
        model, _backend(tmp_path), max_tokens=250, provider="vaayu"
    )
    payload = mw.model._get_request_payload([HumanMessage("hi")], stop=None)
    assert (payload.get("extra_body") or {}).get("session_id") == "run-coder-abc"
    assert (payload.get("extra_body") or {}).get("max_tokens") == 250


def test_zero_means_no_override(tmp_path: Path) -> None:
    # 0 is the switch's "off": the pre-change behaviour the measured A-arm needs.
    # The model keeps whatever cap it already had (the role cap), uncapped by us.
    mw = capped_summarization_middleware(
        _model("coder"), _backend(tmp_path), max_tokens=0, provider="vaayu"
    )
    assert mw.name == SUMMARY_MIDDLEWARE_NAME
    assert _wire_max_tokens(mw.model) == 2000


def test_the_trigger_and_keep_defaults_are_unchanged(tmp_path: Path) -> None:
    # The item must change output LENGTH only -- not when compaction fires
    # (trigger) nor how much recent tail survives verbatim (keep).
    from deepagents.middleware.summarization import create_summarization_middleware

    plain = create_summarization_middleware(_model(), _backend(tmp_path))
    capped = capped_summarization_middleware(
        _model(), _backend(tmp_path), max_tokens=250, provider="vaayu"
    )
    # trigger/keep live on the langchain helper the deepagents wrapper holds.
    assert capped._lc_helper.trigger == plain._lc_helper.trigger
    assert capped._lc_helper.keep == plain._lc_helper.keep


# --- Task 3: registered on both real create_deep_agent stacks --------------


def _summarizers(middleware: list) -> list:
    return [m for m in middleware if getattr(m, "name", None) == SUMMARY_MIDDLEWARE_NAME]


def test_the_subagent_summarizer_is_the_capped_one(tmp_path: Path) -> None:
    # A real vaayu coder stack: the appended summarizer carries the 250 cap on
    # the wire, overriding the coder's own 2000.
    from rudra.subagents.build import _middleware_for
    from rudra.subagents.registry import REGISTRY
    from tests.test_subagents_build import FakeContext, FakeGate, FakeMiddleware

    cfg = _vaayu_cfg("coder")
    model = build_model("coder", cfg)
    context = FakeContext(
        project_path=tmp_path,
        backend=_backend(tmp_path),
        gate=FakeGate(middleware=FakeMiddleware(), interrupt_on={}),
        console=None,
        cfg=cfg,
    )
    middleware = _middleware_for(REGISTRY["coder"], context, model)
    summarizers = _summarizers(middleware)
    assert len(summarizers) == 1
    assert _wire_max_tokens(summarizers[0].model) == 250


def test_the_planner_middleware_carries_exactly_one_capped_summarizer(tmp_path: Path) -> None:
    from rudra.agent.planner_agent import build_planner_middleware

    model = build_model("planner", _vaayu_cfg("planner"))
    middleware = build_planner_middleware(
        task="t",
        backend=_backend(tmp_path),
        summary_model=model,
        summary_provider="vaayu",
        summary_max_tokens=250,
    )
    summarizers = _summarizers(middleware)
    assert len(summarizers) == 1
    assert _wire_max_tokens(summarizers[0].model) == 250


def test_the_planner_middleware_omits_the_summarizer_without_a_model(tmp_path: Path) -> None:
    # The compat-test shape (backend given, no summary model) must stay as it
    # was: nothing to cap, nothing appended -- the summarizer is deepagents'.
    from rudra.agent.planner_agent import build_planner_middleware

    middleware = build_planner_middleware(task="t", backend=_backend(tmp_path))
    assert _summarizers(middleware) == []


def test_the_summarizer_replaces_deepagents_own_by_name(tmp_path: Path) -> None:
    # The seam, end to end: pass our capped instance in create_deep_agent's
    # middleware= and deepagents REPLACES its own by name (graph.py:883) rather
    # than joining. Two would summarise the conversation twice.
    import deepagents.graph as graph

    from tests.test_deepagents_contract import ScriptedToolModel

    captured: dict = {}
    real_create_agent = graph.create_agent

    def spy(*args, **kwargs):
        captured["middleware"] = kwargs.get("middleware")
        return real_create_agent(*args, **kwargs)

    import pytest

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(graph, "create_agent", spy)
    try:
        backend = _backend(tmp_path)
        ours = capped_summarization_middleware(
            build_model("coder", _vaayu_cfg("coder")), backend, max_tokens=250, provider="vaayu"
        )
        graph.create_deep_agent(model=ScriptedToolModel(), backend=backend, middleware=[ours])
    finally:
        monkeypatch.undo()

    summarizers = _summarizers(captured["middleware"])
    assert len(summarizers) == 1
    assert summarizers[0] is ours
