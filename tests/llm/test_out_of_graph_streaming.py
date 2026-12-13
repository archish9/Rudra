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
