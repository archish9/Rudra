"""OPEN-186: record `cached_tokens` per model call, per role.

`langchain_openai` maps the OpenAI-standard
`usage.prompt_tokens_details.cached_tokens` onto
`usage_metadata.input_token_details.cache_read` on both the streaming and
non-streaming paths. These tests pin that it reaches `usage.json`
(`cached_input_tokens` + `cache_reads`) and the `model_call` debug record
(`cached_tokens`) -- including the one model call made outside every agent
graph, the AGENTS.md summariser, which went missing the last time a field
was added in `UsageMiddleware` alone (OPEN-127).

A diagnostic recorder must never end a run (Review Focus item 1, `00-master.md`):
an absent key, a `None`, a present-but-`None` `input_token_details`, or a
non-integer `cache_read` must record nothing and raise nothing.
"""

from __future__ import annotations

import io
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from langchain.agents.middleware.types import ModelResponse
from langchain_core.messages import AIMessage
from rich.console import Console

from rudra.context.middleware import MODEL_CALL_KIND, UsageMiddleware, log_model_call
from rudra.context.usage import RunUsage
from rudra.loop.engine import summarise_architecture
from rudra.loop.ledger import Ledger, TaskStatus
from rudra.trace.debug import _JsonLines

# --- Task 1: the tally ------------------------------------------------------


def test_cached_tokens_sums_across_calls_and_counts_reports():
    usage = RunUsage()
    usage.record("coder", input_tokens=100, output_tokens=10, cached_tokens=80)
    usage.record("coder", input_tokens=200, output_tokens=20, cached_tokens=150)
    slot = usage.per_role["coder"]
    assert slot.cached_input_tokens == 230
    assert slot.cache_reads == 2


def test_absent_cached_tokens_leaves_none_not_zero():
    usage = RunUsage()
    usage.record("coder", input_tokens=100, output_tokens=10)
    slot = usage.per_role["coder"]
    assert slot.cached_input_tokens is None
    assert slot.cache_reads == 0


def test_a_reported_zero_is_not_the_same_as_silence():
    usage = RunUsage()
    usage.record("coder", input_tokens=100, output_tokens=10, cached_tokens=0)
    slot = usage.per_role["coder"]
    assert slot.cached_input_tokens == 0
    assert slot.cache_reads == 1


def test_as_dict_emits_both_fields_and_none_survives_as_none():
    usage = RunUsage()
    usage.record("planner", input_tokens=1, output_tokens=1)
    row = usage.as_dict()["planner"]
    assert row["cached_input_tokens"] is None
    assert row["cache_reads"] == 0


# --- Task 2: UsageMiddleware reads it, log_model_call writes it --------------


def _response(usage_metadata=None):
    return ModelResponse(result=[AIMessage(content="hi", usage_metadata=usage_metadata)])


def _raw_response(usage_metadata):
    """A response double whose `usage_metadata` is a plain dict (the pattern
    tests/test_streamed_token_usage.py uses). `UsageMiddleware._record`
    reads the field with `getattr`, not an `AIMessage`, so this exercises the
    exact read -- and it is the only way to feed a MALFORMED `cache_read`,
    which the real `AIMessage` pydantic model rejects before Rudra sees it.
    """
    msg = SimpleNamespace(usage_metadata=usage_metadata, response_metadata={})
    return SimpleNamespace(result=[msg])


def _capture_records():
    """The debug log's own formatter over an in-memory handler.

    Mirrors tests/test_context_usage_middleware.py::_capture_records: the
    thing under test is what reaches the FILE, where `cached_tokens` is one
    key of the promoted `model_call` object.
    """
    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    handler.setFormatter(_JsonLines())
    logger = logging.getLogger("rudra")
    # Save EVERY field we touch, not just handlers: leaving `propagate` False
    # or `level` at DEBUG on the shared `rudra` logger silences `caplog` for
    # later tests (the decide suite reads records off this tree), which is a
    # cross-test failure that only shows up under a full run.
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


def _model_call_record(records):
    return next(record for record in records if record.get("kind") == MODEL_CALL_KIND)


def test_middleware_threads_cache_read_into_tally_and_debug_record():
    usage = RunUsage()
    read, restore = _capture_records()
    try:
        meta = {
            "input_tokens": 5000,
            "output_tokens": 12,
            "total_tokens": 5012,
            "input_token_details": {"cache_read": 4096},
        }
        UsageMiddleware("coder", usage).wrap_model_call(object(), lambda request: _response(meta))
        records = read()
    finally:
        restore()

    assert usage.per_role["coder"].cached_input_tokens == 4096
    assert usage.per_role["coder"].cache_reads == 1
    assert _model_call_record(records)["cached_tokens"] == 4096


def test_input_token_details_present_but_none_records_nothing():
    usage = RunUsage()
    meta = {
        "input_tokens": 10,
        "output_tokens": 2,
        "total_tokens": 12,
        "input_token_details": None,
    }
    UsageMiddleware("coder", usage).wrap_model_call(object(), lambda request: _raw_response(meta))
    assert usage.per_role["coder"].cached_input_tokens is None
    assert usage.per_role["coder"].cache_reads == 0


def test_a_non_integer_cache_read_records_nothing_and_does_not_raise():
    usage = RunUsage()
    meta = {
        "input_tokens": 10,
        "output_tokens": 2,
        "total_tokens": 12,
        "input_token_details": {"cache_read": "lots"},
    }
    UsageMiddleware("coder", usage).wrap_model_call(object(), lambda request: _raw_response(meta))
    assert usage.per_role["coder"].cached_input_tokens is None
    assert usage.per_role["coder"].cache_reads == 0


def test_a_missing_usage_metadata_carries_the_cached_tokens_key_as_none():
    """Every model_call record carries the key, so a reader's filter is never
    empty on a role that reported no cache (Review Focus item 3)."""
    usage = RunUsage()
    read, restore = _capture_records()
    try:
        UsageMiddleware("coder", usage).wrap_model_call(
            object(),
            lambda request: _response({"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}),
        )
        records = read()
    finally:
        restore()
    assert _model_call_record(records)["cached_tokens"] is None


def test_log_model_call_never_raises_on_a_bad_cached_tokens():
    log_model_call("coder", 1.0, cached_tokens=object())  # must not raise


# --- Task 3: the out-of-graph summariser records it too ---------------------


STARTER = """# Project Memory

## Project Facts
language = Python

## Project Structure
(not yet built)

## Architecture Notes
(none yet)

## Session Log
(no sessions yet)
"""


@dataclass
class _FakePaths:
    root: Path

    @property
    def agents_md(self) -> Path:
        return self.root / "AGENTS.md"


def _context(tmp_path: Path, model: Any):
    @dataclass
    class Ctx:
        project_path: Path
        console: Console
        cfg: Any
        paths: Any
        subagents: Any = None
        usage: Any = None
        _model: Any = None

    (tmp_path / "AGENTS.md").write_text(STARTER, encoding="utf-8")
    ctx = Ctx(
        project_path=tmp_path,
        console=Console(quiet=True),
        cfg=object(),
        paths=_FakePaths(root=tmp_path),
    )
    ctx._model = model
    return ctx


async def test_the_summariser_records_cached_tokens_too(tmp_path):
    @dataclass
    class Reply:
        content: str
        usage_metadata: dict

    class Model:
        async def ainvoke(self, messages):
            return Reply(
                content="The parser is hand-rolled.",
                usage_metadata={
                    "input_tokens": 352,
                    "output_tokens": 140,
                    "input_token_details": {"cache_read": 300},
                },
            )

    ledger = Ledger()
    ledger.add("write the parser").status = TaskStatus.DONE

    read, restore = _capture_records()
    try:
        await summarise_architecture(_context(tmp_path, Model()), ledger)
        records = read()
    finally:
        restore()

    record = _model_call_record(records)
    assert record["role"] == "summariser"
    assert record["cached_tokens"] == 300


async def test_the_summariser_records_a_prompt_too(tmp_path):
    """OPEN-187: the out-of-graph summariser emits ONE prompt record per
    model_call record, like every in-graph call -- or the run's last model
    call reproduces OPEN-127's "everything except" gap, which is exactly what
    the live verification's count-match step is there to catch."""

    @dataclass
    class Reply:
        content: str
        usage_metadata: dict

    class Model:
        async def ainvoke(self, messages):
            return Reply(content="The parser is hand-rolled.", usage_metadata={})

    ledger = Ledger()
    ledger.add("write the parser").status = TaskStatus.DONE

    read, restore = _capture_records()
    try:
        await summarise_architecture(_context(tmp_path, Model()), ledger)
        records = read()
    finally:
        restore()

    prompts = [r for r in records if r.get("kind") == "prompt"]
    calls = [r for r in records if r.get("kind") == MODEL_CALL_KIND]
    assert len(prompts) == len(calls) == 1
    assert prompts[0]["role"] == "summariser"
    # The summariser sends no system message: the head is empty, the user
    # prompt is the tail.
    assert prompts[0]["system_changed"] is True
    assert "Session Log" in prompts[0]["tail_text"] or "Architecture" in prompts[0]["tail_text"]
