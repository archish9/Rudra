"""The middleware that feeds RunUsage.

Separate from usage.py because this imports langchain and that module must
stay importable by a test asserting it imports nothing from Rudra -- and
because the accumulator is worth testing without a middleware at all.

Why a middleware rather than the invocation funnel: `_stream_with_retry`
(permissions/approval.py:129) is the one place every model call passes
through, but it receives `agent, payload, config` and cannot tell whose
call it is. A middleware is constructed per agent, so it knows its role,
and it goes into the same two assembly sites the eviction budget uses.

This middleware observes and never rewrites. Accounting must not be the
thing that ends a run.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from langchain.agents.middleware.types import AgentMiddleware

from rudra.context.prompt_record import message_text, prompt_event

# The tool SummarizationToolMiddleware registers (C7.4). Counted here
# rather than inside that middleware because the tally is per role, and
# only this middleware knows the role.
COMPACTION_TOOL = "compact_conversation"

_LOG = logging.getLogger("rudra.context.usage")
"""Where one line per model call goes (OPEN-87).

Under the `rudra` tree, so `trace/debug.py` picks it up with no new
plumbing and it lands in `debug-<id>.jsonl` -- the file the troubleshooting
docs tell a user to attach to a bug report. It is NOT a TraceEvent: a
trace event describes something the model or Rudra *did*, and this is a
measurement of how long the doing took. `_JsonLines.format` promotes
`record.event` to the top level of the object, so this is a first-class
line in that file rather than a string somebody has to parse out of a
message.
"""

MODEL_CALL_KIND = "model_call"
"""The `kind` these lines carry, so a reader can filter them apart from
trace events with `grep '"kind": "model_call"'` and nothing cleverer.

Named rather than spelled inline because it is the string a maintainer
will be told to grep for, and a second spelling of it is a second answer
to "why is my filter empty".
"""


ERROR_CHARS = 500
"""How much of a provider's exception text is kept (OPEN-109).

Bounded because a provider's error can carry a whole response body, and
this file is uncapped by design -- retention bounds the directory, not the
line. 500 characters holds a status line, a message and a model name,
which is what a triage read needs.
"""


def cache_read_from(metadata: Any) -> int | None:
    """Prompt positions the server served from its prefix cache (OPEN-186).

    `langchain_openai` maps the OpenAI-standard
    `usage.prompt_tokens_details.cached_tokens` onto
    `usage_metadata.input_token_details.cache_read` on BOTH the streaming and
    non-streaming paths, so this is one dict read, not a parse. It lives here,
    once, because the summariser's own out-of-graph call needs the same read
    (loop/engine.py) and two copies of it are two chances to drift -- the
    reason `verify/stubs.py::is_build_output` has exactly one copy.

    `input_token_details` may be ABSENT or present-and-`None`, hence `or {}`
    rather than a bare default. A value that is not a plain `int` (a string, a
    float, a bool, an `object()`) reads as `None`: an absent count and a
    malformed one are both "the server did not say", and a diagnostic must
    never raise (CLAUDE.md §8a / Review Focus item 1).
    """
    try:
        details = (metadata or {}).get("input_token_details") or {}
        value = details.get("cache_read")
    except Exception:  # noqa: BLE001 - accounting must not end a run
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _detail(exc: BaseException | None) -> str:
    """What the provider actually said, redacted and bounded (OPEN-109).

    `repr` rather than `str`: several provider clients raise with an empty
    message and put everything in the constructor arguments, and an empty
    string is the failure this item was filed on.

    Redacted through the one function that owns the rule
    (`trace/redact.py`), imported here rather than at module scope because
    this module is on the import path of every agent build and that one
    imports nothing.
    """
    if exc is None:
        return ""
    try:
        from rudra.trace.redact import redact

        return redact(repr(exc))[:ERROR_CHARS]
    except Exception:  # noqa: BLE001 - accounting must not end a run
        return ""


def log_model_call(
    role: str,
    seconds: float,
    *,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cached_tokens: int | None = None,
    truncated: bool = False,
    summary: bool = False,
    ok: bool = True,
    error: str = "",
    exc: BaseException | None = None,
) -> None:
    """Write one model call's cost to the debug log. Never raises.

    OPEN-87: `RoleUsage.seconds` was the only place this number existed,
    it was a per-role total, and it reached disk once, at run end. So the
    question every slow-run report asks -- *which* calls were slow, and
    what was the agent doing when they were -- could only be answered by
    differencing `ts` across adjacent lines of the debug log and knowing
    which adjacencies were model calls. Run `fc543fb2b82f` was diagnosed
    exactly that way, with a throwaway parser; a user filing a bug will
    not write one.

    OPEN-109: `error` used to carry `type(exc).__name__` and nothing else,
    so a 400 *model not found*, a 401, a 429 and a read timeout all reached
    the file as the same five characters -- the one field a maintainer
    reads, discarded at the moment it was in hand (`CLAUDE.md` §8a failure
    shape 1). `exc` is the exception itself, and passing it does two
    things: its `repr` is kept in `error_detail`, and the record is logged
    with `exc_info` so `trace/debug.py::_JsonLines.format` attaches the
    traceback it already knows how to attach. Measured before the change:
    run `f845b496a2aa`'s complete record held 149 `model_call` lines and
    **zero** lines carrying a traceback.

    OPEN-201: `summary` marks the one model call the GRAPH does not make --
    the compaction summariser's, which `middleware/summary_cap.py` records
    through the summary model's own callbacks. It is tagged with the agent's
    own role (a coder compaction reads `role: coder`), so the flag is what
    tells a compaction apart from that coder's own turns. Present on every
    record, like `truncated` and `cached_tokens`, so a reader's grep for the
    compactions is never empty on a run that never compacted.

    The detail is REDACTED, for `trace/console_log.py`'s stated reason: a
    provider's own exception can carry a URL with credentials in it, and
    this file is what a user attaches to a public issue.

    Swallowing follows write_usage_log's rule (loop/engine.py): a run that
    did its work must not fail because its own bookkeeping could not be
    written.
    """
    try:
        _LOG.debug(
            "model call",
            exc_info=exc if exc is not None else None,
            extra={
                "event": {
                    "kind": MODEL_CALL_KIND,
                    "role": role,
                    # Milliseconds are noise at this scale and full floats
                    # make the file harder to read by eye, which is the
                    # whole point of the item.
                    "seconds": round(float(seconds), 2),
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    # Present on every record so a reader's grep is never
                    # empty on a role that reported no cache (OPEN-186).
                    "cached_tokens": cached_tokens,
                    # OPEN-190: present on every record (False on an ordinary
                    # stop) so a reader's grep for the truncated calls is never
                    # empty on a role that was never cut off.
                    "truncated": truncated,
                    # OPEN-201: present on every record (False on an ordinary
                    # in-graph call) so the compaction summaries can be summed
                    # apart from -- and within -- the role that paid for them.
                    "summary": summary,
                    "ok": ok,
                    "error": error,
                    "error_detail": _detail(exc),
                }
            },
        )
    except Exception:  # noqa: BLE001 - accounting must not end a run
        return


def log_prompt(
    role: str,
    system_text: str,
    messages: Any,
    *,
    previous_digest: str | None,
) -> str | None:
    """Write one outgoing-prompt record and return the new digest. Never raises.

    OPEN-187: the shared emitter, so the one UsageMiddleware does and the one
    the out-of-graph AGENTS.md summariser does are the SAME spelling -- the
    `is_build_output`/`cache_read_from` principle, one copy. It carries the
    system prompt's digest every call and the full text only when the digest
    moves (`prompt_event` decides). Through the same `_LOG` as `log_model_call`,
    so `trace/debug.py` promotes it to a first-class line with no new sink.

    Returns the digest so a per-instance (or per-call) caller can carry it to
    the next call; on any failure it returns `previous_digest` unchanged, so a
    broken record never flips a later call to `system_changed` by losing the
    thread. Swallows for `log_model_call`'s reason: a diagnostic must not end a
    run (CLAUDE.md §8a / Review Focus item 1).
    """
    try:
        event = prompt_event(role, system_text, messages, previous_digest=previous_digest)
        _LOG.debug("prompt", extra={"event": event})
        return event["system_digest"]
    except Exception:  # noqa: BLE001 - a diagnostic must not end a run
        return previous_digest


SLOW_CALL_SECONDS = 120.0
"""A model call at least this long is printed as it finishes (OPEN-113).

Run `8f160d92c6da` spent 4088 of its 4090 seconds inside eleven planner
calls, 184-734 s each, and the console said nothing about any of them: the
`model_call` record holds the number, and a user watching a quiet terminal
does not read the debug log. Two minutes because a call that long IS the
explanation for whatever the user is waiting on, while below it a line per
call would bury the trace -- OPEN-100 measured a whole run averaging 28.7 s
per planner call.
"""


def is_truncation(response_meta: Any) -> bool:
    """Whether an output cap cut this reply off (OPEN-190). Never raises.

    Accepts both spellings the wire uses: OpenAI-family servers report
    `finish_reason: "length"`, some others `"max_tokens"`. Module-level so the
    subagent runner asks the same question of the reply it returns (OPEN-227).
    """
    try:
        return (response_meta or {}).get("finish_reason") in ("length", "max_tokens")
    except Exception:  # noqa: BLE001 - a diagnostic must not end a run
        return False


class UsageMiddleware(AgentMiddleware):
    """Records one role's model calls into a shared RunUsage.

    `console` is only ever printed to, and only for a call over
    `SLOW_CALL_SECONDS` (OPEN-113). Optional for the reason `usage` is
    duck-typed: the tests that build this bare keep the silent behaviour.
    """

    def __init__(
        self,
        role: str,
        usage: Any,
        console: Any = None,
        prompt_log: bool = True,
        trace: Any = None,
    ) -> None:
        super().__init__()
        self.role = role
        self.usage = usage
        self.console = console
        # OPEN-190: the sink a truncation NOTICE goes to. Optional and
        # defaulting to None, like `console`: a UsageMiddleware built bare in a
        # test, or outside a full run, simply does not announce -- it still
        # counts the truncation and writes the model_call record.
        self.trace = trace
        # OPEN-187: record the outgoing prompt. On by default so the many
        # tests (and callers outside a full run) that build this bare keep
        # recording; the two real construction sites thread cfg.agent.prompt_log.
        self.prompt_log = prompt_log
        # The last system-prompt digest THIS instance saw. One UsageMiddleware
        # is built per role per agent build, so the instance IS the scope --
        # no key needed. `system_changed` is true until this is first set.
        self._last_prompt_digest: str | None = None

    def _emit_prompt(self, request: Any) -> None:
        """Record the outgoing prompt, before the call is made. Never raises.

        Emitted BEFORE delegating to the handler (OPEN-187): a call that raises
        still had a prompt, and a run that dies mid-call is exactly when this
        record is worth most. The system prompt's full text rides only the call
        where its digest changed -- `prompt_event` decides, this method only
        carries the per-instance digest across calls.

        Wrapped whole in try/except (Review Focus item 1, `00-master.md`): a
        diagnostic that raised and ended a run is the failure this programme is
        most on guard against. `request` is a `ModelRequest`, whose
        `system_message` is a `SystemMessage | None` and whose `messages` is the
        turn history excluding it.
        """
        if not self.prompt_log:
            return
        try:
            system = getattr(request, "system_message", None)
            content = getattr(system, "content", "") if system is not None else ""
            # The common case is a plain string; a content-block list falls
            # back to the message reader, which handles doubles and bare objects.
            system_text = content if isinstance(content, str) else message_text(system)
            messages = getattr(request, "messages", None) or []
        except Exception:  # noqa: BLE001 - a diagnostic must not end a run
            return
        self._last_prompt_digest = log_prompt(
            self.role, system_text, messages, previous_digest=self._last_prompt_digest
        )

    def _record(self, response: Any, seconds: float) -> None:
        messages = getattr(response, "result", None) or []
        if not messages:
            # No message means no token counts, but the call still took
            # time -- and a provider that returns nothing slowly is
            # exactly what somebody would be trying to diagnose.
            self.usage.record(self.role, input_tokens=None, output_tokens=None, seconds=seconds)
            log_model_call(self.role, seconds)
            self._say_if_slow(seconds)
            return
        metadata = getattr(messages[0], "usage_metadata", None) or {}
        response_meta = getattr(messages[0], "response_metadata", None) or {}
        cached_tokens = cache_read_from(metadata)
        # OPEN-190: finish_reason length/max_tokens means an output cap cut the
        # reply off. Counted and announced here, where the cap otherwise leaves
        # no mark -- a truncated completion is byte-for-byte a model that just
        # stopped, and a coder write cut at its cap becomes a broken file the
        # gate then blames on the model.
        truncated = is_truncation(response_meta)
        self.usage.record(
            self.role,
            input_tokens=metadata.get("input_tokens"),
            output_tokens=metadata.get("output_tokens"),
            cached_tokens=cached_tokens,
            seconds=seconds,
        )
        if truncated:
            self.usage.record_truncation(self.role)
            self._announce_truncation(output_tokens=metadata.get("output_tokens"))
        # Beside the tally, never instead of it. usage.json answers "what
        # did this role cost in total"; this answers "which call, and when"
        # (OPEN-87). A per-role total cannot show that one invocation spent
        # 2,704 s on 55 calls while its five siblings spent 255 s on five.
        log_model_call(
            self.role,
            seconds,
            input_tokens=metadata.get("input_tokens"),
            output_tokens=metadata.get("output_tokens"),
            cached_tokens=cached_tokens,
            truncated=truncated,
        )
        self._say_if_slow(
            seconds,
            input_tokens=metadata.get("input_tokens"),
            output_tokens=metadata.get("output_tokens"),
            model=response_meta.get("model_name") or "",
        )

    def _announce_truncation(self, *, output_tokens: int | None) -> None:
        """Emit one NOTICE that an output cap cut this role's reply off.

        Never raises (CLAUDE.md §8a): a diagnostic must not end a run. Routed
        through TraceSink.notice -- the one path that redacts -- and names the
        role and where it was cut, because "it was truncated" is a symptom and
        "the coder hit its cap after 2,000 tokens" is the diagnosis a reader
        can act on (raise the cap, do not blame the model).
        """
        if self.trace is None:
            return
        try:
            where = (
                f" after {output_tokens:,} output tokens" if isinstance(output_tokens, int) else ""
            )
            payload = (
                f"the {self.role} model's output was truncated — it hit its output cap"
                f"{where}. If real work was cut, raise [model.{self.role}] max_output_tokens; "
                "this is a cap Rudra set, not a failing model."
            )
            self.trace.notice(payload, role=self.role, name="truncated")
        except Exception:  # noqa: BLE001 - a diagnostic must not end a run
            return

    def _say_if_slow(
        self,
        seconds: float,
        *,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        model: str = "",
        exc: BaseException | None = None,
    ) -> None:
        """Print one line for a slow call, or nothing. Never raises (OPEN-113).

        Printed rather than emitted as a NOTICE, which renders at VERBOSE
        only (`trace/render.py::_MIN_LEVEL`): the person this is for is the one
        waiting at a default console. It still reaches `debug-<id>.jsonl`,
        through the console recorder (OPEN-76), beside the `model_call` line
        carrying the same number.

        The token counts are in the sentence because they separate the two
        causes without a claim from Rudra: 5,540 output tokens in 152 s is a
        model writing a document, and 73 in 444 s is a request waiting its
        turn at the provider.

        A cancellation is not reported: Ctrl-C is the user's act, and "the
        model failed after 136s with CancelledError" would blame the provider
        for it.
        """
        if self.console is None or seconds < SLOW_CALL_SECONDS:
            return
        if exc is not None and not isinstance(exc, Exception):
            return
        try:
            from rich.markup import escape

            if exc is not None:
                from rudra.llm.retry import status_of

                status = status_of(exc)
                failure = type(exc).__name__ + (f" ({status})" if status is not None else "")
                line = (
                    f"slow model call: the {self.role} model failed after "
                    f"{seconds:.0f}s with {failure}"
                )
            else:
                if input_tokens is None or output_tokens is None:
                    tokens = "a token count the provider did not report"
                else:
                    tokens = f"{input_tokens:,} input / {output_tokens:,} output tokens"
                line = f"slow model call: the {self.role} model took {seconds:.0f}s for {tokens}"
            if model:
                line = f"{line} ({model})"
            self.console.print(f"[yellow]{escape(line)}[/yellow]")
        except Exception:  # noqa: BLE001 - a print must not end a run
            return

    def _record_tool(self, request: Any) -> None:
        name = (getattr(request, "tool_call", None) or {}).get("name")
        if name == COMPACTION_TOOL:
            self.usage.record_compaction(self.role)

    def wrap_model_call(self, request, handler):
        self._emit_prompt(request)
        started = time.perf_counter()
        try:
            response = handler(request)
        except BaseException as exc:
            # A call that raised still cost the user the wait. Recorded
            # before re-raising, because a run that dies slowly is when
            # "where did the time go" is hardest to answer afterwards.
            self._record_failure(time.perf_counter() - started, type(exc).__name__, exc)
            raise
        self._record(response, time.perf_counter() - started)
        return response

    async def awrap_model_call(self, request, handler):
        self._emit_prompt(request)
        started = time.perf_counter()
        try:
            response = await handler(request)
        except BaseException as exc:
            self._record_failure(time.perf_counter() - started, type(exc).__name__, exc)
            raise
        self._record(response, time.perf_counter() - started)
        return response

    def _record_failure(
        self, seconds: float, error: str = "", exc: BaseException | None = None
    ) -> None:
        self.usage.record(self.role, input_tokens=None, output_tokens=None, seconds=seconds)
        # A failed call is the one most worth naming: it cost the wait AND
        # bought nothing, and `RoleUsage` cannot tell it apart from a
        # successful one that reported no tokens. Run `fc543fb2b82f` took
        # four provider 500s and the debug log recorded the retry notices
        # with no cost attached to either the failure or the re-issue.
        log_model_call(self.role, seconds, ok=False, error=error, exc=exc)
        self._say_if_slow(seconds, exc=exc)

    def wrap_tool_call(self, request, handler):
        self._record_tool(request)
        return handler(request)

    async def awrap_tool_call(self, request, handler):
        self._record_tool(request)
        return await handler(request)


__all__ = [
    "COMPACTION_TOOL",
    "ERROR_CHARS",
    "MODEL_CALL_KIND",
    "SLOW_CALL_SECONDS",
    "UsageMiddleware",
    "log_model_call",
    "log_prompt",
]
