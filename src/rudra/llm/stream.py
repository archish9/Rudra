"""Fold a model's own stream back into one message (OPEN-192).

The two model calls Rudra makes outside every agent graph -- the AGENTS.md
architecture summariser (`loop/engine.py`, run end) and the role probes
(`llm/probe.py`, operator commands) -- inherit no streaming callback handler,
so `langchain_core`'s `_should_stream`
(`language_models/chat_models.py:537-573`) takes none of its affirmative
branches and the `.invoke` goes out wire-silent: non-streaming for its whole
duration, indistinguishable from a hang to anything watching the socket. An
in-graph `.invoke` streams only because the graph's run manager carries a
streaming handler it inherits; these calls have no such manager.

These helpers are the `.invoke` substitute both sites route through. They
consume the model's own `.astream` / `.stream` and fold the chunks back into
one message, so a long generation is bounded by the inter-chunk timeout
(OPEN-183's `stream_chunk_timeout`) instead of one read window.

**The usage metadata must survive the fold.** OPEN-186's `cached_tokens`
recorder, OPEN-190's truncation counter and the summariser's own
`log_model_call` all read `usage_metadata` / `response_metadata` off the
returned message, and the summariser is already the one call that goes
missing when a change lands in one place only. `AIMessageChunk.__add__`
merges `usage_metadata`, `response_metadata` and `tool_calls` -- so fold with
`+` and return the accumulated chunk rather than rebuilding a message by
hand, which is also why the tool probe still sees `tool_calls` after folding.

Both spellings because the summariser is `async` (`await model.ainvoke`) and
the probe is sync (`model.invoke`).
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage, BaseMessageChunk


def _empty() -> AIMessage:
    """What an empty stream folds to: an empty message, never None.

    Callers read `.content` and `.usage_metadata` off the result; a None
    here would reproduce the summariser's historical "the one call that went
    missing" the moment a model returns nothing.
    """
    return AIMessage(content="")


async def astream_to_message(model: Any, prompt: Any, *, config: Any = None) -> Any:
    """Consume `model.astream(prompt)` and fold its chunks into one message.

    Equivalent to what `await model.ainvoke(prompt)` would have returned, but
    the request streams on the wire. `config` is passed through only when it
    is not None: the models here are sometimes doubles whose `astream` need
    not accept a config, and an argument that is always passed is one every
    caller's model must accept.
    """
    merged: BaseMessageChunk | None = None
    stream = model.astream(prompt, config=config) if config is not None else model.astream(prompt)
    async for chunk in stream:
        merged = chunk if merged is None else merged + chunk
    return merged if merged is not None else _empty()


def stream_to_message(model: Any, prompt: Any, *, config: Any = None) -> Any:
    """The sync spelling of `astream_to_message`, for the probes."""
    merged: BaseMessageChunk | None = None
    stream = model.stream(prompt, config=config) if config is not None else model.stream(prompt)
    for chunk in stream:
        merged = chunk if merged is None else merged + chunk
    return merged if merged is not None else _empty()
