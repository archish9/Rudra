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

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage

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
        _model(), _backend(tmp_path), max_tokens=250, provider="vaayu", role="coder"
    )
    assert mw.name == SUMMARY_MIDDLEWARE_NAME


def test_the_summary_cap_reaches_the_wire_as_body_max_tokens(tmp_path: Path) -> None:
    mw = capped_summarization_middleware(
        _model(), _backend(tmp_path), max_tokens=250, provider="vaayu", role="coder"
    )
    assert _wire_max_tokens(mw.model) == 250


def test_the_cap_beats_a_role_default_already_on_the_model(tmp_path: Path) -> None:
    # the coder model carries max_tokens=16384 in extra_body (OPEN-190, raised
    # by OPEN-258); the summary cap must win (§11.5: an explicit bind beats the
    # role default).
    model = _model("coder")
    assert _wire_max_tokens(model) == 16384
    mw = capped_summarization_middleware(
        model, _backend(tmp_path), max_tokens=250, provider="vaayu", role="coder"
    )
    assert _wire_max_tokens(mw.model) == 250


def test_the_agents_own_model_is_not_mutated(tmp_path: Path) -> None:
    model = _model("coder")
    capped_summarization_middleware(
        model, _backend(tmp_path), max_tokens=250, provider="vaayu", role="coder"
    )
    # model_copy, never in-place: the role model keeps its own 16384 cap, so the
    # agent's real calls are unaffected by the summary's smaller bound.
    assert _wire_max_tokens(model) == 16384


def test_the_session_id_survives_the_cap(tmp_path: Path) -> None:
    # Vaayu keys its prefix cache on session_id, carried in the same extra_body
    # the cap overrides. Clobbering it would evict the run's cache.
    model = _model("coder", session_id="run-coder-abc")
    mw = capped_summarization_middleware(
        model, _backend(tmp_path), max_tokens=250, provider="vaayu", role="coder"
    )
    payload = mw.model._get_request_payload([HumanMessage("hi")], stop=None)
    assert (payload.get("extra_body") or {}).get("session_id") == "run-coder-abc"
    assert (payload.get("extra_body") or {}).get("max_tokens") == 250


def test_zero_means_no_override(tmp_path: Path) -> None:
    # 0 is the switch's "off": the pre-change behaviour the measured A-arm needs.
    # The model keeps whatever cap it already had (the role cap), uncapped by us.
    mw = capped_summarization_middleware(
        _model("coder"), _backend(tmp_path), max_tokens=0, provider="vaayu", role="coder"
    )
    assert mw.name == SUMMARY_MIDDLEWARE_NAME
    assert _wire_max_tokens(mw.model) == 16384


def test_the_trigger_and_keep_defaults_are_unchanged(tmp_path: Path) -> None:
    # The item must change output LENGTH only -- not when compaction fires
    # (trigger) nor how much recent tail survives verbatim (keep). No
    # max_seq_len here: OPEN-222's ceiling clause, added only when an endpoint
    # advertised one, is pinned in tests/middleware/test_prompt_ceiling.py.
    from deepagents.middleware.summarization import create_summarization_middleware

    plain = create_summarization_middleware(_model(), _backend(tmp_path))
    capped = capped_summarization_middleware(
        _model(), _backend(tmp_path), max_tokens=250, provider="vaayu", role="coder"
    )
    # trigger/keep live on the langchain helper the deepagents wrapper holds.
    assert capped._lc_helper.trigger == plain._lc_helper.trigger
    assert capped._lc_helper.keep == plain._lc_helper.keep


# --- Task 3: registered on both real create_deep_agent stacks --------------


def _summarizers(middleware: list) -> list:
    return [m for m in middleware if getattr(m, "name", None) == SUMMARY_MIDDLEWARE_NAME]


def test_the_subagent_summarizer_is_the_capped_one(tmp_path: Path) -> None:
    # A real vaayu coder stack: the appended summarizer carries the 250 cap on
    # the wire, overriding the coder's own 16384.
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
            build_model("coder", _vaayu_cfg("coder")),
            backend,
            max_tokens=250,
            provider="vaayu",
            role="coder",
        )
        graph.create_deep_agent(model=ScriptedToolModel(), backend=backend, middleware=[ours])
    finally:
        monkeypatch.undo()

    summarizers = _summarizers(captured["middleware"])
    assert len(summarizers) == 1
    assert summarizers[0] is ours


# --- OPEN-201: the summary call is a logged model_call ----------------------
#
# The automatic summariser makes a REAL model call (it prefills the
# conversation being summarised and decodes the <=250-token summary), and
# before this item that call reached no `model_call` record: an Arm-A run of
# the OPEN-193-AB harness logged exactly 9 of them (3 coder + 3 tester + 1
# planner + 1 reviewer + 1 out-of-graph AGENTS.md summariser), none of them the
# ~25k-context summary that `.rudra/run/artifacts/conversation_history/` proves
# ran -- so its ~136 s had to be INFERRED from the coder's inter-call gap.
# CLAUDE.md §8a failure shape 1: the number was computed and then dropped.


class _SummaryChatModel(BaseChatModel):
    """A chat model that answers one summary request, with token counts.

    Local rather than reused from `tests/test_deepagents_contract.py`: that one
    scripts TOOL calls, and the summariser never calls a tool -- it sends one
    prompt and reads the text back. `usage_metadata` and `response_metadata`
    are what the record under test is built from, so a stub without them would
    pass a test that proves nothing.
    """

    replies: int = 0
    finish_reason: str = "stop"
    fail_with: str = ""

    @property
    def _llm_type(self) -> str:
        return "summary-stub"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        from langchain_core.outputs import ChatGeneration, ChatResult

        self.replies += 1
        if self.fail_with:
            raise RuntimeError(self.fail_with)
        message = AIMessage(
            content="a summary",
            usage_metadata={
                "input_tokens": 25_000,
                "output_tokens": 250,
                "total_tokens": 25_250,
                "input_token_details": {"cache_read": 4_000},
            },
            response_metadata={"finish_reason": self.finish_reason},
        )
        return ChatResult(generations=[ChatGeneration(message=message)])


def _summary_records(records: list[dict]) -> list[dict]:
    from rudra.context.middleware import MODEL_CALL_KIND

    return [r for r in records if r.get("kind") == MODEL_CALL_KIND and r.get("summary") is True]


def test_an_automatic_summary_writes_exactly_one_model_call_record(tmp_path: Path) -> None:
    from tests.context.test_cached_tokens import _capture_records

    model = _SummaryChatModel()
    mw = capped_summarization_middleware(
        model, _backend(tmp_path), max_tokens=250, provider="vaayu", role="coder"
    )
    read, restore = _capture_records()
    try:
        # The real private path the automatic trigger takes
        # (langchain/agents/middleware/summarization.py:798 -> :816).
        summary = mw._lc_helper._create_summary([HumanMessage("something long")])
        records = read()
    finally:
        restore()

    assert summary == "a summary"
    # The summarizer called the RECORDING COPY, never the agent's own object --
    # `_recording` is a model_copy, so the counters are separate.
    assert mw.model.replies == 1
    assert model.replies == 0
    summaries = _summary_records(records)
    assert len(summaries) == 1
    record = summaries[0]
    # Tagged with the AGENT'S OWN role, not "summariser" (CLAUDE.md §5a): a
    # coder compaction is part of what the coder cost.
    assert record["role"] == "coder"
    assert record["ok"] is True
    assert record["input_tokens"] == 25_000
    assert record["output_tokens"] == 250
    assert record["cached_tokens"] == 4_000
    assert isinstance(record["seconds"], float)


async def test_the_async_summary_path_writes_the_same_record(tmp_path: Path) -> None:
    from tests.context.test_cached_tokens import _capture_records

    mw = capped_summarization_middleware(
        _SummaryChatModel(), _backend(tmp_path), max_tokens=250, provider="vaayu", role="tester"
    )
    read, restore = _capture_records()
    try:
        # The async half (summarization.py:824 -> :842) is the one a real run
        # takes -- `agent.astream(...)`. One helper, both spellings, or the
        # measurement would depend on which path the graph happened to use.
        await mw._lc_helper._acreate_summary([HumanMessage("something long")])
        records = read()
    finally:
        restore()

    summaries = _summary_records(records)
    assert len(summaries) == 1
    assert summaries[0]["role"] == "tester"
    assert summaries[0]["input_tokens"] == 25_000


def test_a_summary_cut_off_at_the_cap_says_so(tmp_path: Path) -> None:
    # The cap is 250 and the measured summaries were 555-595 tokens, so a
    # truncated summary is the EXPECTED shape, and it is the evidence OPEN-195
    # needs about whether the cap bites.
    from tests.context.test_cached_tokens import _capture_records

    mw = capped_summarization_middleware(
        _SummaryChatModel(finish_reason="length"),
        _backend(tmp_path),
        max_tokens=250,
        provider="vaayu",
        role="coder",
    )
    read, restore = _capture_records()
    try:
        mw._lc_helper._create_summary([HumanMessage("x")])
        records = read()
    finally:
        restore()

    assert _summary_records(records)[0]["truncated"] is True


def test_a_failed_summary_is_recorded_as_a_cost_that_bought_nothing(tmp_path: Path) -> None:
    # langchain swallows the exception and returns "Error generating summary:",
    # so without this record a failed summary costs the whole wait and leaves
    # no mark at all.
    from tests.context.test_cached_tokens import _capture_records

    mw = capped_summarization_middleware(
        _SummaryChatModel(fail_with="provider exploded"),
        _backend(tmp_path),
        max_tokens=250,
        provider="vaayu",
        role="coder",
    )
    read, restore = _capture_records()
    try:
        summary = mw._lc_helper._create_summary([HumanMessage("x")])
        records = read()
    finally:
        restore()

    assert summary.startswith("Error generating summary")
    failed = _summary_records(records)
    assert len(failed) == 1
    assert failed[0]["ok"] is False
    assert failed[0]["error"] == "RuntimeError"
    assert "provider exploded" in failed[0]["error_detail"]


def test_an_ordinary_model_call_record_carries_summary_false() -> None:
    # Present on EVERY record, like `truncated` and `cached_tokens`: a reader
    # filtering the summary calls apart from the agent's own turns must never
    # get an empty grep on a run that never compacted.
    import io
    import json
    import logging

    from rudra.context.middleware import MODEL_CALL_KIND, log_model_call
    from rudra.trace.debug import _JsonLines

    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    handler.setFormatter(_JsonLines())
    logger = logging.getLogger("rudra")
    previous = (logger.handlers[:], logger.level, logger.propagate)
    logger.handlers = [handler]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    try:
        log_model_call("coder", 1.0, input_tokens=10, output_tokens=2)
        handler.flush()
        records = [json.loads(line) for line in buffer.getvalue().splitlines() if line.strip()]
    finally:
        logger.handlers, logger.level, logger.propagate = previous

    record = next(r for r in records if r.get("kind") == MODEL_CALL_KIND)
    assert record["summary"] is False


def test_the_recorder_is_not_a_streaming_handler(tmp_path: Path) -> None:
    # `_should_stream` (langchain_core/language_models/chat_models.py:573) turns
    # a plain `.invoke` into a STREAM when a `_StreamingCallbackHandler` is on
    # the ambient run manager. The recorder rides the model's own `callbacks`,
    # so a handler that matched that runtime-checkable Protocol would silently
    # change how the summary call reaches the wire. It must not.
    from langchain_core.tracers._streaming import (
        _StreamingCallbackHandler,
        _V2StreamingCallbackHandler,
    )

    mw = capped_summarization_middleware(
        _SummaryChatModel(), _backend(tmp_path), max_tokens=250, provider="vaayu", role="coder"
    )
    handlers = list(mw.model.callbacks or [])
    assert handlers
    assert not any(isinstance(h, _StreamingCallbackHandler) for h in handlers)
    assert not any(isinstance(h, _V2StreamingCallbackHandler) for h in handlers)


def test_the_agents_own_model_never_gets_the_recorder(tmp_path: Path) -> None:
    # The recorder must fire for SUMMARY calls only. The agent's own model is
    # the same object `create_deep_agent` was given, so attaching in place
    # would log every turn twice and tag them all `summary: true`.
    model = _SummaryChatModel()
    capped_summarization_middleware(
        model, _backend(tmp_path), max_tokens=250, provider="vaayu", role="coder"
    )
    assert not (model.callbacks or [])


def test_the_recorder_is_attached_with_the_cap_switched_off(tmp_path: Path) -> None:
    # `summary_max_tokens = 0` skips bind_output_cap, so that branch hands the
    # factory the agent's own object. Instrumentation is independent of the cap
    # and must still be a copy carrying the recorder.
    model = _SummaryChatModel()
    mw = capped_summarization_middleware(
        model, _backend(tmp_path), max_tokens=0, provider="vaayu", role="coder"
    )
    assert mw.model is not model
    assert not (model.callbacks or [])
    assert len(list(mw.model.callbacks or [])) == 1


def test_existing_model_callbacks_are_kept(tmp_path: Path) -> None:
    from langchain_core.callbacks.base import BaseCallbackHandler

    mine = BaseCallbackHandler()
    model = _SummaryChatModel(callbacks=[mine])
    mw = capped_summarization_middleware(
        model, _backend(tmp_path), max_tokens=250, provider="vaayu", role="coder"
    )
    handlers = list(mw.model.callbacks or [])
    assert mine in handlers
    assert len(handlers) == 2


def test_the_subagent_stack_tags_the_summary_with_the_subagents_role(tmp_path: Path) -> None:
    # The wiring, not the unit: a coder stack's summariser must carry the
    # coder's role, or a compaction lands under the wrong agent.
    from rudra.subagents.build import _middleware_for
    from rudra.subagents.registry import REGISTRY
    from tests.test_subagents_build import FakeContext, FakeGate, FakeMiddleware

    cfg = _vaayu_cfg("coder")
    context = FakeContext(
        project_path=tmp_path,
        backend=_backend(tmp_path),
        gate=FakeGate(middleware=FakeMiddleware(), interrupt_on={}),
        console=None,
        cfg=cfg,
    )
    middleware = _middleware_for(REGISTRY["coder"], context, build_model("coder", cfg))
    summarizer = _summarizers(middleware)[0]
    roles = [getattr(h, "role", None) for h in (summarizer.model.callbacks or [])]
    assert roles == ["coder"]


def test_the_planner_stack_tags_the_summary_as_planner(tmp_path: Path) -> None:
    from rudra.agent.planner_agent import build_planner_middleware

    middleware = build_planner_middleware(
        task="t",
        backend=_backend(tmp_path),
        summary_model=build_model("planner", _vaayu_cfg("planner")),
        summary_provider="vaayu",
        summary_max_tokens=250,
    )
    summarizer = _summarizers(middleware)[0]
    roles = [getattr(h, "role", None) for h in (summarizer.model.callbacks or [])]
    assert roles == ["planner"]
