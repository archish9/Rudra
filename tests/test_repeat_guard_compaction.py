"""OPEN-229: a read whose answer a compaction shed is not a repeat.

**The measured failure.** Reviewer replay `rv-new4-ia-ultra` (OPEN-224 round
2, run `7e27c16579b1`) read its five files at 91.7 s. A summary call
(`summary: true`, 300.4 s) shed them, the model re-read all five at 827.1 s
and got five `Already read:` answers saying "That earlier result is still
current -- use it", re-sent the same five at 970.0 s, and `MAX_REPEATED_CALLS`
stopped it: `'read_file' on 'pyproject.toml' repeated 3x -- stopping`. Its
review is one line and `Review incomplete`. `rv-new6-ia-ultra` and
`rv-new1-ultra-r1-run0` have the same shape. All three of the run archive's
`MAX_REPEATED_CALLS` halts came after a summary call in the same invocation,
and so did all 27 of its dedupe refusals.

**What the guard can see (deepagents 0.7.4).** A compaction does not touch
`messages`. It writes the private `_summarization_event` state key
(`middleware/summarization.py:135-145`), whose `cutoff_index` is an absolute
index into `messages`, and every later model call is sent `[summary] +
messages[cutoff_index:]` (`:767-804`). `create_agent` dispatches each tool
call as `Send("tools", [tool_call])` (`langchain/agents/factory.py:1881`), so
the tool node hydrates `request.state` from every channel
(`langgraph/prebuilt/tool_node.py:1298-1312`), this one included. A
ToolMessage at an index below the cutoff is gone from the conversation.

The stand-in requests below carry exactly that state. The last tests drive
the real compiled graph, so the stand-ins cannot drift from what deepagents
hands the guard (CLAUDE.md lesson 4).
"""

from __future__ import annotations

from types import SimpleNamespace

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from rudra.middleware.repeat_guard import RepeatGuardMiddleware
from rudra.trace.stream import REFUSAL_KEY

CONTENTS = '     1\t[project]\n     2\tname = "unitbox"'


class _Backend:
    """A handler that records every call it actually receives."""

    def __init__(self, result: str = CONTENTS):
        self.result = result
        self.calls = 0

    def __call__(self, request):
        self.calls += 1
        return ToolMessage(
            content=self.result,
            tool_call_id=request.tool_call.get("id") or "",
            name=request.tool_call.get("name"),
        )


def _tool_call(call_id: str, name: str = "read_file", **args) -> dict:
    return {"name": name, "args": args, "id": call_id, "type": "tool_call"}


def _request(tool_call: dict, state=None):
    """A ToolCallRequest stand-in. `state=None` is the shape every older test
    builds, which must keep today's behaviour."""
    return SimpleNamespace(tool_call=tool_call, state=state)


def _event(cutoff: int) -> dict:
    """deepagents' `SummarizationEvent`: the three keys it always writes."""
    return {
        "cutoff_index": cutoff,
        "summary_message": HumanMessage(
            content="summary", additional_kwargs={"lc_source": "summarization"}
        ),
        "file_path": None,
    }


def _refused(result) -> bool:
    return bool(getattr(result, "additional_kwargs", {}).get(REFUSAL_KEY))


# The conversation of the measured run, cut down to one file:
#   0 the task   1 the read   2 its answer   3 an ls   4 its answer   5 the re-read
READ_1 = _tool_call("c1", file_path="/pyproject.toml")
LS = _tool_call("c2", name="ls", path="/")
READ_2 = _tool_call("c3", file_path="/pyproject.toml")


def _messages() -> list:
    return [
        HumanMessage(content="review it", id="h0"),
        AIMessage(content="", tool_calls=[READ_1], id="a1"),
        ToolMessage(content=CONTENTS, tool_call_id="c1", id="t1"),
        AIMessage(content="", tool_calls=[LS], id="a2"),
        ToolMessage(content="['/pyproject.toml']", tool_call_id="c2", id="t2"),
        AIMessage(content="", tool_calls=[READ_2], id="a3"),
    ]


def _answer_first_read(guard, backend) -> None:
    messages = _messages()
    result = guard.wrap_tool_call(_request(READ_1, {"messages": messages[:2]}), backend)
    assert backend.calls == 1 and not _refused(result)


# --- the fix -----------------------------------------------------------------


def test_a_read_whose_answer_a_compaction_shed_runs_again():
    """The measured shape. The answer was at index 2, the compaction cut at
    index 3, so the model no longer has it and the read is not a repeat."""
    guard = RepeatGuardMiddleware()
    backend = _Backend()
    _answer_first_read(guard, backend)

    state = {"messages": _messages(), "_summarization_event": _event(3)}
    result = guard.wrap_tool_call(_request(READ_2, state), backend)

    assert backend.calls == 2, "the re-read must reach the backend"
    assert not _refused(result)
    assert result.content == CONTENTS


async def test_the_async_path_lets_a_shed_read_run_too():
    guard = RepeatGuardMiddleware()
    calls = []

    async def handler(request):
        calls.append(request.tool_call["id"])
        return ToolMessage(content=CONTENTS, tool_call_id=request.tool_call["id"])

    messages = _messages()
    await guard.awrap_tool_call(_request(READ_1, {"messages": messages[:2]}), handler)
    state = {"messages": messages, "_summarization_event": _event(3)}
    result = await guard.awrap_tool_call(_request(READ_2, state), handler)

    assert calls == ["c1", "c3"]
    assert not _refused(result)


def test_the_re_read_answer_is_what_counts_from_then_on():
    """Once the re-read has run, ITS answer is in the conversation, so the
    next identical read is a repeat again and is refused."""
    guard = RepeatGuardMiddleware()
    backend = _Backend()
    _answer_first_read(guard, backend)
    messages = _messages()
    guard.wrap_tool_call(
        _request(READ_2, {"messages": messages, "_summarization_event": _event(3)}), backend
    )

    read_3 = _tool_call("c4", file_path="/pyproject.toml")
    later = [
        *messages,
        ToolMessage(content=CONTENTS, tool_call_id="c3", id="t3"),
        AIMessage(content="", tool_calls=[read_3], id="a4"),
    ]
    result = guard.wrap_tool_call(
        _request(read_3, {"messages": later, "_summarization_event": _event(3)}), backend
    )

    assert backend.calls == 2, "the answer to c3 is still in the conversation"
    assert _refused(result)


def test_a_second_compaction_reads_the_newest_cutoff():
    """Chained summaries: deepagents keeps ONE event, the latest, with an
    absolute cutoff (`summarization.py:806-831`). The re-read's answer at
    index 6 survives a cut at 3 and is shed by a cut at 7."""
    guard = RepeatGuardMiddleware()
    backend = _Backend()
    _answer_first_read(guard, backend)
    messages = _messages()
    guard.wrap_tool_call(
        _request(READ_2, {"messages": messages, "_summarization_event": _event(3)}), backend
    )
    read_3 = _tool_call("c4", file_path="/pyproject.toml")
    later = [
        *messages,
        ToolMessage(content=CONTENTS, tool_call_id="c3", id="t3"),
        AIMessage(content="", tool_calls=[read_3], id="a4"),
    ]

    result = guard.wrap_tool_call(
        _request(read_3, {"messages": later, "_summarization_event": _event(7)}), backend
    )

    assert backend.calls == 3
    assert not _refused(result)


# --- what still refuses ------------------------------------------------------


def test_a_compaction_that_kept_the_answer_still_refuses():
    """Only the shed part is gone. A cut at 1 sheds the task message and
    keeps the answer at index 2, which the model can still read."""
    guard = RepeatGuardMiddleware()
    backend = _Backend()
    _answer_first_read(guard, backend)

    state = {"messages": _messages(), "_summarization_event": _event(1)}
    result = guard.wrap_tool_call(_request(READ_2, state), backend)

    assert backend.calls == 1
    assert _refused(result)


def test_with_no_compaction_the_read_is_still_refused():
    guard = RepeatGuardMiddleware()
    backend = _Backend()
    _answer_first_read(guard, backend)

    result = guard.wrap_tool_call(_request(READ_2, {"messages": _messages()}), backend)

    assert backend.calls == 1
    assert _refused(result)


def test_without_any_state_the_read_is_still_refused():
    """Every stand-in older than this item has no `state`: unknown is not
    shed, so the refusal fires exactly as before."""
    guard = RepeatGuardMiddleware()
    backend = _Backend()
    guard.wrap_tool_call(_request(READ_1), backend)

    result = guard.wrap_tool_call(_request(READ_2), backend)

    assert backend.calls == 1
    assert _refused(result)


def test_an_answer_still_in_flight_is_not_taken_for_shed():
    """Two identical reads in ONE batch: the first answer is not in state yet,
    because every call in a batch reads the state from before it ran. Not
    found is not shed, so the second is refused as it is today."""
    guard = RepeatGuardMiddleware()
    backend = _Backend()
    batch = [
        HumanMessage(content="review it", id="h0"),
        AIMessage(content="", tool_calls=[READ_1, READ_2], id="a1"),
    ]
    state = {"messages": batch, "_summarization_event": _event(1)}

    guard.wrap_tool_call(_request(READ_1, state), backend)
    result = guard.wrap_tool_call(_request(READ_2, state), backend)

    assert backend.calls == 1
    assert _refused(result)


def test_an_answer_with_no_call_id_is_never_taken_for_shed():
    """No id, nothing to find: the guard cannot tell, so it refuses as before."""
    guard = RepeatGuardMiddleware()
    backend = _Backend()
    anonymous = {"name": "read_file", "args": {"file_path": "/pyproject.toml"}}
    guard.wrap_tool_call(_request(anonymous, {"messages": []}), backend)

    state = {"messages": _messages(), "_summarization_event": _event(3)}
    result = guard.wrap_tool_call(_request(READ_2, state), backend)

    assert backend.calls == 1
    assert _refused(result)


def test_a_malformed_event_changes_nothing():
    """deepagents itself logs and ignores a malformed event
    (`summarization.py:786-791`). The guard must not raise inside a tool call
    over one either."""
    for event in ({}, {"cutoff_index": "3"}, {"cutoff_index": None}, "event", 3):
        guard = RepeatGuardMiddleware()
        backend = _Backend()
        _answer_first_read(guard, backend)
        state = {"messages": _messages(), "_summarization_event": event}

        result = guard.wrap_tool_call(_request(READ_2, state), backend)

        assert backend.calls == 1, event
        assert _refused(result), event


def test_the_read_threshold_counts_only_answers_still_in_view():
    """`max_identical_reads` is a real dial: with 2, two answers in view are
    needed before a refusal, and an answer a compaction shed is not one."""
    guard = RepeatGuardMiddleware(max_identical_reads=2)
    backend = _Backend()
    _answer_first_read(guard, backend)
    messages = _messages()
    guard.wrap_tool_call(_request(READ_2, {"messages": messages}), backend)
    assert backend.calls == 2, "the second answer is still under the dial"

    read_3 = _tool_call("c4", file_path="/pyproject.toml")
    later = [
        *messages,
        ToolMessage(content=CONTENTS, tool_call_id="c3", id="t3"),
        AIMessage(content="", tool_calls=[read_3], id="a4"),
    ]
    result = guard.wrap_tool_call(
        _request(read_3, {"messages": later, "_summarization_event": _event(3)}), backend
    )

    assert backend.calls == 3, "c1's answer was shed, so only one answer is in view"
    assert not _refused(result)


# --- the real graph ----------------------------------------------------------
#
# Everything above is a stand-in. These drive a compiled `create_deep_agent`
# graph with deepagents' own summarizer and a scripted model, offline, so the
# state the stand-ins assume is the state deepagents really builds. A trigger
# far below the system prompt makes every model call compact, keeping the last
# two messages: the read at index 1 and its answer at 2 are shed by the third
# call's cut at 3, which is the measured shape.


class _Scripted(BaseChatModel):
    """Answers with the next scripted message, then repeats the last one.
    `bind_tools` returns self: the calls it emits are fixed."""

    replies: list
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        reply = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=reply)])


def _read(call_id: str) -> dict:
    return _tool_call(call_id, file_path="/pyproject.toml")


def _turns() -> list:
    """The reviewer's measured order: read, look around, re-read, re-send."""
    return [
        AIMessage(content="", tool_calls=[_read("c1")]),
        AIMessage(content="", tool_calls=[_tool_call("c2", name="ls", path="/")]),
        AIMessage(content="", tool_calls=[_read("c3")]),
        AIMessage(content="", tool_calls=[_read("c4")]),
        AIMessage(content="Looks good."),
    ]


def _graph(tmp_path, *, guard=None):
    from deepagents import create_deep_agent
    from deepagents.backends.filesystem import FilesystemBackend
    from deepagents.middleware.summarization import SummarizationMiddleware

    (tmp_path / "pyproject.toml").write_text(
        "".join(f'key_{i} = "{"v" * 50}"\n' for i in range(90)), encoding="utf-8"
    )
    backend = FilesystemBackend(root_dir=str(tmp_path), virtual_mode=True)
    summarizer = SummarizationMiddleware(
        _Scripted(replies=[AIMessage(content="SUMMARY")]),
        backend=backend,
        trigger=("tokens", 1000),
        keep=("messages", 2),
    )
    guard = guard or RepeatGuardMiddleware(project_path=tmp_path)
    return create_deep_agent(
        model=_Scripted(replies=_turns()),
        tools=[],
        backend=backend,
        # Passed by name, so it replaces the auto-added summarizer, the seam
        # `middleware/summary_cap.py` uses.
        middleware=[guard, summarizer],
    )


def _answers(messages: list) -> dict[str, ToolMessage]:
    return {m.tool_call_id: m for m in messages if isinstance(m, ToolMessage)}


async def test_on_the_real_graph_a_shed_read_runs_and_a_visible_one_is_refused(tmp_path):
    agent = _graph(tmp_path)

    final = await agent.ainvoke({"messages": [{"role": "user", "content": "review it"}]})

    answers = _answers(final["messages"])
    assert not _refused(answers["c1"])
    # c1's answer sat at index 2 and the third call cut at 3: the model had
    # lost it, so c3 is read for real.
    assert not _refused(answers["c3"]), answers["c3"].content
    assert 'key_0 = "' in str(answers["c3"].content)
    # c3's answer survives the fourth call's cut at 5, so c4 IS a repeat.
    assert _refused(answers["c4"]), answers["c4"].content


async def test_the_values_stream_carries_the_cutoff_the_runner_reads(tmp_path):
    """`subagents/runner.py` reads the event off the values chunks
    `run_with_approvals` yields, with `stream_mode="values"` and
    `subgraphs=True` (`permissions/approval.py:329`). The key is private
    state (`PrivateStateAttr`), so it is worth pinning that it streams."""
    from rudra.middleware.repeat_guard import compaction_cutoff

    agent = _graph(tmp_path)
    cutoffs = []
    async for namespace, values in agent.astream(
        {"messages": [{"role": "user", "content": "review it"}]},
        stream_mode="values",
        subgraphs=True,
    ):
        cutoffs.append(compaction_cutoff(values))

    assert 3 in cutoffs, cutoffs
    assert cutoffs == sorted(cutoffs), "the cutoff only moves forward"


async def test_run_subagent_does_not_halt_a_re_read_after_a_compaction(monkeypatch, tmp_path):
    """Both guards together, on the reviewer: c1 is shed, c3 runs, c4 is a
    real repeat and is refused. Before OPEN-229, c1, c3 and c4 were three
    counts of one read and `MAX_REPEATED_CALLS` halted the invocation."""
    from rudra.subagents import runner
    from tests.test_subagents_runner import make_context

    agent = _graph(tmp_path)
    monkeypatch.setattr(runner, "build_agent", lambda spec, context, task="", **kw: agent)

    result = await runner.run_subagent("reviewer", "review it", context=make_context(tmp_path))

    assert result.halted_reason is None, result.halted_reason
    assert result.ok is True
    assert result.text == "Looks good."
