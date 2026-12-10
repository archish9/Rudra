"""The outgoing-prompt record builder (OPEN-187).

Pure, and imports nothing from Rudra except `trace.redact`: digest the text,
redact it, truncate it, and decide whether it is new. The interesting part of
this item is here, where it can be tested without building an agent;
`middleware.py` only wires it to the one hook that already wraps every call.

**Why a digest on every call, text only on change.** A system prompt is
near-identical across the turns of one invocation and differs between
invocations. Dumping it in full on every call would multiply the log by
calls x prompt-size while answering nothing a digest does not. Recording it on
change answers both questions at once: *what was sent* (the design's Artefact B)
and *when did the cacheable head move* -- which is OPEN-194's entire premise,
turned from an argument into a count of distinct `system_digest` values.

**Hash BEFORE redaction, build the text AFTER.** Two prompts differing only in a
credential must still hash differently, or a leak that moved the cache head would
read as stable. But the text that enters the record is redacted, because this
file gets pasted into public GitHub issues (`00-master.md`, `trace/redact.py`).
"""

from __future__ import annotations

import hashlib
from typing import Any, Sequence

from rudra.trace.redact import redact

PROMPT_KIND = "prompt"
"""The `kind` these records carry, named as CLAUDE.md §8a requires -- a reader
is told to `grep '"kind": "prompt"'`, and a second spelling is a second answer
to "why is my filter empty"."""

SYSTEM_TEXT_LIMIT = 24_000
"""Characters of the system prompt kept when the text is emitted. Large enough
to hold a real head (facts + tree + recall + MCP catalog) whole, bounded so one
change cannot write an unbounded line."""

TAIL_TEXT_LIMIT = 4_000
"""Characters kept of the final message -- the one that actually differs call to
call. The head answers "what instruction", the tail answers "about what"."""

_TRUNCATION_MARK = " …[truncated]"
"""Appended when a cut happens, so the cut is VISIBLE in the file rather than
inferred from comparing a length against a limit."""

_DIGEST_CHARS = 12
"""Hex characters of the SHA-256 kept. Twelve because this is read by eye and
compared by eye; collision is not a threat model here."""


def digest(text: str) -> str:
    """First 12 hex chars of the SHA-256 of the UNREDACTED text.

    Unredacted so a credential change still moves the digest (see the module
    docstring). `text` is always a `str` here -- the middleware stringifies the
    system message before calling.
    """
    return hashlib.sha256((text or "").encode("utf-8", "replace")).hexdigest()[:_DIGEST_CHARS]


def _truncate(text: str, limit: int) -> str:
    """Keep `limit` characters, appending a visible mark when something was cut."""
    if len(text) <= limit:
        return text
    return text[:limit] + _TRUNCATION_MARK


def message_text(message: Any) -> str:
    """One message's text, defensively.

    `get_buffer_string` on a one-element list is the langchain-blessed reader;
    the list may hold doubles or bare objects, so `str(getattr(...))` is the
    fallback. Never raises -- an unreadable message must still leave a record
    (Review Focus item 1).
    """
    try:
        from langchain_core.messages.utils import get_buffer_string

        return get_buffer_string([message])
    except Exception:  # noqa: BLE001 - a diagnostic must not raise
        try:
            return str(getattr(message, "content", message))
        except Exception:  # noqa: BLE001
            return ""


def _tail_text(messages: Sequence[Any]) -> str:
    """The LAST message's text, bounded. Empty when there are no messages.

    The last, not the first: the final message is what differs between the
    calls of one invocation, and so the one worth keeping when the head did not
    move.
    """
    if not messages:
        return ""
    return _truncate(message_text(messages[-1]), TAIL_TEXT_LIMIT)


def prompt_event(
    role: str,
    system_text: str,
    messages: Sequence[Any],
    *,
    previous_digest: str | None,
) -> dict[str, Any]:
    """Build one `prompt` record. Pure; never raises on ordinary input.

    `system_changed` is True on the first call of a role (`previous_digest is
    None`) and whenever the digest differs from the last one. `system_text`
    (redacted, truncated) is present ONLY when `system_changed`, because that is
    the only call on which it is new.
    """
    system_text = system_text or ""
    system_digest = digest(system_text)
    changed = previous_digest is None or system_digest != previous_digest

    try:
        message_count = len(messages)
    except Exception:  # noqa: BLE001 - a diagnostic must not raise
        message_count = 0

    record: dict[str, Any] = {
        "kind": PROMPT_KIND,
        "role": role,
        "system_digest": system_digest,
        "system_chars": len(system_text),
        "system_changed": changed,
        "message_count": message_count,
    }

    tail = _tail_text(messages)
    record["tail_chars"] = len(message_text(messages[-1])) if messages else 0
    record["tail_text"] = redact(tail)

    if changed:
        # Redact AFTER the digest is taken, and after truncation so the kept
        # window is what reaches the file (a credential cannot be revived by a
        # cut that lands mid-token).
        record["system_text"] = redact(_truncate(system_text, SYSTEM_TEXT_LIMIT))

    return record


__all__ = [
    "PROMPT_KIND",
    "SYSTEM_TEXT_LIMIT",
    "TAIL_TEXT_LIMIT",
    "digest",
    "message_text",
    "prompt_event",
]
