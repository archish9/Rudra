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

The trigger is the LOWER of the 0.85 line and the ceiling itself (OPEN-222: the
ceiling is OR-ed in as a trigger clause, because a reserve over 0.15 x window
puts it below 0.85). So a request over the ceiling always compacts first, a
successful compaction lands the tail under both, and the guard can only bite a
prompt compaction could NOT fix -- never a fixable one
(`test_a_compaction_that_fits_leaves_a_tail_under_the_ceiling`,
`test_a_request_between_the_ceiling_and_the_trigger_compacts_instead_of_raising`).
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

# A 32,768 window with a 2,000-token reserve, under 0.15 x window: the compaction
# line (0.85 x 32,768 = 27,852) sits just below the ceiling and the guard is the
# backstop at the wall itself. 2,000 is openai_compatible's coder cap
# (_SELF_HOSTED_ROLE_CAPS["coder"]). Vaayu's is VAAYU_CODER_CAP since OPEN-258,
# a reserve over 0.15 x window, pinned below.
MAX_SEQ_LEN = 32768
CODER_RESERVE = 2000
CEILING = MAX_SEQ_LEN - CODER_RESERVE  # 30,768
VAAYU_CODER_CAP = 16384  # _VAAYU_ROLE_CAPS["coder"] (OPEN-258)
VAAYU_CEILING = MAX_SEQ_LEN - VAAYU_CODER_CAP  # 16,384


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
    batch), the preserved tail is under the trigger -- which here, on the
    Vaayu shape, is the 0.85 line, below the ceiling -- so the
    post-compaction request `_enforce_ceiling` sees never raises. Proven without a summary model call (the model points at a dead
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


# --- OPEN-222: compaction fires before the ceiling would refuse ------------
#
# The ceiling is `max_seq_len - output_reserve`, the trigger is 0.85 x window.
# A reserve over 0.15 x window puts the ceiling BELOW the trigger, and a request
# between the two used to skip compaction (under the trigger) and then raise
# PromptTooLong (over the ceiling) -- "Review incomplete" on a prompt compaction
# could have fixed. OPEN-216 raised the reviewer's cap 800 -> 4000, which makes
# the reviewer the first role to reach it at a common window.

SMALL_WINDOW = 16384
REVIEWER_RESERVE = 4000  # _SELF_HOSTED_ROLE_CAPS["reviewer"]
SMALL_CEILING = SMALL_WINDOW - REVIEWER_RESERVE  # 12,384
SMALL_TRIGGER = 13926  # int(0.85 x 16,384), deepagents' fraction trigger


def _reviewer(tmp_path: Path) -> Any:
    return capped_summarization_middleware(
        build_model("reviewer", _cfg(SMALL_WINDOW)),
        _backend(tmp_path),
        max_tokens=250,
        provider="vaayu",
        role="reviewer",
        max_seq_len=SMALL_WINDOW,
        output_reserve=REVIEWER_RESERVE,
    )


def _between_ceiling_and_trigger() -> list[Any]:
    """~13,000 counted tokens a compaction CAN shed: a task prompt, one AI turn
    reading three files (each result ~4,000 tokens, over the 1,638 keep budget
    so the cutoff cannot fold one into the tail), then a small second turn the
    cutoff lands on."""
    calls = [
        {
            "name": "read_file",
            "args": {"file_path": f"/m{i}.py"},
            "id": f"c{i}",
            "type": "tool_call",
        }
        for i in range(3)
    ]
    ai = AIMessage(content="reading the three modules", tool_calls=calls, id="a0")
    results = [ToolMessage(content="x" * 16000, tool_call_id=f"c{i}", id=f"t{i}") for i in range(3)]
    return _second_batch([_task_prompt(), ai, *results])


async def test_a_request_between_the_ceiling_and_the_trigger_compacts_instead_of_raising(
    tmp_path: Path,
) -> None:
    """OPEN-222's acceptance. Window 16,384, reviewer reserve 4,000: ceiling
    12,384, trigger 13,926. A compactable ~13,000-token request is compacted
    and sent, not refused. Only the summary MODEL call is stubbed -- the
    trigger, the cutoff, the offload and the ceiling all run for real."""
    from langchain.agents.middleware.types import ModelRequest

    mw = _reviewer(tmp_path)
    messages = _between_ceiling_and_trigger()
    size = mw._count_tokens(messages, None, None)
    # premise: over the ceiling, under the fraction trigger
    assert mw._hard_ceiling() == SMALL_CEILING
    assert SMALL_CEILING < size < SMALL_TRIGGER

    async def _summary(_messages: list[Any]) -> str:
        return "the three modules were read"

    mw._acreate_summary = _summary

    seen: dict[str, Any] = {}

    async def handler(request: ModelRequest) -> Any:
        seen["messages"] = list(request.messages)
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
    await mw.awrap_model_call(request, handler)

    sent = seen["messages"]
    assert sent[0].additional_kwargs.get("lc_source") == "summarization"
    assert sent[-1].id == "t99"  # the recent turn survives verbatim
    assert mw._count_tokens(sent, None, None) <= SMALL_CEILING


def test_compaction_fires_one_token_over_the_ceiling(tmp_path: Path) -> None:
    """The trigger and `_enforce_ceiling` must agree on the boundary: the guard
    raises on `size > ceiling`, so the smallest size it refuses is the smallest
    size that must compact. One token higher and that request raises unseen."""
    mw = _reviewer(tmp_path)
    messages = _between_ceiling_and_trigger()
    assert mw._should_summarize(messages, SMALL_CEILING + 1) is True
    assert mw._should_summarize(messages, SMALL_CEILING) is False


def test_a_ceiling_above_the_trigger_leaves_the_fraction_trigger_in_charge(
    tmp_path: Path,
) -> None:
    """The ceiling is an extra OR-ed clause, never a replacement. With a
    32,768 window and a 2,000 reserve the ceiling is 30,768 and the 0.85
    trigger is 27,852; a 28,000-token request must still compact."""
    mw = _guarded(tmp_path)
    assert mw._should_summarize(_fanout(), 28000) is True


def test_vaayus_coder_cap_puts_its_ceiling_in_charge_of_compaction(tmp_path: Path) -> None:
    """OPEN-258 raised Vaayu's coder cap to 16,384, and the cap is also the
    coder's input reserve. On a 32,768 window the ceiling is 16,384, below the
    0.85 trigger (27,852), so OPEN-222's clause compacts the coder from 16,385
    tokens. The owner accepted that cost (2026-12-29); this pins it."""
    mw = _guarded(tmp_path, output_reserve=VAAYU_CODER_CAP)
    assert mw._hard_ceiling() == VAAYU_CEILING
    assert mw._should_summarize(_fanout(), VAAYU_CEILING + 1) is True
    assert mw._should_summarize(_fanout(), VAAYU_CEILING) is False


def test_a_tail_still_over_the_ceiling_is_not_summarized(tmp_path: Path) -> None:
    """OPEN-203's guard judges a cutoff against the trigger. A tail between the
    ceiling and the trigger would pay for a summary and then raise PromptTooLong
    anyway, so the guard must judge it against the ceiling too: the cutoff is
    refused and no summary is decoded."""
    mw = _reviewer(tmp_path)
    # One fan-out batch: the only cutoff sheds the task prompt (index 1).
    messages = _fanout(n=3, result_chars=16500)
    tail = mw._tail_tokens(messages[1:])
    assert SMALL_CEILING < tail < SMALL_TRIGGER  # premise
    assert mw._determine_cutoff_index(messages) == 0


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
    assert summ.output_reserve == VAAYU_CODER_CAP  # vaayu's coder cap, resolved
    assert summ._hard_ceiling() == VAAYU_CEILING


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


# --- OPEN-235: the tail guard judges the request the ceiling will judge -----
#
# The ceiling counts system + messages + tools (`_enforce_ceiling`); the
# OPEN-203 tail guard counted the kept tail alone. So a compaction whose head
# plus kept tail is already over the ceiling paid for its summary call and was
# then refused anyway. Replayed by scripts/evidence/open235-tail-guard-ignores-
# the-head-2026-12-27/probe.py, whose numbers these premises restate. Every
# request carries a 5,400-token head (the coder's measured head was 5,403,
# CLAUDE.md section 5a).

HEAD_CHARS = 21600  # 5,405 tokens under count_tokens_approximately


def _head() -> Any:
    from langchain_core.messages import SystemMessage

    return SystemMessage(content="s" * HEAD_CHARS)


def _turn(tag: str, n: int, chars: int) -> list[Any]:
    """One AI turn fanning out `n` parallel reads, and their results."""
    calls = [
        {
            "name": "read_file",
            "args": {"file_path": f"/{tag}{i}.py"},
            "id": f"{tag}c{i}",
            "type": "tool_call",
        }
        for i in range(n)
    ]
    return [
        AIMessage(content=f"reading {tag}", tool_calls=calls, id=f"{tag}a"),
        *[
            ToolMessage(content="x" * chars, tool_call_id=f"{tag}c{i}", id=f"{tag}t{i}")
            for i in range(n)
        ],
    ]


def _request(mw: Any, messages: list[Any], system: Any) -> Any:
    from langchain.agents.middleware.types import ModelRequest

    return ModelRequest(
        model=mw.model,
        messages=messages,
        system_message=system,
        tool_choice=None,
        tools=[],
        response_format=None,
        state={"messages": messages},
        runtime=None,
    )


class _Usage:
    def __init__(self) -> None:
        self.refusals: list[str] = []

    def record_summary_refused(self, role: str) -> None:
        self.refusals.append(role)


class _Trace:
    def __init__(self) -> None:
        self.notices: list[tuple[str, str, str]] = []

    def notice(self, text: str, *, role: str = "", name: str = "") -> None:
        self.notices.append((text, role, name))


def _cannot_fit() -> list[Any]:
    """13,662 tokens with the head: turn A sheds, turn B is two parallel reads
    the cutoff keeps as one batch, 7,063 tokens. 5,405 + 7,063 > 12,384."""
    return [_task_prompt(), *_turn("A", 1, 1000), *_turn("B", 2, 14000)]


def _fits() -> list[Any]:
    """13,412 tokens with the head; its kept tail is 2,063, so head + summary +
    tail is far under the ceiling."""
    return [_task_prompt(), *_turn("A", 1, 20000), *_turn("B", 2, 4000)]


async def test_a_compaction_that_cannot_fit_makes_no_summary_call(tmp_path: Path) -> None:
    """The acceptance: refused with PromptTooLong, as before, but with no
    summary call paid for first. Only the summary MODEL call is stubbed."""
    from rudra.middleware.summary_cutoff import SUMMARY_CUTOFF_NOTICE, PromptTooLong

    mw = _reviewer(tmp_path)
    mw.usage, mw.trace = _Usage(), _Trace()
    messages, system = _cannot_fit(), _head()
    # premises, as probe.py measured them
    assert mw._count_tokens(messages, system, []) == 13662
    assert mw._count_tokens([], system, []) == 5405
    assert SMALL_CEILING < 13662 < SMALL_TRIGGER

    calls = {"summary": 0, "handler": 0}

    async def _summary(_messages: list[Any]) -> str:
        calls["summary"] += 1
        return "earlier reads summarised"

    async def handler(_request: Any) -> Any:
        calls["handler"] += 1
        return "sent"

    mw._acreate_summary = _summary
    raised: PromptTooLong | None = None
    try:
        await mw.awrap_model_call(_request(mw, messages, system), handler)
    except PromptTooLong as exc:
        raised = exc
    assert raised is not None and raised.size == 13662
    assert calls == {"summary": 0, "handler": 0}
    # the refusal is still counted and announced (CLAUDE.md 8a), naming the
    # ceiling it was judged against
    assert mw.usage.refusals == ["reviewer"]
    ((text, role, name),) = mw.trace.notices
    assert (role, name) == ("reviewer", SUMMARY_CUTOFF_NOTICE)
    assert "12384" in text.replace(",", "")


def test_the_sync_path_makes_no_summary_call_either(tmp_path: Path) -> None:
    from rudra.middleware.summary_cutoff import PromptTooLong

    mw = _reviewer(tmp_path)
    calls = {"summary": 0, "handler": 0}

    def _summary(_messages: list[Any]) -> str:
        calls["summary"] += 1
        return "earlier reads summarised"

    def handler(_request: Any) -> Any:
        calls["handler"] += 1
        return "sent"

    mw._create_summary = _summary
    raised = False
    try:
        mw.wrap_model_call(_request(mw, _cannot_fit(), _head()), handler)
    except PromptTooLong:
        raised = True
    assert raised
    assert calls == {"summary": 0, "handler": 0}


async def test_a_compaction_that_fits_is_still_paid_for_and_sent(tmp_path: Path) -> None:
    """The guard: OPEN-222's fix must survive. Head + summary + tail fits, so
    the summary call is made and the compacted request goes out."""
    mw = _reviewer(tmp_path)
    messages, system = _fits(), _head()
    assert mw._count_tokens(messages, system, []) == 13412  # premise
    calls = {"summary": 0}
    seen: dict[str, Any] = {}

    async def _summary(_messages: list[Any]) -> str:
        calls["summary"] += 1
        return "earlier reads summarised"

    async def handler(request: Any) -> Any:
        seen["messages"] = list(request.messages)
        return "sent"

    mw._acreate_summary = _summary
    await mw.awrap_model_call(_request(mw, messages, system), handler)
    assert calls["summary"] == 1
    assert seen["messages"][0].additional_kwargs.get("lc_source") == "summarization"
    assert mw._count_tokens(seen["messages"], system, []) <= SMALL_CEILING


async def test_on_the_overflow_path_the_tail_is_not_judged_final(tmp_path: Path) -> None:
    """A request UNDER the ceiling that the server refused with
    ContextOverflowError reaches the cutoff too, and there deepagents clips
    the kept tail AFTER the cutoff is chosen (`_aclip_overflow_tail`). Head +
    summary + tail is no floor on that path, so the guard must not refuse it.
    Here the shed message is smaller than the summary that replaces it: 12,378
    tokens sent, 12,389 counted as "summary + tail"."""
    from langchain_core.exceptions import ContextOverflowError

    mw = _reviewer(tmp_path)
    messages = [HumanMessage(content="go", id="h0"), *_turn("B", 2, 24620)]
    assert mw._count_tokens(messages, None, []) == 12378  # premise: under 12,384
    sent: list[list[Any]] = []

    async def _summary(_messages: list[Any]) -> str:
        return ""

    async def handler(request: Any) -> Any:
        sent.append(list(request.messages))
        if len(sent) == 1:
            raise ContextOverflowError("the server's count was higher")
        return "sent"

    mw._acreate_summary = _summary
    assert await mw.awrap_model_call(_request(mw, messages, None), handler) is not None
    assert len(sent) == 2
    assert sent[1][0].additional_kwargs.get("lc_source") == "summarization"
