"""OPEN-255: an answer the overflow clip rewrote is not a repeat.

**The mechanism (deepagents 0.7.4).** When a model call raises
`ContextOverflowError` while `should_summarize` was False, deepagents compacts
and also clips the kept tail's last ToolMessage batch in place
(`middleware/summarization.py:1378-1397`, async `:1512-1531`). A `read_file`
answer becomes its first 4,000 characters plus a notice
(`middleware/_overflow_clip.py:76-93`); any other answer is written to
`/large_tool_results/` and replaced by a pointer (`_message_eviction.py:119-142`).
Both keep the original message id, and the `Command` update (`:1449-1450`)
puts them in state, where `add_messages` overwrites the originals by id.

The answer is still ABOVE the compaction's cutoff, so OPEN-229's rule kept
counting it, and the repeat guard refused an identical re-read with "That
earlier result is still current -- use it" while the model held 4,000
characters of it, or none. Never observed; reachable on the anthropic, google
and OpenAI-wire adapters, not on Vaayu (the local note's §2).

Every clipped message here is built by deepagents' own functions, never by a
hand-written copy, and the last tests drive a compiled `create_deep_agent`
graph with Rudra's own summarizer (`summary_cutoff.py::build_summarizer`).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from deepagents.middleware._message_eviction import _offload_tool_message_content
from deepagents.middleware._overflow_clip import _slice_read_file_tm
from langchain_core.exceptions import ContextOverflowError
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from rudra.middleware.repeat_guard import RepeatGuardMiddleware
from rudra.trace.stream import REFUSAL_KEY

# One read_file page of a long file: 100 numbered lines, ~20,000 characters,
# far over the clip's 4,000.
BIG = "".join(f"{n:6d}\t{'x' * 190}\n" for n in range(1, 101))
SMALL = "     1\t[project]\n     2\tname = 'unitbox'"


def _tool_call(call_id: str, name: str = "read_file", **args) -> dict:
    return {"name": name, "args": args, "id": call_id, "type": "tool_call"}


def _request(tool_call: dict, state=None):
    return SimpleNamespace(tool_call=tool_call, state=state)


def _event(cutoff: int) -> dict:
    return {
        "cutoff_index": cutoff,
        "summary_message": HumanMessage(
            content="summary", additional_kwargs={"lc_source": "summarization"}
        ),
        "file_path": None,
    }


def _refused(result) -> bool:
    return bool(getattr(result, "additional_kwargs", {}).get(REFUSAL_KEY))


class _Backend:
    """A tool handler that answers with `result` and counts real calls."""

    def __init__(self, result: str = BIG):
        self.result = result
        self.calls = 0

    def __call__(self, request):
        self.calls += 1
        return ToolMessage(
            content=self.result,
            tool_call_id=request.tool_call.get("id") or "",
            name=request.tool_call.get("name"),
        )


READ_1 = _tool_call("c1", file_path="/notes.txt")
READ_2 = _tool_call("c2", file_path="/notes.txt")


def _answer(content: str, call_id: str = "c1", name: str = "read_file") -> ToolMessage:
    return ToolMessage(content=content, tool_call_id=call_id, name=name, id=f"t-{call_id}")


def _clipped(content: str = BIG) -> ToolMessage:
    """deepagents' own read_file clip of the answer to c1."""
    return _slice_read_file_tm(_answer(content), "/notes.txt")


def _conversation(answer: ToolMessage, read: dict = READ_2) -> list:
    """task, the read, its answer as state now holds it, the re-read."""
    return [
        HumanMessage(content="read it", id="h0"),
        AIMessage(content="", tool_calls=[READ_1], id="a1"),
        answer,
        AIMessage(content="", tool_calls=[read], id="a2"),
    ]


def _guard_after_first_read(tmp_path, content: str = BIG):
    guard = RepeatGuardMiddleware(project_path=tmp_path)
    backend = _Backend(content)
    first = guard.wrap_tool_call(
        _request(READ_1, {"messages": _conversation(_answer(""))[:2]}), backend
    )
    assert backend.calls == 1 and not _refused(first)
    return guard, backend


# --- the fix -----------------------------------------------------------------


def test_the_clip_is_deepagents_own_and_keeps_the_id():
    """What the rest of this file stands on: the clip keeps the id and drops
    everything past 4,000 characters."""
    clipped = _clipped()
    assert clipped.id == "t-c1" and clipped.tool_call_id == "c1"
    assert clipped.content.startswith(BIG[:4_000])
    assert not clipped.content.startswith(BIG)
    assert "truncated due to context window size limits" in clipped.content


@pytest.mark.parametrize("state_event", [None, 1], ids=["no-event", "with-its-compaction"])
def test_a_re_read_of_a_clipped_answer_runs(tmp_path, state_event):
    """The clip comes with a compaction (cutoff 1 sheds the task message),
    but the rule reads the message, not the event."""
    guard, backend = _guard_after_first_read(tmp_path)
    state = {"messages": _conversation(_clipped())}
    if state_event is not None:
        state["_summarization_event"] = _event(state_event)

    result = guard.wrap_tool_call(_request(READ_2, state), backend)

    assert backend.calls == 2, "the re-read must reach the backend"
    assert not _refused(result)
    assert result.content == BIG


async def test_the_async_path_lets_a_clipped_answer_be_re_read(tmp_path):
    guard = RepeatGuardMiddleware(project_path=tmp_path)
    calls = []

    async def handler(request):
        calls.append(request.tool_call["id"])
        return ToolMessage(content=BIG, tool_call_id=request.tool_call["id"])

    await guard.awrap_tool_call(_request(READ_1, {"messages": []}), handler)
    state = {"messages": _conversation(_clipped()), "_summarization_event": _event(1)}
    result = await guard.awrap_tool_call(_request(READ_2, state), handler)

    assert calls == ["c1", "c2"]
    assert not _refused(result)


def test_the_re_read_answer_counts_from_then_on(tmp_path):
    """Once the re-read has run, ITS answer is whole in the conversation, so
    the next identical read is a repeat again."""
    guard, backend = _guard_after_first_read(tmp_path)
    conversation = _conversation(_clipped())
    guard.wrap_tool_call(_request(READ_2, {"messages": conversation}), backend)

    read_3 = _tool_call("c3", file_path="/notes.txt")
    later = [
        *conversation,
        _answer(BIG, "c2"),
        AIMessage(content="", tool_calls=[read_3], id="a3"),
    ]
    result = guard.wrap_tool_call(_request(read_3, {"messages": later}), backend)

    assert backend.calls == 2
    assert _refused(result)


def test_an_offloaded_glob_answer_no_longer_counts(tmp_path):
    """The clip's other half: a non-read answer in the batch is written to
    `/large_tool_results/` and replaced by a pointer, id kept. The model holds
    the pointer, not the listing, so the identical search is not a repeat."""
    from deepagents.backends.filesystem import FilesystemBackend

    glob_1 = _tool_call("g1", name="glob", pattern="**/*.py")
    glob_2 = _tool_call("g2", name="glob", pattern="**/*.py")
    listing = "\n".join(f"/pkg/module_{n}.py" for n in range(400))
    guard = RepeatGuardMiddleware(project_path=tmp_path)
    backend = _Backend(listing)
    guard.wrap_tool_call(_request(glob_1, {"messages": []}), backend)

    stub = _offload_tool_message_content(
        _answer(listing, "g1", name="glob"),
        listing,
        FilesystemBackend(root_dir=str(tmp_path), virtual_mode=True),
        "/large_tool_results",
    )
    assert stub is not None and stub.id == "t-g1" and stub.content != listing
    state = {
        "messages": [
            HumanMessage(content="look", id="h0"),
            AIMessage(content="", tool_calls=[glob_1], id="a1"),
            stub,
            AIMessage(content="", tool_calls=[glob_2], id="a2"),
        ]
    }
    result = guard.wrap_tool_call(_request(glob_2, state), backend)

    assert backend.calls == 2
    assert not _refused(result)


# --- what still refuses ------------------------------------------------------


def test_a_re_read_of_an_unclipped_answer_is_still_refused_word_for_word(tmp_path):
    guard, backend = _guard_after_first_read(tmp_path)

    result = guard.wrap_tool_call(
        _request(READ_2, {"messages": _conversation(_answer(BIG))}), backend
    )

    assert backend.calls == 1
    assert _refused(result)
    assert result.content == (
        "Already read: `read_file` on 'notes.txt' was answered earlier in this "
        "turn and nothing has changed it since, so it was not run again. That "
        "earlier result is still current -- use it. To see something else, call "
        "a different path or pattern; to change the file, write or edit it."
    )


def test_a_short_answer_the_clip_kept_whole_is_still_refused(tmp_path):
    """Under 4,000 characters the clip keeps every character and appends its
    notice. The whole answer is still in view, so the re-read is a repeat."""
    guard, backend = _guard_after_first_read(tmp_path, SMALL)
    clipped = _clipped(SMALL)
    assert clipped.content.startswith(SMALL) and clipped.content != SMALL

    result = guard.wrap_tool_call(_request(READ_2, {"messages": _conversation(clipped)}), backend)

    assert backend.calls == 1
    assert _refused(result)


def test_text_appended_after_the_guard_is_not_a_rewrite(tmp_path):
    """`MachinePathMiddleware` sits OUTSIDE the guard and appends its hint to
    a successful "No files found" glob (`machine_paths.py:337`), so state
    holds more than the guard counted. Appending is not losing anything:
    OPEN-134's repeated interpreter search must still be deduped."""
    hunt_1 = _tool_call("g1", name="glob", pattern="/usr/bin/python*")
    hunt_2 = _tool_call("g2", name="glob", pattern="/usr/bin/python*")
    guard = RepeatGuardMiddleware(project_path=tmp_path)
    backend = _Backend("No files found")
    guard.wrap_tool_call(_request(hunt_1, {"messages": []}), backend)
    state = {
        "messages": [
            HumanMessage(content="find python", id="h0"),
            AIMessage(content="", tool_calls=[hunt_1], id="a1"),
            _answer("No files found\n\n[the machine-path hint]", "g1", name="glob"),
            AIMessage(content="", tool_calls=[hunt_2], id="a2"),
        ]
    }

    result = guard.wrap_tool_call(_request(hunt_2, state), backend)

    assert backend.calls == 1
    assert _refused(result)


def test_an_answer_the_guard_cannot_compare_keeps_counting(tmp_path):
    """Content that is no longer a string cannot be compared, and a case the
    guard cannot place is refused as before."""
    guard, backend = _guard_after_first_read(tmp_path)
    blocks = ToolMessage(content=[{"type": "text", "text": "x"}], tool_call_id="c1", id="t-c1")

    result = guard.wrap_tool_call(_request(READ_2, {"messages": _conversation(blocks)}), backend)

    assert backend.calls == 1
    assert _refused(result)


def test_a_windowed_read_is_never_refused(tmp_path):
    """What the clip's notice asks for. A read with offset/limit is another
    signature (`_key_args`), so it runs whether or not the answer was clipped."""
    guard, backend = _guard_after_first_read(tmp_path)
    conversation = _conversation(_answer(BIG))
    for n, (offset, limit) in enumerate([(0, 40), (40, 40), (80, 40)], start=3):
        window = _tool_call(f"c{n}", file_path="/notes.txt", offset=offset, limit=limit)
        result = guard.wrap_tool_call(_request(window, {"messages": conversation}), backend)
        assert not _refused(result), (offset, limit)

    assert backend.calls == 4


def test_a_shed_answer_behaves_as_open_229_left_it(tmp_path):
    """Below the cutoff is gone, as before; the clip rule changes nothing there.
    The re-read runs, and its own answer then counts."""
    guard, backend = _guard_after_first_read(tmp_path)
    conversation = _conversation(_answer(BIG))
    guard.wrap_tool_call(
        _request(READ_2, {"messages": conversation, "_summarization_event": _event(3)}),
        backend,
    )
    assert backend.calls == 2, "c1's answer at index 2 is below the cut at 3"

    read_3 = _tool_call("c3", file_path="/notes.txt")
    later = [*conversation, _answer(BIG, "c2"), AIMessage(content="", tool_calls=[read_3])]
    result = guard.wrap_tool_call(
        _request(read_3, {"messages": later, "_summarization_event": _event(3)}), backend
    )

    assert backend.calls == 2
    assert _refused(result)


def test_the_runner_reads_the_rule_the_middleware_reads():
    """One definition of a rewritten answer, two guards (OPEN-229's identity
    pin, `compaction_cutoff`, applied to this rule)."""
    from rudra.middleware import repeat_guard
    from rudra.subagents import runner

    assert runner.answer_mark is repeat_guard.answer_mark
    assert runner.rewritten_answers is repeat_guard.rewritten_answers


# --- the real graph ----------------------------------------------------------
#
# A compiled `create_deep_agent` graph, Rudra's own summarizer, and a scripted
# model whose second call raises ContextOverflowError once. The window is
# 40,000 tokens, so the trigger (0.85) is never reached and the keep budget
# (0.10) is 4,000 tokens, under one 100-line page of BIG: the overflow path
# compacts at cutoff 1 and the read's answer is the whole kept tail, so it is
# clipped (`_overflow_clip.py:157`).

PROFILE = {"max_input_tokens": 40_000}


class _Scripted(BaseChatModel):
    """Answers with the next scripted message, then repeats the last one.
    Call `overflow_at` raises ContextOverflowError once and is then retried
    by the summarizer, the way a provider's refusal is."""

    replies: list
    calls: int = 0
    overflow_at: int | None = None
    overflowed: bool = False

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        if self.calls == self.overflow_at and not self.overflowed:
            self.overflowed = True
            raise ContextOverflowError("prompt is too long")
        reply = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=reply)])


def _read(call_id: str) -> dict:
    return _tool_call(call_id, file_path="/notes.txt")


class _StateSpy:
    """Records, per tool call, the state the tool node handed the call."""

    def __init__(self):
        from langchain.agents.middleware.types import AgentMiddleware

        spy = self

        class Spy(AgentMiddleware):
            def wrap_tool_call(self, request, handler):
                spy.seen[request.tool_call["id"]] = request.state
                result = spy.results[request.tool_call["id"]] = handler(request)
                return result

            async def awrap_tool_call(self, request, handler):
                spy.seen[request.tool_call["id"]] = request.state
                result = spy.results[request.tool_call["id"]] = await handler(request)
                return result

        self.seen: dict[str, dict] = {}
        self.results: dict[str, ToolMessage] = {}
        self.middleware = Spy()


def _graph(tmp_path, turns, *, overflow_at=1, extra=()):
    from deepagents import create_deep_agent
    from deepagents.backends.filesystem import FilesystemBackend

    from rudra.middleware.summary_cutoff import build_summarizer

    (tmp_path / "notes.txt").write_text(
        "".join(f"{'x' * 190}\n" for _ in range(100)), encoding="utf-8"
    )
    backend = FilesystemBackend(root_dir=str(tmp_path), virtual_mode=True)
    summarizer = build_summarizer(
        _Scripted(replies=[AIMessage(content="SUMMARY")], profile=PROFILE), backend, role="coder"
    )
    return create_deep_agent(
        model=_Scripted(replies=turns, overflow_at=overflow_at, profile=PROFILE),
        tools=[],
        backend=backend,
        middleware=[*extra, RepeatGuardMiddleware(project_path=tmp_path), summarizer],
    )


def _answers(messages: list) -> dict[str, ToolMessage]:
    return {m.tool_call_id: m for m in messages if isinstance(m, ToolMessage)}


async def test_on_the_real_graph_the_clipped_answer_is_what_the_next_call_sees(tmp_path):
    """The premise, pinned on the real graph: the clip replaced the answer in
    place (one message for c1, not two), and that replacement is what the
    next tool call's `request.state` holds."""
    spy = _StateSpy()
    turns = [AIMessage(content="", tool_calls=[_read(c)]) for c in ("c1", "c2")]
    agent = _graph(tmp_path, [*turns, AIMessage(content="done")], extra=[spy.middleware])

    await agent.ainvoke({"messages": [{"role": "user", "content": "read it"}]})

    state = spy.seen["c2"]
    for_c1 = [m for m in state["messages"] if isinstance(m, ToolMessage) and m.tool_call_id == "c1"]
    assert len(for_c1) == 1, "add_messages overwrote the original by id"
    assert state["_summarization_event"]["cutoff_index"] == 1, "the answer is above the cutoff"
    expected = _slice_read_file_tm(spy.results["c1"], "/notes.txt").content
    assert for_c1[0].content == expected
    assert len(spy.results["c1"].content) > 4_000 > len(expected) - 400


async def test_on_the_real_graph_a_clipped_answer_is_re_read(tmp_path):
    turns = [AIMessage(content="", tool_calls=[_read(c)]) for c in ("c1", "c2", "c3")]
    agent = _graph(tmp_path, [*turns, AIMessage(content="done")])

    final = await agent.ainvoke({"messages": [{"role": "user", "content": "read it"}]})

    answers = _answers(final["messages"])
    assert "truncated due to context window size limits" in answers["c1"].content
    assert not _refused(answers["c2"]), answers["c2"].content
    assert "truncated due to context window size limits" not in answers["c2"].content
    # c2's answer is whole in the conversation, so c3 IS a repeat.
    assert _refused(answers["c3"]), answers["c3"].content


async def test_on_the_real_graph_with_no_overflow_the_re_read_is_refused(tmp_path):
    turns = [AIMessage(content="", tool_calls=[_read(c)]) for c in ("c1", "c2")]
    agent = _graph(tmp_path, [*turns, AIMessage(content="done")], overflow_at=None)

    final = await agent.ainvoke({"messages": [{"role": "user", "content": "read it"}]})

    answers = _answers(final["messages"])
    assert "truncated" not in answers["c1"].content
    assert _refused(answers["c2"])


async def test_the_values_stream_carries_the_rewrite_in_place(tmp_path):
    """`subagents/runner.py` walks each namespace's message list by index
    (`seen`), so it meets the clip as an already-counted index whose message
    changed, never as a new message."""
    turns = [AIMessage(content="", tool_calls=[_read(c)]) for c in ("c1", "c2")]
    agent = _graph(tmp_path, [*turns, AIMessage(content="done")])
    at_two = []
    async for _namespace, values in agent.astream(
        {"messages": [{"role": "user", "content": "read it"}]},
        stream_mode="values",
        subgraphs=True,
    ):
        messages = values.get("messages", [])
        if len(messages) > 2 and isinstance(messages[2], ToolMessage):
            at_two.append("truncated due to context window size limits" in messages[2].content)

    assert at_two[0] is False and True in at_two, at_two


async def test_run_subagent_does_not_halt_a_re_read_after_a_clip(monkeypatch, tmp_path):
    """Both guards on the same state. c1 is clipped, so c2 runs and c3 is
    refused (c2's answer is whole). The runner must agree that c1's answer is
    gone, or c1, c2 and c3 are three counts and MAX_REPEATED_CALLS halts."""
    from rudra.subagents import runner
    from tests.test_subagents_runner import make_context

    turns = [AIMessage(content="", tool_calls=[_read(c)]) for c in ("c1", "c2", "c3")]
    agent = _graph(tmp_path, [*turns, AIMessage(content="done")])
    monkeypatch.setattr(runner, "build_agent", lambda spec, context, task="", **kw: agent)

    result = await runner.run_subagent("coder", "read it", context=make_context(tmp_path))

    assert result.halted_reason is None, result.halted_reason
    assert result.ok is True
    assert result.text == "done"


# --- the runner, on recorded values chunks ------------------------------------


def _runner_reads(first_answer: ToolMessage) -> list:
    """Three identical reads, the first answered by `first_answer`."""
    return [
        HumanMessage(content="read it", id="h0"),
        AIMessage(content="", tool_calls=[_read("c1")], id="a1"),
        first_answer,
        AIMessage(content="", tool_calls=[_read("c2")], id="a2"),
        _answer(BIG, "c2"),
        AIMessage(content="", tool_calls=[_read("c3")], id="a3"),
        _answer("Already read: ...", "c3"),
        AIMessage(content="done", id="a4"),
    ]


@pytest.mark.parametrize(
    ("later", "halts"),
    [
        (_clipped(), False),
        (_answer(BIG), True),
        (_answer(BIG + "\n\n[a hint appended outside the guard]"), True),
    ],
    ids=["clipped-stops-counting", "unchanged-still-counts", "appended-still-counts"],
)
async def test_the_runner_stops_counting_a_read_whose_answer_was_rewritten(
    monkeypatch, tmp_path, later, halts
):
    """The runner meets the clip as index 2 changing under it: the first chunk
    holds c1's whole answer, the next holds whatever state holds now."""
    from rudra.subagents import runner
    from tests.test_subagents_runner import make_context, stream_of

    first = _runner_reads(_answer(BIG))[:3]
    monkeypatch.setattr(runner, "build_agent", lambda spec, context, task="", **kw: object())
    monkeypatch.setattr(
        runner,
        "run_with_approvals",
        stream_of({"messages": first}, {"messages": _runner_reads(later)}),
    )

    result = await runner.run_subagent("coder", "read it", context=make_context(tmp_path))

    if halts:
        assert "'read_file' on 'notes.txt' repeated 3x" in (result.halted_reason or "")
    else:
        assert result.halted_reason is None, result.halted_reason
        assert result.text == "done"


async def _on_the_assembled_stack(monkeypatch, tmp_path, calls: list[dict]) -> dict:
    """Run `calls` through the reviewer graph `build_agent` really assembles,
    one per turn, and return the answers by call id."""
    from deepagents.backends.filesystem import FilesystemBackend
    from rich.console import Console

    import rudra.subagents.build as build
    from rudra.subagents.registry import REGISTRY
    from tests.test_subagents_build import (
        FakeCfg,
        FakeCompat,
        FakeContext,
        FakeModelConfig,
        FakeTools,
    )

    turns = [AIMessage(content="", tool_calls=[call]) for call in calls]
    monkeypatch.setattr(
        build,
        "build_model",
        lambda role, cfg=None, **kw: _Scripted(replies=[*turns, AIMessage(content="done")]),
    )
    context = FakeContext(
        project_path=tmp_path,
        backend=FilesystemBackend(root_dir=str(tmp_path), virtual_mode=True),
        gate=None,
        console=Console(quiet=True),
        cfg=FakeCfg(
            compat=FakeCompat(),
            tools=FakeTools(),
            models={"default": FakeModelConfig(context_tokens=131072)},
        ),
    )
    agent = build.build_agent(REGISTRY["reviewer"], context)
    final = await agent.ainvoke(
        {"messages": [{"role": "user", "content": "go"}]},
        config={"configurable": {"thread_id": "t"}},
    )
    return _answers(final["messages"])


async def test_on_the_assembled_stack_a_repeated_machine_path_search_is_still_deduped(
    monkeypatch, tmp_path
):
    """The claim `rewritten_answers` rests on, pinned where it holds: on the
    stack `build_agent` really assembles, `MachinePathMiddleware` runs
    outside the guard and appends to the "No files found" the guard counted.
    A rule that compared for EQUALITY would read that as a rewrite and stop
    deduping OPEN-134's interpreter hunt."""
    hunt = [_tool_call(c, name="glob", pattern="/usr/bin/python*") for c in ("g1", "g2")]

    answers = await _on_the_assembled_stack(monkeypatch, tmp_path, hunt)

    assert answers["g1"].content.startswith("No files found"), answers["g1"].content
    assert answers["g1"].content != "No files found", "the hint was appended outside the guard"
    assert _refused(answers["g2"]), answers["g2"].content


async def test_on_the_assembled_stack_an_identical_re_read_is_still_deduped(monkeypatch, tmp_path):
    """The other half of the same claim: nothing outside the guard rewrites a
    successful `read_file` answer, so the guard's own mark matches what state
    holds and the ordinary dedupe still fires. An outer middleware that ever
    rewrote one would switch the dedupe off for it, and this fails."""
    (tmp_path / "notes.txt").write_text(SMALL + "\n", encoding="utf-8")

    answers = await _on_the_assembled_stack(monkeypatch, tmp_path, [_read("c1"), _read("c2")])

    assert not _refused(answers["c1"]) and "unitbox" in answers["c1"].content
    assert _refused(answers["c2"]), answers["c2"].content
