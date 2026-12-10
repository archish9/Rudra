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

import io
import json
import logging
from types import SimpleNamespace

from langchain.agents.middleware.types import ModelResponse
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from rudra.context.middleware import UsageMiddleware
from rudra.context.prompt_record import (
    PROMPT_KIND,
    SYSTEM_TEXT_LIMIT,
    TAIL_TEXT_LIMIT,
    digest,
    prompt_event,
)
from rudra.context.usage import RunUsage
from rudra.trace.debug import _JsonLines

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


# --- Task 3: UsageMiddleware emits one record per call ----------------------


def _request(system_text="SYS", messages=None):
    """A ModelRequest double: the two fields the middleware reads."""
    return SimpleNamespace(
        system_message=SystemMessage(content=system_text) if system_text is not None else None,
        messages=messages or [],
    )


def _response():
    return ModelResponse(result=[AIMessage(content="hi")])


def _capture_records():
    """The debug log's own formatter over an in-memory handler (mirrors
    tests/context/test_cached_tokens.py::_capture_records)."""
    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    handler.setFormatter(_JsonLines())
    logger = logging.getLogger("rudra")
    previous_handlers = logger.handlers[:]
    previous_level = logger.level
    previous_propagate = logger.propagate
    logger.handlers = [handler]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    def read():
        handler.flush()
        return [json.loads(line) for line in buffer.getvalue().splitlines() if line.strip()]

    def restore():
        logger.handlers = previous_handlers
        logger.setLevel(previous_level)
        logger.propagate = previous_propagate

    return read, restore


def _prompt_records(records):
    return [r for r in records if r.get("kind") == PROMPT_KIND]


def test_one_prompt_record_per_call():
    usage = RunUsage()
    read, restore = _capture_records()
    try:
        mw = UsageMiddleware("coder", usage)
        mw.wrap_model_call(_request("SYS"), lambda request: _response())
        mw.wrap_model_call(_request("SYS"), lambda request: _response())
        records = _prompt_records(read())
    finally:
        restore()
    # Two calls, same system prompt -> two records, second system_changed False.
    assert [r["system_changed"] for r in records] == [True, False]
    assert "system_text" in records[0]
    assert "system_text" not in records[1]


def test_the_system_text_carries_project_files_and_no_secret():
    usage = RunUsage()
    read, restore = _capture_records()
    try:
        head = "## PROJECT FILES\nsrc/app.py\nkey=sk-abcdefghijklmnopqrst\n"
        UsageMiddleware("coder", usage).wrap_model_call(
            _request(head, [HumanMessage(content="write it")]),
            lambda request: _response(),
        )
        records = _prompt_records(read())
    finally:
        restore()
    assert "## PROJECT FILES" in records[0]["system_text"]
    assert "sk-abcdefghijklmnopqrst" not in records[0]["system_text"]


def test_the_record_is_emitted_even_when_the_call_raises():
    usage = RunUsage()
    read, restore = _capture_records()

    def boom(request):
        raise RuntimeError("provider down")

    try:
        try:
            UsageMiddleware("coder", usage).wrap_model_call(_request("SYS"), boom)
        except RuntimeError:
            pass
        records = _prompt_records(read())
    finally:
        restore()
    assert any(r["kind"] == PROMPT_KIND for r in records)


def test_prompt_log_false_emits_nothing():
    usage = RunUsage()
    read, restore = _capture_records()
    try:
        UsageMiddleware("coder", usage, prompt_log=False).wrap_model_call(
            _request("SYS"), lambda request: _response()
        )
        records = _prompt_records(read())
    finally:
        restore()
    assert records == []


def test_a_middleware_built_without_prompt_log_still_records():
    # The duck-typed path: bare construction defaults prompt_log True, so the
    # many tests that build UsageMiddleware without it keep recording.
    usage = RunUsage()
    read, restore = _capture_records()
    try:
        UsageMiddleware("coder", usage).wrap_model_call(
            _request("SYS"), lambda request: _response()
        )
        records = _prompt_records(read())
    finally:
        restore()
    assert any(r["kind"] == PROMPT_KIND for r in records)


def test_a_raising_prompt_event_does_not_end_the_call(monkeypatch):
    usage = RunUsage()
    sentinel = _response()

    def explode(*args, **kwargs):
        raise ValueError("builder blew up")

    monkeypatch.setattr("rudra.context.middleware.prompt_event", explode)
    result = UsageMiddleware("coder", usage).wrap_model_call(
        _request("SYS"), lambda request: sentinel
    )
    assert result is sentinel


async def test_the_async_wrapper_records_too():
    usage = RunUsage()
    read, restore = _capture_records()

    async def handler(request):
        return _response()

    try:
        await UsageMiddleware("coder", usage).awrap_model_call(_request("SYS"), handler)
        records = _prompt_records(read())
    finally:
        restore()
    assert any(r["kind"] == PROMPT_KIND for r in records)
