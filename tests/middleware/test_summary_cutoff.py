"""The compaction cutoff a parallel tool-call fan-out collapses (OPEN-203).

**The measured failure.** One Arm-A case of `scripts/out/open193-ab/
gen_and_run_v2.py` (run `77e3d0440c40`, 2026-12-17, Vaayu, rc=0, wall 4249.3 s)
made SIX `"summary": true` model calls. Four of them fired at 962 / 1,449 / 983
/ 971 input tokens -- one per subagent invocation, immediately after that
invocation's FIRST model call -- against Arm A's 13,926-token trigger, at
148-157 s each, ~610 s of the run. The preserved evidence is in
`scripts/out/open203/evidence/`; `77e3d0440c40-t1-tester.md` (1,440 B) is the
correctness proof: its first summary block holds EXACTLY ONE message, the
tester's opening `HumanMessage` -- the PROJECT FILES listing plus the verbatim
task request -- so from turn 2 that agent read a <=250-token summary of its own
instructions instead of the instructions.

**The mechanism, traced to a line.** The coder's first turn fans out 13
parallel `read_file` calls (debug log rows 48-60, all at t=0.00) and the 13
results land in one batch 40 ms later (rows 61-73), so before the SECOND model
call the conversation is already `[task_prompt, AIMessage(13 tool_calls),
ToolMessage x 13]` ~= 25 k tokens -- over the trigger.
`_find_token_based_cutoff` (`langchain/agents/middleware/summarization.py:637`)
then binary-searches for the earliest index whose suffix fits the `keep` budget
and lands inside that one tool batch, and `_find_safe_cutoff_point` (`:763`)
walks the index BACKWARD to the `AIMessage` owning the matching `tool_calls` --
index 1. `messages[:1]` is the opening task prompt and nothing else.

So the compaction pays a full model call to shed ~4 % of the conversation,
leaves the tail still over the trigger (so the next turn summarizes again), and
destroys the agent's verbatim instructions. **`keep` is not the lever:** every
candidate index inside the batch collapses to 1 whatever `keep` is.

**What was ALSO established and is NOT the cause.** `_count_tokens`
(`deepagents/middleware/summarization.py:940`) really does count the system
message and the tool schemas -- `counted_messages = [system_message,
*messages]`, `tools=tools` -- so a large prompt does move the trigger. It did
not fire this bug: the real Arm-A coder's turn-1 count is 5,403 (10,751-char
system head + 10 tool schemas + the opening message) against a 13,926 trigger,
and the server billed 5,154 for that call. The brief's leading hypothesis is
therefore wrong for this run, and these tests pin the measurement that says so.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from rudra.config import AgentConfig
from rudra.llm import build_model
from rudra.middleware.summary_cap import (
    SUMMARY_MIDDLEWARE_NAME,
    capped_summarization_middleware,
)
from tests.test_llm_factory import make_config

# Arm A's window, verbatim from scripts/out/open193-ab/gen_and_run_v2.py's
# write_config: `context_tokens = 16384`. 0.85 x 16384 = 13,926 (the trigger)
# and 0.10 x 16384 = 1,638 (the keep budget).
ARM_A_CONTEXT_TOKENS = 16384
ARM_A_TRIGGER = 13926


def _cfg(context_tokens: int | None = ARM_A_CONTEXT_TOKENS) -> Any:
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


def _summarizer(
    tmp_path: Path,
    *,
    context_tokens: int | None = ARM_A_CONTEXT_TOKENS,
    usage: Any = None,
    trace: Any = None,
) -> Any:
    cfg = _cfg(context_tokens)
    return capped_summarization_middleware(
        build_model("coder", cfg),
        _backend(tmp_path),
        max_tokens=250,
        provider="vaayu",
        role="coder",
        usage=usage,
        trace=trace,
    )


def _task_prompt() -> HumanMessage:
    """The opening `HumanMessage`: the PROJECT FILES listing plus the verbatim
    request. Sized from the real one (`77e3d0440c40-t1-tester.md`)."""
    return HumanMessage(content="## PROJECT FILES\n" + "p" * 3600, id="h0")


def _fanout(n: int = 13) -> list[Any]:
    """The measured shape: one task prompt, one AI turn that fans out `n`
    parallel `read_file` calls, and all `n` results back in one batch."""
    calls = [
        {
            "name": "read_file",
            "args": {"file_path": f"/widgets/w{i:02d}.py"},
            "id": f"c{i}",
            "type": "tool_call",
        }
        for i in range(n)
    ]
    ai = AIMessage(
        content="I'll read all 13 widget modules to extract their identity tokens.",
        tool_calls=calls,
        id="a0",
        # What the provider billed for the call that produced this message.
        usage_metadata={"input_tokens": 5154, "output_tokens": 343, "total_tokens": 5497},
        response_metadata={"model_provider": "openai"},
    )
    results = [ToolMessage(content="x" * 6200, tool_call_id=f"c{i}", id=f"t{i}") for i in range(n)]
    return [_task_prompt(), ai, *results]


def _second_batch(messages: list[Any]) -> list[Any]:
    """`messages` plus a second, small AI/tool turn -- the state at which a
    cutoff lands OUTSIDE the first fan-out and a real compaction is possible."""
    ai = AIMessage(
        content="Now I'll write the registry.",
        tool_calls=[
            {
                "name": "write_file",
                "args": {"file_path": "/docs/REGISTRY.md", "content": "z" * 400},
                "id": "c99",
                "type": "tool_call",
            }
        ],
        id="a1",
        usage_metadata={"input_tokens": 25538, "output_tokens": 681, "total_tokens": 26219},
        response_metadata={"model_provider": "openai"},
    )
    return [
        *messages,
        ai,
        ToolMessage(content="Wrote /docs/REGISTRY.md", tool_call_id="c99", id="t99"),
    ]


def _tail_tokens(mw: Any, messages: list[Any]) -> int:
    """The counter the binary search itself uses -- provider-reported scaling
    off, so a stale `usage_metadata` cannot inflate it."""
    return mw._lc_helper._partial_token_counter(messages)


# --- the diagnosis ---------------------------------------------------------


def test_a_fanout_conversation_is_over_the_arm_a_trigger(tmp_path: Path) -> None:
    """The premise: 13 parallel reads put the conversation over the trigger
    before the second model call. Without this the rest proves nothing."""
    mw = _summarizer(tmp_path)
    messages = _fanout()
    total = mw._count_tokens(messages, None, None)
    assert total > ARM_A_TRIGGER
    assert mw._should_summarize(messages, total) is True


def test_the_trigger_counts_the_system_message_and_the_tool_schemas(tmp_path: Path) -> None:
    """Pins the fact the brief's leading hypothesis rests on -- true, and not
    what fired here. A Rudra-sized head raises the count but, at Arm A's
    window, nowhere near the 13,926 trigger on a one-message conversation."""
    mw = _summarizer(tmp_path)
    opening = [_task_prompt()]
    system = SystemMessage(content="s" * 10751)  # the real coder head's size
    bare = mw._count_tokens(opening, None, None)
    with_head = mw._count_tokens(opening, system, None)
    assert with_head > bare
    assert mw._should_summarize(opening, with_head) is False


def test_the_cutoff_a_fanout_collapses_sheds_only_the_task_prompt(tmp_path: Path) -> None:
    """The bug itself, upstream of Rudra: the backward walk in
    `_find_safe_cutoff_point` makes index 1 the only reachable cutoff, so the
    one message compaction can offload is the verbatim task request."""
    mw = _summarizer(tmp_path)
    messages = _fanout()
    upstream = mw._lc_helper._determine_cutoff_index(messages)
    assert upstream == 1
    shed, preserved = mw._partition_messages(messages, upstream)
    assert [type(m).__name__ for m in shed] == ["HumanMessage"]
    assert shed[0].id == "h0"
    # ...and it buys nothing: the tail it leaves is still over the trigger, so
    # the next turn summarizes again. That is the ~610 s and the 1,440-byte
    # tester history file in one line.
    assert _tail_tokens(mw, preserved) > ARM_A_TRIGGER


# --- the fix ---------------------------------------------------------------


def test_a_compaction_that_leaves_the_tail_over_the_trigger_is_refused(tmp_path: Path) -> None:
    """Rudra's rule: a cutoff the backward walk has made useless does not
    happen. Cutoff 0 is deepagents' own "can't summarize" branch
    (`awrap_model_call`), which calls the handler with the messages unchanged
    -- no summary model call, no offload, nothing shed."""
    mw = _summarizer(tmp_path)
    assert mw._determine_cutoff_index(_fanout()) == 0


def test_the_opening_task_prompt_survives_a_refused_compaction(tmp_path: Path) -> None:
    """The correctness half. With the cutoff refused, nothing is partitioned,
    so the verbatim request is still message 0 of what the model is sent."""
    mw = _summarizer(tmp_path)
    messages = _fanout()
    cutoff = mw._determine_cutoff_index(messages)
    shed, preserved = mw._partition_messages(messages, cutoff)
    assert shed == []
    assert preserved[0].id == "h0"
    assert isinstance(preserved[0], HumanMessage)


def test_a_real_compaction_does_still_shed_the_task_prompt(tmp_path: Path) -> None:
    """**The boundary of this fix, pinned rather than implied.**

    OPEN-203 stops the compaction that could shed NOTHING BUT the task
    prompt. It does not pin the task prompt against a compaction that sheds
    the conversation with it -- that one is compaction working as designed,
    and upstream's contract is that the summary carries the gist forward.

    A durable pin is NOT available at this item's scope. It would need
    `_apply_event_to_messages` and `_compute_state_cutoff` overridden too (the
    effective message list is rebuilt from `_summarization_event` on every
    later turn, so a pin applied only in `_partition_messages` lasts exactly
    one call), and `SummarizationToolMiddleware._run_compact`
    (`deepagents/middleware/summarization.py:2027-2044`) calls both of those
    on its OWN inner summarizer -- which OPEN-202 records is built by the
    factory from the raw model, not by Rudra. Overriding them on one path
    only would have the two paths reconstruct the same state field
    differently. Unifying them is OPEN-202's fix, not this one's.
    """
    mw = _summarizer(tmp_path)
    messages = _second_batch(_fanout())
    cutoff = mw._determine_cutoff_index(messages)
    shed, _ = mw._partition_messages(messages, cutoff)
    assert any(m.id == "h0" for m in shed)


def test_a_real_compaction_still_fires(tmp_path: Path) -> None:
    """The guard must not switch compaction off. Once a second AI/tool turn
    exists the cutoff lands outside the first fan-out, sheds the whole batch,
    and brings the tail under the trigger -- so it is allowed."""
    mw = _summarizer(tmp_path)
    messages = _second_batch(_fanout())
    cutoff = mw._determine_cutoff_index(messages)
    assert cutoff > 1
    shed, preserved = mw._partition_messages(messages, cutoff)
    assert len(shed) > 1
    assert _tail_tokens(mw, shed) > ARM_A_TRIGGER
    assert _tail_tokens(mw, preserved) < ARM_A_TRIGGER


def test_the_guard_reads_the_tail_without_provider_reported_scaling(tmp_path: Path) -> None:
    """The trap this guard must not fall into. The preserved tail of a REAL
    compaction ends up holding an `AIMessage` whose `usage_metadata` reports
    the 26,219 tokens of the call made BEFORE compaction, and
    `_should_summarize` consults exactly that number
    (`_should_summarize_based_on_reported_tokens`). Judging the tail with it
    would refuse the real compaction too."""
    mw = _summarizer(tmp_path)
    messages = _second_batch(_fanout())
    cutoff = mw._lc_helper._determine_cutoff_index(messages)
    tail = messages[cutoff:]
    assert _tail_tokens(mw, tail) < ARM_A_TRIGGER
    # the stale-reported path says the opposite about the same messages
    assert mw._should_summarize(tail, _tail_tokens(mw, tail)) is True


def test_a_summary_of_nothing_but_a_previous_summary_is_refused(tmp_path: Path) -> None:
    """The second small summary the run paid 157.23 s for: its offload block
    (`77e3d0440c40-t1-tester.md`, `## Summarized at ...T05:46:39`) has NOTHING
    under it, because `_filter_summary_messages` drops a previous summary
    `HumanMessage` from the offload. Same shape, same refusal."""
    mw = _summarizer(tmp_path)
    prior = HumanMessage(
        content="You are in the middle of a conversation that has been summarized.",
        additional_kwargs={"lc_source": "summarization"},
        id="s0",
    )
    messages = [prior, *_fanout()[1:]]
    assert mw._determine_cutoff_index(messages) == 0


# --- end to end: no model call is made ------------------------------------


async def test_a_refused_compaction_makes_no_model_call_at_all(tmp_path: Path) -> None:
    """The acceptance condition, through the real `awrap_model_call`.

    The point of this item is not an index -- it is 148-157 s per invocation
    that must stop being spent. So this drives the middleware the way a run
    does (`agent.astream` -> `awrap_model_call`) and asserts that NO
    `summary: true` `model_call` record was written and that the handler was
    handed the conversation untouched, task prompt first.

    It is also safe offline for the reason it is testing: the Arm-A model
    points at a `localhost` URL nothing is serving, so a regression that let
    the summary through could not quietly pass -- it has nowhere to call.
    """
    from langchain.agents.middleware.types import ModelRequest

    from tests.context.test_cached_tokens import _capture_records

    mw = _summarizer(tmp_path)
    messages = _fanout()
    seen: dict[str, Any] = {}

    async def handler(request: ModelRequest) -> Any:
        seen["messages"] = list(request.messages)
        return "model response"

    request = ModelRequest(
        model=mw.model,
        messages=messages,
        system_message=SystemMessage(content="s" * 10751),
        tool_choice=None,
        tools=[],
        response_format=None,
        state={"messages": messages},
        runtime=None,
    )
    read, restore = _capture_records()
    try:
        response = await mw.awrap_model_call(request, handler)
        records = read()
    finally:
        restore()

    from rudra.context.middleware import MODEL_CALL_KIND

    # A compaction that HAPPENED returns an `ExtendedModelResponse` carrying a
    # `_summarization_event` state update; a refused one returns the handler's
    # own response untouched. That is the difference, stated directly.
    assert not hasattr(response, "command"), f"a compaction ran: {response!r}"
    assert response == "model response"
    assert [r for r in records if r.get("kind") == MODEL_CALL_KIND and r.get("summary")] == []
    # the conversation reached the model as it stood -- nothing summarized,
    # nothing replaced, the verbatim request still first.
    assert [m.id for m in seen["messages"]] == [m.id for m in messages]
    assert seen["messages"][0].id == "h0"


# --- the seam --------------------------------------------------------------


def test_the_guarded_summarizer_is_still_replaceable_by_name(tmp_path: Path) -> None:
    """Load-bearing. `_DeepAgentsSummarizationMiddleware.name` returns
    `type(self).__name__` for a SUBCLASS, so a subclass that does not override
    it stops matching deepagents' own by name and `_apply_custom_middleware`
    JOINS instead of replacing -- two summarizers, every conversation
    summarized twice."""
    assert _summarizer(tmp_path).name == SUMMARY_MIDDLEWARE_NAME


def test_the_guarded_summarizer_keeps_every_upstream_default(tmp_path: Path) -> None:
    """Rudra now builds the class itself rather than calling
    `create_summarization_middleware`, so this is the drift pin: every
    argument that factory would have chosen must still be what we chose.

    Built with no `max_seq_len`, so no pre-send ceiling: with one, the trigger
    also carries OPEN-222's ceiling clause on top of upstream's, pinned in
    `tests/middleware/test_prompt_ceiling.py`."""
    from deepagents.middleware.summarization import create_summarization_middleware

    plain = create_summarization_middleware(build_model("coder", _cfg()), _backend(tmp_path))
    ours = _summarizer(tmp_path)
    assert ours._lc_helper.trigger == plain._lc_helper.trigger
    assert ours._lc_helper.keep == plain._lc_helper.keep
    assert ours._lc_helper.summary_prompt == plain._lc_helper.summary_prompt
    assert ours._lc_helper.trim_tokens_to_summarize == plain._lc_helper.trim_tokens_to_summarize
    assert ours._truncate_args_trigger == plain._truncate_args_trigger
    assert ours._truncate_args_keep == plain._truncate_args_keep
    assert ours._max_arg_length == plain._max_arg_length
    assert ours._truncation_text == plain._truncation_text


def test_without_a_model_profile_the_guard_is_inert(tmp_path: Path) -> None:
    """`context_tokens` unset -> no profile -> trigger `('tokens', 170000)`,
    keep `('messages', 6)`. A 25 k fan-out is nowhere near 170 k, so nothing
    summarizes and the guard has nothing to judge."""
    mw = _summarizer(tmp_path, context_tokens=None)
    messages = _fanout()
    assert mw._should_summarize(messages, mw._count_tokens(messages, None, None)) is False


# --- the record (CLAUDE.md 8a) ---------------------------------------------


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


def test_a_refused_compaction_is_counted_and_announced(tmp_path: Path) -> None:
    """A guard that stops something must log what the something would have
    cost (CLAUDE.md 8a). A refusal leaves no mark on `calls`, `seconds` or
    `compactions` -- the run simply looks smaller -- so it needs its own
    number and its own NOTICE, carrying the tokens it declined to shed."""
    from rudra.middleware.summary_cutoff import SUMMARY_CUTOFF_NOTICE

    usage, trace = _Usage(), _Trace()
    mw = _summarizer(tmp_path, usage=usage, trace=trace)
    assert mw._determine_cutoff_index(_fanout()) == 0
    assert usage.refusals == ["coder"]
    assert len(trace.notices) == 1
    text, role, name = trace.notices[0]
    assert role == "coder"
    assert name == SUMMARY_CUTOFF_NOTICE
    assert "13926" in text.replace(",", "")  # the threshold it was judged against


def test_an_allowed_compaction_is_neither_counted_nor_announced(tmp_path: Path) -> None:
    usage, trace = _Usage(), _Trace()
    mw = _summarizer(tmp_path, usage=usage, trace=trace)
    assert mw._determine_cutoff_index(_second_batch(_fanout())) > 1
    assert usage.refusals == []
    assert trace.notices == []


def test_bookkeeping_never_ends_a_run(tmp_path: Path) -> None:
    """Every writer in 8a swallows its own failure."""

    class _Boom:
        def record_summary_refused(self, role: str) -> None:
            raise RuntimeError("counter down")

        def notice(self, text: str, *, role: str = "", name: str = "") -> None:
            raise RuntimeError("trace down")

    mw = _summarizer(tmp_path, usage=_Boom(), trace=_Boom())
    assert mw._determine_cutoff_index(_fanout()) == 0


def test_the_usage_counter_reaches_usage_json() -> None:
    from rudra.context.usage import RunUsage

    usage = RunUsage()
    usage.record_summary_refused("coder")
    assert usage.as_dict()["coder"]["summaries_refused"] == 1


# --- both real stacks carry the record ------------------------------------


def test_the_subagent_stack_hands_the_summarizer_its_usage_and_trace(tmp_path: Path) -> None:
    """A counter nothing is wired into counts nothing. The subagent stack is
    the one that produced all four measured refusals' worth of waste."""
    from rudra.subagents.build import _middleware_for
    from rudra.subagents.registry import REGISTRY
    from tests.test_subagents_build import FakeContext, FakeGate, FakeMiddleware

    cfg = _cfg()
    usage, trace = _Usage(), _Trace()
    context = FakeContext(
        project_path=tmp_path,
        backend=_backend(tmp_path),
        gate=FakeGate(middleware=FakeMiddleware(), interrupt_on={}),
        console=None,
        cfg=cfg,
        usage=usage,
        trace=trace,
    )
    middleware = _middleware_for(REGISTRY["coder"], context, build_model("coder", cfg))
    summarizers = [m for m in middleware if getattr(m, "name", None) == SUMMARY_MIDDLEWARE_NAME]
    assert len(summarizers) == 1
    assert summarizers[0].usage is usage
    assert summarizers[0].trace is trace
    assert summarizers[0].role == "coder"


def test_the_planner_stack_hands_the_summarizer_its_usage_and_trace(tmp_path: Path) -> None:
    from rudra.agent.planner_agent import build_planner_middleware

    usage, trace = _Usage(), _Trace()
    middleware = build_planner_middleware(
        task="t",
        backend=_backend(tmp_path),
        summary_model=build_model("planner", _cfg()),
        summary_provider="vaayu",
        summary_max_tokens=250,
        usage=usage,
        trace=trace,
    )
    summarizers = [m for m in middleware if getattr(m, "name", None) == SUMMARY_MIDDLEWARE_NAME]
    assert len(summarizers) == 1
    assert summarizers[0].usage is usage
    assert summarizers[0].trace is trace
    assert summarizers[0].role == "planner"
