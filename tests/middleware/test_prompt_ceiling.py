"""The hard pre-send ceiling: Rudra never sends a prompt past the server wall.

OPEN (Vaayu window-servable follow-up, item 1a). Measured failure: a coder
invocation assembled 33,381 tokens against a 32,768 window Vaayu had advertised,
and Vaayu refused with `ContextTooLong` (`HANDOFF-VAAYU-WINDOW-SERVABLE-2026-12-21`
§5). deepagents' summarization is best-effort -- when the cutoff refuses
(OPEN-203's fan-out shape) nothing is shed and the over-budget request goes to the
wire anyway (`summary_cutoff.py` docstring, "the overflow path is unchanged").

The guard: after compaction has had its turn, count the request the way the
trigger does (`_count_tokens` -- system + messages + tools) and, if it still
exceeds `max_seq_len - output_reserve`, raise `PromptTooLong` locally -- no wire
call. The reserve is the output the role will ask for (handoff §2:
`prompt_len <= max_seq_len - N`), so a 2,000-token coder cap leaves the server
room to generate.

A successful compaction lands the tail under the 0.85 trigger, which is below the
ceiling, so the guard can only bite a prompt compaction could NOT fix -- never a
fixable one (`test_a_compaction_that_fits_is_not_refused`).
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from rudra.config import AgentConfig
from rudra.llm import build_model
from rudra.middleware.summary_cap import capped_summarization_middleware
from tests.test_llm_factory import make_config

# A Vaayu-shaped run: the configured window equals the server wall, so the
# compaction line (0.85 x 32,768 = 27,852) sits just below the ceiling and the
# guard is the backstop at the wall itself.
MAX_SEQ_LEN = 32768
CODER_RESERVE = 2000  # _SELF_HOSTED_ROLE_CAPS["coder"]
CEILING = MAX_SEQ_LEN - CODER_RESERVE  # 30,768


def _cfg(context_tokens: int | None = MAX_SEQ_LEN) -> Any:
    cfg = make_config(
        provider="vaayu",
        model="vaayu",
        base_url="http://localhost:8000/v1",
        api_key_env=None,
        max_output_tokens=None,
        context_tokens=context_tokens,
    )
    return replace(cfg, agent=AgentConfig(verbose=False))


def _backend(tmp_path: Path) -> Any:
    from deepagents.backends.filesystem import FilesystemBackend

    return FilesystemBackend(root_dir=str(tmp_path), virtual_mode=True)


def _guarded(
    tmp_path: Path,
    *,
    max_seq_len: int | None = MAX_SEQ_LEN,
    output_reserve: int | None = CODER_RESERVE,
    context_tokens: int | None = MAX_SEQ_LEN,
) -> Any:
    return capped_summarization_middleware(
        build_model("coder", _cfg(context_tokens)),
        _backend(tmp_path),
        max_tokens=250,
        provider="vaayu",
        role="coder",
        max_seq_len=max_seq_len,
        output_reserve=output_reserve,
    )


def _task_prompt() -> HumanMessage:
    return HumanMessage(content="## PROJECT FILES\n" + "p" * 3600, id="h0")


def _fanout(n: int = 13, result_chars: int = 9500) -> list[Any]:
    """One task prompt, one AI turn fanning out `n` parallel reads, `n` results
    in one batch. A single batch collapses the cutoff to 0 (OPEN-203), so no
    compaction can shed it -- the shape that reaches the wire over budget."""
    calls = [
        {
            "name": "read_file",
            "args": {"file_path": f"/w{i:02d}.py"},
            "id": f"c{i}",
            "type": "tool_call",
        }
        for i in range(n)
    ]
    ai = AIMessage(content="reading all modules", tool_calls=calls, id="a0")
    results = [
        ToolMessage(content="x" * result_chars, tool_call_id=f"c{i}", id=f"t{i}") for i in range(n)
    ]
    return [_task_prompt(), ai, *results]


def _second_batch(messages: list[Any]) -> list[Any]:
    ai = AIMessage(
        content="now writing",
        tool_calls=[
            {
                "name": "write_file",
                "args": {"file_path": "/R.md", "content": "z" * 400},
                "id": "c99",
                "type": "tool_call",
            }
        ],
        id="a1",
    )
    return [*messages, ai, ToolMessage(content="wrote /R.md", tool_call_id="c99", id="t99")]


# --- the ceiling arithmetic -------------------------------------------------


def test_the_hard_ceiling_is_max_seq_len_minus_the_output_reserve(tmp_path: Path) -> None:
    assert _guarded(tmp_path)._hard_ceiling() == CEILING


def test_no_advertised_max_seq_len_means_no_ceiling(tmp_path: Path) -> None:
    assert _guarded(tmp_path, max_seq_len=None)._hard_ceiling() is None


def test_a_reserve_that_swallows_the_window_means_no_ceiling(tmp_path: Path) -> None:
    assert _guarded(tmp_path, output_reserve=MAX_SEQ_LEN)._hard_ceiling() is None


def test_the_reserve_falls_back_to_the_floor_when_the_role_declares_none(tmp_path: Path) -> None:
    from rudra.middleware.summary_cutoff import DEFAULT_OUTPUT_RESERVE

    mw = _guarded(tmp_path, output_reserve=None)
    assert mw._hard_ceiling() == MAX_SEQ_LEN - DEFAULT_OUTPUT_RESERVE


# --- the guard --------------------------------------------------------------


async def test_a_request_over_the_ceiling_raises_and_makes_no_wire_call(tmp_path: Path) -> None:
    """The acceptance condition: an over-budget fan-out that compaction cannot
    shed raises PromptTooLong, and the handler is never called."""
    from langchain.agents.middleware.types import ModelRequest

    from rudra.middleware.summary_cutoff import PromptTooLong

    mw = _guarded(tmp_path)
    messages = _fanout()
    # premise: over the ceiling, and a single fan-out batch so the cutoff refuses.
    assert mw._count_tokens(messages, None, None) > CEILING
    assert mw._determine_cutoff_index(messages) == 0

    called = {"n": 0}

    async def handler(request: ModelRequest) -> Any:
        called["n"] += 1
        return "model response"

    request = ModelRequest(
        model=mw.model,
        messages=messages,
        system_message=None,
        tool_choice=None,
        tools=[],
        response_format=None,
        state={"messages": messages},
        runtime=None,
    )
    raised: PromptTooLong | None = None
    try:
        await mw.awrap_model_call(request, handler)
    except PromptTooLong as exc:
        raised = exc
    assert raised is not None
    assert called["n"] == 0
    assert raised.size > CEILING
    assert raised.ceiling == CEILING
    assert raised.role == "coder"


async def test_a_request_under_the_ceiling_is_sent(tmp_path: Path) -> None:
    from langchain.agents.middleware.types import ModelRequest

    mw = _guarded(tmp_path)
    messages = [_task_prompt()]
    assert mw._count_tokens(messages, None, None) < CEILING

    seen = {"messages": None}

    async def handler(request: ModelRequest) -> Any:
        seen["messages"] = list(request.messages)
        return "ok"

    request = ModelRequest(
        model=mw.model,
        messages=messages,
        system_message=None,
        tool_choice=None,
        tools=[],
        response_format=None,
        state={"messages": messages},
        runtime=None,
    )
    assert await mw.awrap_model_call(request, handler) == "ok"
    assert seen["messages"][0].id == "h0"


def test_a_compaction_that_fits_leaves_a_tail_under_the_ceiling(tmp_path: Path) -> None:
    """The guard runs AFTER compaction, so it can only bite a prompt compaction
    could NOT fix. When a compaction IS possible (two batches, each batch-1
    result over the keep budget so the cutoff lands cleanly at the second
    batch), the preserved tail is under the trigger -- which is below the
    ceiling -- so the post-compaction request `_enforce_ceiling` sees never
    raises. Proven without a summary model call (the model points at a dead
    localhost): the tail is what compaction would send."""
    mw = _guarded(tmp_path)
    # Each batch-1 result exceeds keep (0.10 x 32,768 = 3,276 tokens), so the
    # cutoff search cannot fold one into the suffix and collapse back to batch 1.
    messages = _second_batch(_fanout(result_chars=14000))
    assert mw._count_tokens(messages, None, None) > CEILING
    cutoff = mw._determine_cutoff_index(messages)
    assert cutoff > 1  # a real compaction is possible here

    _, preserved = mw._partition_messages(messages, cutoff)
    assert mw._count_tokens(preserved, None, None) < CEILING
    # the post-compaction request (a small summary message + the preserved tail)
    # is under the ceiling, so the guard passes it through.

    class _Req:
        def __init__(self, msgs: list[Any]) -> None:
            self.messages = msgs
            self.system_message = None
            self.tools = None

    summary = HumanMessage(content="You are in the middle of a summarized conversation.", id="sum")
    mw._enforce_ceiling(_Req([summary, *preserved]))  # does not raise


async def test_no_max_seq_len_leaves_the_handler_untouched(tmp_path: Path) -> None:
    from langchain.agents.middleware.types import ModelRequest

    mw = _guarded(tmp_path, max_seq_len=None)
    messages = _fanout()
    called = {"n": 0}

    async def handler(request: ModelRequest) -> Any:
        called["n"] += 1
        return "ok"

    request = ModelRequest(
        model=mw.model,
        messages=messages,
        system_message=None,
        tool_choice=None,
        tools=[],
        response_format=None,
        state={"messages": messages},
        runtime=None,
    )
    assert await mw.awrap_model_call(request, handler) == "ok"
    assert called["n"] == 1


# --- production wiring: the guard reaches the real build sites -------------


def test_the_subagent_stack_threads_the_hard_window_and_reserve(tmp_path: Path) -> None:
    """A guard nobody wires is inert. The coder stack must hand its summarizer
    the role's raw max_seq_len and output cap, so the ceiling is real live."""
    from rudra.middleware.summary_cutoff import SUMMARY_MIDDLEWARE_NAME
    from rudra.subagents.build import _middleware_for
    from rudra.subagents.registry import REGISTRY
    from tests.test_subagents_build import FakeContext, FakeGate, FakeMiddleware

    cfg = _cfg()
    context = FakeContext(
        project_path=tmp_path,
        backend=_backend(tmp_path),
        gate=FakeGate(middleware=FakeMiddleware(), interrupt_on={}),
        console=None,
        cfg=cfg,
        max_seq_lens={"http://localhost:8000/v1": MAX_SEQ_LEN},
    )
    middleware = _middleware_for(REGISTRY["coder"], context, build_model("coder", cfg))
    summ = next(m for m in middleware if getattr(m, "name", None) == SUMMARY_MIDDLEWARE_NAME)
    assert summ.max_seq_len == MAX_SEQ_LEN
    assert summ.output_reserve == CODER_RESERVE  # self-hosted coder cap, resolved
    assert summ._hard_ceiling() == CEILING


def test_the_planner_stack_does_not_enforce_the_ceiling(tmp_path: Path) -> None:
    """item 1b (deliberate overflow handling) is CODER-ONLY: the planner's
    model stream is not caught (`_stream_planner_turn` has no try/except), so a
    PromptTooLong raised there would bubble to main_agent's crash handler. And
    a near-window planner prompt is one Vaayu SERVES (clamping output), so a
    planner ceiling without a handler is strictly worse than none. The planner
    summarizer therefore carries no ceiling, and the builder has no knob for
    one -- re-adding it must come with a planner-side handler."""
    import inspect

    from rudra.agent.planner_agent import build_planner_middleware
    from rudra.middleware.summary_cutoff import SUMMARY_MIDDLEWARE_NAME

    params = inspect.signature(build_planner_middleware).parameters
    assert "max_seq_len" not in params
    assert "output_reserve" not in params

    middleware = build_planner_middleware(
        task="t",
        backend=_backend(tmp_path),
        summary_model=build_model("planner", _cfg()),
        summary_provider="vaayu",
        summary_max_tokens=250,
    )
    summ = next(m for m in middleware if getattr(m, "name", None) == SUMMARY_MIDDLEWARE_NAME)
    assert summ._hard_ceiling() is None


def test_prompt_too_long_message_names_the_window_and_the_overshoot(tmp_path: Path) -> None:
    from rudra.middleware.summary_cutoff import PromptTooLong

    exc = PromptTooLong(size=33381, ceiling=30768, role="coder")
    text = str(exc)
    assert "33381" in text.replace(",", "")
    assert "30768" in text.replace(",", "")
    assert "coder" in text
