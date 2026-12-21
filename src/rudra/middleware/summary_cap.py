"""Cap the compaction summary's output length (OPEN-191).

**This module is interim. OPEN-195 deletes it.** When the post-compaction
context is assembled from `facts.json` / `ledger.json` / `AGENTS.md` /
MemPalace instead of generated, there is no summary call left to cap. Keep
this one factory, one switch, no behaviour spread across files, so removal is
deleting this file and two one-line appends.

**What it caps and why.** deepagents hands each agent's role model to
`create_summarization_middleware` (`graph.py:673`/`:758`/`:843`), and that
middleware's `self.model.invoke(...)`
(`langchain/agents/middleware/summarization.py:816`, async `:842`) carries no
output bound -- the summary decodes to whatever length the model stops at. The
three measured summaries were 555 / 595 / 595 tokens; at 0.504 s/token that is
~885 s, 79 % of the whole compaction cost on Vaayu, where output length is the
most expensive thing. A 250-token cap makes it ~380 s. Nothing on the server
can touch output length; only Rudra can, by asking for fewer tokens.

**The seam, not a monkeypatch.** The returned middleware's `.name` is
`"SummarizationMiddleware"`, so passing it in `create_deep_agent(middleware=)`
makes `_apply_custom_middleware` (`graph.py:883`) REPLACE deepagents' own by
name rather than join it -- the same public seam `middleware/memory_prompt.py`
uses, pinned in `tests/test_deepagents_contract.py`. A join would summarise
twice.

**The cap reaches the WIRE correctly.** The override goes through
`ProviderEntry.bind_output_cap`, which places it on the same field the role
caps use -- `extra_body["max_tokens"]` on the self-hosted providers (OPEN-200:
a top-level `max_tokens` is serialised as `max_completion_tokens`, which Vaayu
ignores, so a cap set the ordinary way would be a no-op on the target engine).
This also wins over OPEN-190's role default already on the model (§11.5): an
explicit override beats the role/provider default, which is what
`bind_output_cap` overwriting the same key gives.

**And the call is MEASURED (OPEN-201).** The summary call is a real model call
-- it prefills the conversation being summarised and decodes the capped
summary -- and it reached no `model_call` record, because it is made by
`self.model.invoke(...)` inside the summarizer
(`langchain/agents/middleware/summarization.py:816`, async `:842`) rather than
by the graph, so it passes through no `UsageMiddleware`. An Arm-A run of the
OPEN-193-AB harness logged exactly 9 `model_call` records -- 3 coder, 3 tester,
1 planner, 1 reviewer and 1 OUT-OF-GRAPH AGENTS.md summariser -- and none of
them was the ~25k-context summary that
`.rudra/run/artifacts/conversation_history/<run>-t1-a1-1.md` proves ran. Its
~136 s therefore had to be INFERRED from the coder's inter-call gap: CLAUDE.md
§8a failure shape 1, the number computed and then dropped.

`SummaryCallRecorder` closes that, and does it on the model's own `callbacks`
field rather than by overriding the summarizer's private `_create_summary`:
`callbacks` is a declared `BaseLanguageModel` field
(`langchain_core/language_models/base.py:189`) handed to
`CallbackManager.configure` as LOCAL callbacks on every generate path
(`chat_models.py:747`/`:876`/`:1011`/`:1145`), so the handler fires for this
model's own runs and is not inherited by anything else, and the model stays the
same class -- `create_summarization_middleware` type-checks for a
`BaseChatModel` (`deepagents/middleware/summarization.py:1663`) and
`compute_summarization_defaults` reads its profile for the trigger/keep
thresholds, both of which a delegating proxy would put at risk.
"""

from __future__ import annotations

import time
from typing import Any

from langchain_core.callbacks.base import BaseCallbackHandler

from rudra.context.middleware import cache_read_from, log_model_call
from rudra.llm.providers import PROVIDERS
from rudra.middleware.summary_cutoff import build_summarizer

SUMMARY_MIDDLEWARE_NAME = "SummarizationMiddleware"
"""The name the replacement matches on. Verified: the deepagents wrapper
declares `serialized_name = "SummarizationMiddleware"` and its `.name` property
returns the same (`deepagents/middleware/summarization.py:491`), pinned in
`tests/test_deepagents_contract.py`."""

DEFAULT_SUMMARY_MAX_TOKENS = 250
"""§7/OPEN-190's table: the compaction summary's budget. Also the config
default (`[agent] summary_max_tokens`)."""


MAX_TRACKED_SUMMARY_CALLS = 16
"""How many in-flight summary calls one recorder remembers a start time for.

The summariser makes one call at a time per agent, so this is only a bound on
a leak: a start whose `on_llm_end`/`on_llm_error` never arrives would otherwise
keep one float forever. Clearing rather than evicting the oldest, because the
map is a timing aid and a cleared one costs at worst a `seconds: 0.0` on the
next record -- cheaper than a dict that grows for the life of a run.
"""


def _first_message(response: Any) -> Any:
    """The chat message inside an `LLMResult`, or None.

    `generations` is a list of lists (one row per prompt, one generation per
    row); the summariser sends exactly one prompt and reads one reply, so the
    first message that exists is the one. Defensive rather than indexed: a
    provider that returned an empty row must leave no record rather than raise
    one (CLAUDE.md §8a -- a diagnostic must not end a run).
    """
    for row in getattr(response, "generations", None) or []:
        for generation in row or []:
            message = getattr(generation, "message", None)
            if message is not None:
                return message
    return None


class SummaryCallRecorder(BaseCallbackHandler):
    """Writes one `model_call` record per compaction summary (OPEN-201).

    Tagged with the AGENT'S OWN role, not `"summariser"`: a coder compaction is
    part of what the coder cost, and `"summariser"` already means the
    out-of-graph AGENTS.md call (`loop/engine.py`), which is a different call
    with a different cause. The record carries `summary: true` so the two kinds
    of coder call can still be told apart with one grep.

    **Not a streaming handler, deliberately.** `_should_stream`
    (`langchain_core/language_models/chat_models.py:573`) turns a plain
    `.invoke` into a stream when any handler on the ambient run manager
    `isinstance`-matches the runtime-checkable `_StreamingCallbackHandler`
    Protocol (`tap_output_aiter` + `tap_output_iter`). A bare
    `BaseCallbackHandler` has neither, and is not a `_V2StreamingCallbackHandler`
    either, so attaching this changes how nothing reaches the wire -- pinned by
    `test_the_recorder_is_not_a_streaming_handler`.

    `run_inline = True` so the sync handler is awaited in the event loop rather
    than hopped into an executor on the async path
    (`callbacks/manager.py:404-422`): the work is a dict read and one log call,
    and inline keeps start and end in order.

    Nothing here raises. `log_model_call` already swallows, langchain catches a
    handler's exception and logs a warning (`raise_error` is False by default,
    `callbacks/manager.py:441-448`), and each method guards its own reads --
    three layers, because a diagnostic that ended a run would be worse than the
    gap it closes.
    """

    run_inline = True

    def __init__(self, role: str) -> None:
        super().__init__()
        self.role = role
        self._started: dict[Any, float] = {}

    def on_chat_model_start(self, serialized, messages, *, run_id=None, **kwargs) -> None:
        """Stamp the start. `serialized` and `messages` are positional by
        contract -- `*args` here raises `IndexError` in the manager's
        `on_llm_start` fallback (`callbacks/base.py:311-340`)."""
        try:
            if len(self._started) >= MAX_TRACKED_SUMMARY_CALLS:
                self._started.clear()
            self._started[run_id] = time.perf_counter()
        except Exception:  # noqa: BLE001 - a diagnostic must not end a run
            return

    def _elapsed(self, run_id: Any) -> float:
        """Seconds since this run's start, or 0.0 if the start went missing.

        0.0 rather than no record: the call happened and its token counts are
        still true, and §8a prefers a written number with one visibly wrong
        field to a dropped one.
        """
        try:
            started = self._started.pop(run_id, None)
        except Exception:  # noqa: BLE001 - a diagnostic must not end a run
            return 0.0
        if started is None:
            return 0.0
        return time.perf_counter() - started

    def on_llm_end(self, response, *, run_id=None, **kwargs) -> None:
        seconds = self._elapsed(run_id)
        try:
            message = _first_message(response)
            metadata = getattr(message, "usage_metadata", None) or {}
            response_meta = getattr(message, "response_metadata", None) or {}
            # A summary cut off at its cap is the EXPECTED shape here (the
            # measured summaries were 555-595 tokens against a 250 cap), and
            # whether the cap bites is the evidence OPEN-195 argues from.
            truncated = response_meta.get("finish_reason") in ("length", "max_tokens")
            log_model_call(
                self.role,
                seconds,
                input_tokens=metadata.get("input_tokens"),
                output_tokens=metadata.get("output_tokens"),
                cached_tokens=cache_read_from(metadata),
                truncated=bool(truncated),
                summary=True,
            )
        except Exception:  # noqa: BLE001 - a diagnostic must not end a run
            log_model_call(self.role, seconds, summary=True)

    def on_llm_error(self, error, *, run_id=None, **kwargs) -> None:
        """A failed summary cost the whole wait and bought nothing.

        Worth naming twice over here: the summarizer catches the exception and
        returns `"Error generating summary: ..."` as the summary text
        (`summarization.py:821`/`:847`), so without this record a provider 500
        during compaction leaves no mark anywhere at all.
        """
        seconds = self._elapsed(run_id)
        exc = error if isinstance(error, BaseException) else None
        log_model_call(
            self.role,
            seconds,
            ok=False,
            error=type(error).__name__,
            exc=exc,
            summary=True,
        )


def _recording(model: Any, role: str) -> Any:
    """A copy of `model` carrying a `SummaryCallRecorder` for `role`.

    A COPY, always -- including on the `max_tokens <= 0` branch, where
    `bind_output_cap` was skipped and `model` is still the very object
    `create_deep_agent` was handed. Attaching in place would log every one of
    the agent's own turns a second time and tag them all `summary: true`.

    A `callbacks` value that is a `BaseCallbackManager` rather than a list is
    left alone: appending to one would mutate an object somebody else owns, and
    Rudra sets none today (Langfuse rides the `RunnableConfig`, never the
    model), so this branch is a guard, not a path.
    """
    try:
        existing = getattr(model, "callbacks", None)
        if existing is None:
            handlers: list[Any] = []
        elif isinstance(existing, list):
            handlers = list(existing)
        else:
            return model
        handlers.append(SummaryCallRecorder(role))
        return model.model_copy(update={"callbacks": handlers})
    except Exception:  # noqa: BLE001 - a diagnostic must not end a run
        return model


def capped_summarization_middleware(
    model: Any,
    backend: Any,
    *,
    max_tokens: int,
    provider: str,
    role: str,
    usage: Any = None,
    trace: Any = None,
    max_seq_len: int | None = None,
    output_reserve: int | None = None,
) -> Any:
    """A `SummarizationMiddleware` whose summary model is capped at `max_tokens`
    and whose summary call is logged as a `model_call` record.

    Pass the result in `create_deep_agent(middleware=[...])`: it replaces
    deepagents' own summarizer by name.

    `max_tokens <= 0` means no override -- the model keeps whatever cap it
    already carried and the middleware behaves exactly as deepagents' own. That
    is the switch's "off" position (`[agent] summary_max_tokens = 0`), the
    pre-change behaviour the measured A/B needs. The OPEN-201 record is NOT
    part of that switch: an uncapped summary is the expensive one, so it is the
    one most worth measuring.

    `provider` is the role's provider name; it selects the wire field the cap
    rides (`ProviderEntry.bind_output_cap`). An unknown provider is left
    uncapped rather than raising -- bookkeeping, and a run, must not die on a
    name lookup.

    `role` is the agent whose context this summarizer compacts, and it is
    REQUIRED rather than defaulted for the reason `create_summarization_tool_
    middleware`'s model is (`subagents/build.py`): a default silently drops the
    record from any stack whose caller forgot, which is the §8a failure this
    item exists to close.

    `usage`/`trace` carry OPEN-203's refusal record. Optional, and read
    defensively by the middleware itself, because a context built outside a
    full run carries neither.
    """
    entry = PROVIDERS.get(provider)
    if max_tokens > 0 and entry is not None:
        model = entry.bind_output_cap(model, max_tokens)
    return build_summarizer(
        _recording(model, role),
        backend,
        role=role,
        usage=usage,
        trace=trace,
        max_seq_len=max_seq_len,
        output_reserve=output_reserve,
    )


__all__ = [
    "DEFAULT_SUMMARY_MAX_TOKENS",
    "MAX_TRACKED_SUMMARY_CALLS",
    "SUMMARY_MIDDLEWARE_NAME",
    "SummaryCallRecorder",
    "capped_summarization_middleware",
]
