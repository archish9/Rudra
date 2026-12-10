"""OPEN-187: record the outgoing prompt in the debug log.

A `prompt` record carries the system prompt's DIGEST on every model call and
its FULL TEXT only when that digest changes -- so what Rudra actually sent is
recoverable from a run's own logs, and head instability (OPEN-194's whole
premise) becomes a count of distinct `system_digest` values per role per run.

Three layers, three sections below:

* Task 1 -- the pure builder (`rudra.context.prompt_record`): digest, redact,
  truncate, decide-if-new. Builds no agent.
* Task 2 -- the config switch (`[agent] prompt_log`, default True) and the flag.
* Task 3 -- `UsageMiddleware` emits one record per call, before delegating, and
  a raising builder never ends the call (Review Focus item 1, `00-master.md`).
"""

from __future__ import annotations

from langchain_core.messages import HumanMessage

from rudra.context.prompt_record import (
    SYSTEM_TEXT_LIMIT,
    TAIL_TEXT_LIMIT,
    digest,
    prompt_event,
)

# --- Task 1: the pure recorder ----------------------------------------------


def _msg(text: str) -> HumanMessage:
    return HumanMessage(content=text)


def test_digest_is_stable_and_short():
    assert digest("abc") == digest("abc")
    assert len(digest("abc")) == 12


def test_identical_system_prompt_is_not_re_emitted():
    ev = prompt_event("coder", "SYS", [], previous_digest=digest("SYS"))
    assert ev["system_changed"] is False
    assert "system_text" not in ev


def test_a_changed_system_prompt_carries_its_text():
    ev = prompt_event("coder", "SYS v2", [], previous_digest=digest("SYS"))
    assert ev["system_changed"] is True
    assert ev["system_text"] == "SYS v2"


def test_the_first_call_of_a_role_counts_as_changed():
    ev = prompt_event("coder", "SYS", [], previous_digest=None)
    assert ev["system_changed"] is True


def test_system_chars_is_the_full_length_even_when_truncated():
    ev = prompt_event("coder", "x" * 30_000, [], previous_digest=None)
    assert ev["system_chars"] == 30_000
    assert len(ev["system_text"]) < 30_000
    assert ev["system_text"].endswith("[truncated]")


def test_a_credential_in_the_system_prompt_is_redacted_but_still_changes_the_digest():
    a = prompt_event("coder", "key=sk-aaaaaaaaaaaaaaaaaaaa", [], previous_digest=None)
    b = prompt_event("coder", "key=sk-bbbbbbbbbbbbbbbbbbbb", [], previous_digest=None)
    assert "sk-aaaa" not in a["system_text"]
    assert a["system_digest"] != b["system_digest"]


def test_the_tail_is_the_last_message_not_the_first():
    ev = prompt_event("coder", "SYS", [_msg("first"), _msg("last")], previous_digest=None)
    assert "last" in ev["tail_text"]
    assert "first" not in ev["tail_text"]
    assert ev["message_count"] == 2


def test_an_unreadable_message_list_yields_a_record_not_an_exception():
    ev = prompt_event("coder", "SYS", [object()], previous_digest=None)
    assert ev["message_count"] == 1


def test_the_kind_and_role_are_carried():
    ev = prompt_event("tester", "SYS", [], previous_digest=None)
    assert ev["kind"] == "prompt"
    assert ev["role"] == "tester"


def test_an_empty_message_list_tails_to_empty_not_an_error():
    ev = prompt_event("coder", "SYS", [], previous_digest=None)
    assert ev["message_count"] == 0
    assert ev["tail_text"] == ""


def test_the_tail_is_bounded():
    ev = prompt_event("coder", "SYS", [_msg("y" * 10_000)], previous_digest=None)
    # The full, untruncated length is recorded (the role prefix get_buffer_string
    # adds is part of what was sent), while the kept text is bounded.
    assert ev["tail_chars"] >= 10_000
    assert len(ev["tail_text"]) <= TAIL_TEXT_LIMIT + len(" …[truncated]")
    assert ev["tail_text"].endswith("[truncated]")


def test_the_limits_are_the_documented_sizes():
    assert SYSTEM_TEXT_LIMIT == 24_000
    assert TAIL_TEXT_LIMIT == 4_000
