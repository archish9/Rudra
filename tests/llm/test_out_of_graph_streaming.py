"""The out-of-graph model calls stream explicitly (OPEN-192).

Two calls in Rudra are made outside every agent graph and therefore inherit
no streaming callback handler: the AGENTS.md architecture summariser
(`loop/engine.py`, end of every run) and the role probes (`llm/probe.py`,
operator commands). `langchain_core`'s `_should_stream` streams an `.invoke`
only when a streaming callback handler is attached to the ambient run
manager, which these calls have none of -- so a long generation is wire-silent
for its whole duration and looks exactly like a hang.

The fix is a shared helper that consumes the model's own stream and folds the
chunks back into one message with its `usage_metadata`, `response_metadata`
and `tool_calls` intact -- the `.invoke` substitute both sites route through.
"""

from __future__ import annotations

from typing import Any

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk

from rudra.llm.stream import astream_to_message, stream_to_message


class _FakeModel:
    """A model double that yields pre-built chunks from its stream methods.

    Records the config it was handed so a test can assert the passthrough,
    and can raise part-way through to exercise mid-stream failure.
    """

    _UNSET = object()

    def __init__(
        self, chunks: list[AIMessageChunk], *, raise_at: tuple[int, Exception] | None = None
    ):
        self._chunks = chunks
        self._raise_at = raise_at
        self.seen_config: Any = self._UNSET

    async def astream(self, prompt: Any, config: Any = None) -> Any:
        self.seen_config = config
        for i, chunk in enumerate(self._chunks):
            if self._raise_at is not None and i == self._raise_at[0]:
                raise self._raise_at[1]
            yield chunk

    def stream(self, prompt: Any, config: Any = None) -> Any:
        self.seen_config = config
        for i, chunk in enumerate(self._chunks):
            if self._raise_at is not None and i == self._raise_at[0]:
                raise self._raise_at[1]
            yield chunk


def _model(contents: list[str], **kw: Any) -> _FakeModel:
    return _FakeModel([AIMessageChunk(content=c) for c in contents], **kw)


def _model_with_usage() -> _FakeModel:
    # stream_usage=True puts usage on the final chunk only, so fold must carry it.
    return _FakeModel(
        [
            AIMessageChunk(content="he"),
            AIMessageChunk(
                content="llo",
                usage_metadata={"input_tokens": 352, "output_tokens": 140, "total_tokens": 492},
            ),
        ]
    )


def _model_with_cache_read(n: int) -> _FakeModel:
    return _FakeModel(
        [
            AIMessageChunk(
                content="x",
                usage_metadata={
                    "input_tokens": 352,
                    "output_tokens": 10,
                    "total_tokens": 362,
                    "input_token_details": {"cache_read": n},
                },
            ),
        ]
    )


def _model_truncated() -> _FakeModel:
    return _FakeModel([AIMessageChunk(content="x", response_metadata={"finish_reason": "length"})])


def _model_raising(exc: Exception) -> _FakeModel:
    # Yield one chunk, then raise before the second: a genuine mid-stream fault.
    return _FakeModel(
        [AIMessageChunk(content="he"), AIMessageChunk(content="llo")], raise_at=(1, exc)
    )


# --- Task 1: the streaming helper ---


async def test_the_folded_message_has_the_same_content_as_invoke() -> None:
    assert (await astream_to_message(_model(["he", "llo"]), "p")).content == "hello"


async def test_usage_metadata_survives_the_fold() -> None:
    msg = await astream_to_message(_model_with_usage(), "p")
    assert msg.usage_metadata["input_tokens"] == 352
    assert msg.usage_metadata["output_tokens"] == 140


async def test_cache_read_survives_the_fold() -> None:
    # OPEN-186 reads this off the summariser's reply
    msg = await astream_to_message(_model_with_cache_read(300), "p")
    assert msg.usage_metadata["input_token_details"]["cache_read"] == 300


async def test_the_finish_reason_survives_the_fold() -> None:
    # OPEN-190's truncation counter reads this
    msg = await astream_to_message(_model_truncated(), "p")
    assert msg.response_metadata["finish_reason"] == "length"


async def test_an_empty_stream_yields_an_empty_message_not_none() -> None:
    assert (await astream_to_message(_model([]), "p")).content == ""


async def test_the_config_is_passed_through_untouched() -> None:
    sentinel = object()
    model = _model(["ok"])
    await astream_to_message(model, "p", config={"callbacks": [sentinel]})
    assert model.seen_config == {"callbacks": [sentinel]}


async def test_the_config_is_not_passed_when_none() -> None:
    # The models here are sometimes doubles; an always-passed config is an
    # argument every caller's model must accept. None means "do not pass".
    model = _model(["ok"])
    await astream_to_message(model, "p")
    assert model.seen_config is None


async def test_an_exception_mid_stream_propagates_unchanged() -> None:
    with pytest.raises(RuntimeError):
        await astream_to_message(_model_raising(RuntimeError("boom")), "p")


def test_the_sync_spelling_agrees_with_the_async_one() -> None:
    assert stream_to_message(_model(["he", "llo"]), "p").content == "hello"


def test_the_sync_spelling_returns_an_empty_message_not_none_on_empty_stream() -> None:
    result = stream_to_message(_model([]), "p")
    assert isinstance(result, AIMessage)
    assert result.content == ""


# --- Task 2: the switch ---


def test_stream_out_of_graph_defaults_to_true(tmp_path: Any) -> None:
    from rudra.config import get_config

    assert get_config(tmp_path).agent.stream_out_of_graph is True


# --- Task 3: the summariser streams ---

_STARTER = """# Project Memory

## Project Facts
language = Python

## Project Structure
(not yet built)

## Architecture Notes
(none yet)

## Session Log
(no sessions yet)
"""


class _Status(Exception):
    """A provider-style error carrying an HTTP status, as the retry reads it."""

    def __init__(self, code: int) -> None:
        super().__init__(f"Error code: {code}")
        self.status_code = code


class _Sink:
    def __init__(self) -> None:
        self.notices: list[dict] = []

    def notice(self, payload, *, role, name="", namespace=(), index=0, at=0.0):  # noqa: ANN001
        self.notices.append({"payload": payload, "role": role, "name": name})


def _reply_chunks(output_tokens: int = 140):
    return [
        AIMessageChunk(content="The parser is "),
        AIMessageChunk(
            content="recursive-descent.",
            usage_metadata={
                "input_tokens": 352,
                "output_tokens": output_tokens,
                "total_tokens": 492,
            },
        ),
    ]


class _MethodRecordingModel:
    """Records which method the summariser reached, and answers via both."""

    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    async def ainvoke(self, request: Any, config: Any = None) -> Any:
        self.calls.append("ainvoke")
        return AIMessage(
            content="The parser is recursive-descent.",
            usage_metadata={"input_tokens": 352, "output_tokens": 140, "total_tokens": 492},
        )

    async def astream(self, request: Any, config: Any = None) -> Any:
        self.calls.append("astream")
        for chunk in _reply_chunks():
            yield chunk


class _FlakyStreamingModel:
    """Streams, but raises a transient status on its first N attempts."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.attempts = 0

    async def astream(self, request: Any, config: Any = None) -> Any:
        self.attempts += 1
        if self.attempts <= self.failures:
            raise _Status(503)
        for chunk in _reply_chunks():
            yield chunk


def _summariser_ctx(tmp_path: Any, model: Any, *, stream: bool, subagents: Any = None):
    from dataclasses import dataclass as _dc

    from rich.console import Console

    (tmp_path / "AGENTS.md").write_text(_STARTER, encoding="utf-8")

    @_dc
    class _Agent:
        stream_out_of_graph: bool

    @_dc
    class _Cfg:
        agent: Any

    @_dc
    class _Paths:
        root: Any

        @property
        def agents_md(self):
            return self.root / "AGENTS.md"

    @_dc
    class _Ctx:
        project_path: Any
        console: Any
        cfg: Any
        paths: Any
        subagents: Any = None
        usage: Any = None
        _model: Any = None

    return _Ctx(
        project_path=tmp_path,
        console=Console(quiet=True),
        cfg=_Cfg(agent=_Agent(stream_out_of_graph=stream)),
        paths=_Paths(root=tmp_path),
        subagents=subagents,
        _model=model,
    )


def _ledger_with_one_done():
    from rudra.loop.ledger import Ledger, TaskStatus

    ledger = Ledger()
    ledger.add("write the parser").status = TaskStatus.DONE
    return ledger


def _run(coro) -> None:
    import asyncio

    asyncio.run(coro)


def _no_sleep(monkeypatch: Any) -> None:
    import asyncio

    async def _instant(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _instant)


def _agents_notes(tmp_path: Any) -> str:
    from rudra.context.agents_md import section_body

    text = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    return section_body(text, "Architecture Notes")


async def test_the_summariser_streams_when_enabled(tmp_path: Any) -> None:
    from rudra.loop.engine import summarise_architecture

    calls: list[str] = []
    ctx = _summariser_ctx(tmp_path, _MethodRecordingModel(calls), stream=True)
    await summarise_architecture(ctx, _ledger_with_one_done())
    assert calls == ["astream"]


async def test_the_summariser_invokes_when_the_switch_is_off(tmp_path: Any) -> None:
    from rudra.loop.engine import summarise_architecture

    calls: list[str] = []
    ctx = _summariser_ctx(tmp_path, _MethodRecordingModel(calls), stream=False)
    await summarise_architecture(ctx, _ledger_with_one_done())
    assert calls == ["ainvoke"]


async def test_the_summariser_streams_but_still_writes_coherent_notes(tmp_path: Any) -> None:
    from rudra.loop.engine import summarise_architecture

    ctx = _summariser_ctx(tmp_path, _MethodRecordingModel([]), stream=True)
    await summarise_architecture(ctx, _ledger_with_one_done())
    assert "recursive-descent" in _agents_notes(tmp_path)


async def test_the_summariser_still_logs_its_model_call_with_tokens(tmp_path: Any) -> None:
    # The fold must not cost the record -- this call is already the one that
    # goes missing when a change lands in one place only (OPEN-127).
    import io
    import json
    import logging

    from rudra.context.middleware import MODEL_CALL_KIND
    from rudra.loop.engine import summarise_architecture
    from rudra.trace.debug import _JsonLines

    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    handler.setFormatter(_JsonLines())
    logger = logging.getLogger("rudra")
    prev_handlers, prev_level, prev_propagate = logger.handlers[:], logger.level, logger.propagate
    logger.handlers = [handler]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    try:
        ctx = _summariser_ctx(tmp_path, _MethodRecordingModel([]), stream=True)
        await summarise_architecture(ctx, _ledger_with_one_done())
        handler.flush()
        records = [json.loads(line) for line in buffer.getvalue().splitlines() if line.strip()]
    finally:
        logger.handlers = prev_handlers
        logger.setLevel(prev_level)
        logger.propagate = prev_propagate

    record = next(r for r in records if r.get("kind") == MODEL_CALL_KIND)
    assert record["role"] == "summariser"
    assert record["output_tokens"] == 140


async def test_a_stand_in_context_without_a_config_still_summarises(tmp_path: Any) -> None:
    # Several existing tests build a context whose cfg is a bare object() with
    # no .agent; the defensive read must not break it -- it falls back to the
    # blocking .invoke those doubles implement.
    from dataclasses import dataclass as _dc

    from rich.console import Console

    from rudra.context.agents_md import section_body
    from rudra.loop.engine import summarise_architecture

    (tmp_path / "AGENTS.md").write_text(_STARTER, encoding="utf-8")

    class _AinvokeOnly:
        async def ainvoke(self, messages: Any) -> Any:
            return AIMessage(content="recursive-descent, hand-rolled.")

    @_dc
    class _Paths:
        root: Any

        @property
        def agents_md(self):
            return self.root / "AGENTS.md"

    @_dc
    class _Ctx:
        project_path: Any
        console: Any
        cfg: Any
        paths: Any
        subagents: Any = None
        usage: Any = None
        _model: Any = None

    ctx = _Ctx(
        project_path=tmp_path,
        console=Console(quiet=True),
        cfg=object(),
        paths=_Paths(root=tmp_path),
        _model=_AinvokeOnly(),
    )
    await summarise_architecture(ctx, _ledger_with_one_done())
    text = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert "recursive-descent" in section_body(text, "Architecture Notes")


async def test_the_retry_still_wraps_the_streaming_summariser(
    tmp_path: Any, monkeypatch: Any
) -> None:
    from dataclasses import dataclass as _dc

    from rudra.loop.engine import summarise_architecture

    _no_sleep(monkeypatch)

    @_dc
    class _Subagents:
        trace: Any
        telemetry: Any = None
        session_id: Any = None

    sink = _Sink()
    model = _FlakyStreamingModel(failures=1)
    ctx = _summariser_ctx(tmp_path, model, stream=True, subagents=_Subagents(trace=sink))
    await summarise_architecture(ctx, _ledger_with_one_done())

    assert model.attempts == 2
    assert [(n["name"], n["role"]) for n in sink.notices] == [("retry", "summariser")]
    assert "recursive-descent" in _agents_notes(tmp_path)


# --- Task 4: the probes stream too ---


class _ProbeResp:
    def __init__(self, tool_calls: list[dict[str, Any]]) -> None:
        self.tool_calls = tool_calls
        self.content = "ok"


class _StreamProbeModel:
    """A probe model double that streams. Records its OWN stream calls (the
    reach call); the bound model from bind_tools streams the tool reply."""

    profile = {"max_input_tokens": 32768}

    def __init__(
        self,
        calls: list[str],
        *,
        reach_error: Exception | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
    ) -> None:
        self.calls = calls
        self._reach_error = reach_error
        self._tool_calls = (
            tool_calls if tool_calls is not None else [{"name": "echo", "args": {"text": "hello"}}]
        )

    def stream(self, _prompt: Any) -> Any:
        self.calls.append("stream")
        if self._reach_error is not None:
            raise self._reach_error
        yield _ProbeResp([])

    def bind_tools(self, _tools: Any) -> Any:
        tool_calls = self._tool_calls

        class _Bound:
            def stream(self, _prompt: Any) -> Any:
                yield _ProbeResp(tool_calls)

        return _Bound()


def _probe_config(tmp_path: Any) -> Any:
    from rudra.config import build_config

    rudra = tmp_path / ".rudra"
    rudra.mkdir(parents=True, exist_ok=True)
    (rudra / "config.toml").write_text(
        '[model.default]\nprovider = "ollama"\n'
        'base_url = "http://localhost:11434"\nmodel = "qwen3:32b"\n',
        encoding="utf-8",
    )
    return build_config(tmp_path)


def _run_probe(monkeypatch: Any, tmp_path: Any, model: Any) -> Any:
    from rudra.llm.probe import probe_role

    def build(_role: str, _config: Any = None, *, session_id: Any = None) -> Any:
        return model

    monkeypatch.setattr("rudra.llm.probe.build_model", build)
    return probe_role("planner", _probe_config(tmp_path))


def test_the_reach_probe_streams(monkeypatch: Any, tmp_path: Any) -> None:
    calls: list[str] = []
    _run_probe(monkeypatch, tmp_path, _StreamProbeModel(calls))
    assert calls == ["stream"]


def test_the_tool_probe_still_sees_tool_calls_after_folding(
    monkeypatch: Any, tmp_path: Any
) -> None:
    result = _run_probe(monkeypatch, tmp_path, _StreamProbeModel([]))
    assert result.tools == "ok"


def test_a_model_emitting_no_tool_calls_still_reports_the_right_message(
    monkeypatch: Any, tmp_path: Any
) -> None:
    result = _run_probe(monkeypatch, tmp_path, _StreamProbeModel([], tool_calls=[]))
    assert result.tools == "no tool_calls emitted"


def test_the_probe_still_reports_a_failure_as_a_short_string(
    monkeypatch: Any, tmp_path: Any
) -> None:
    result = _run_probe(
        monkeypatch, tmp_path, _StreamProbeModel([], reach_error=RuntimeError("Connection refused"))
    )
    assert result.ok is False
    assert "Connect" in result.reach
