"""OPEN-235 repro: a compaction that cannot fit under the pre-send ceiling still
makes its summary call, then is refused anyway.

Run from the repo root (imports the OPEN-222 test helpers):

    PYTHONPATH="$PWD" PATH="$PWD/.venv/bin:$PATH" .venv/bin/python \
        scripts/evidence/open235-tail-guard-ignores-the-head-2026-12-27/probe.py

Only the summary MODEL call is stubbed (it counts calls); the trigger, the
cutoff, the tail guard and the ceiling all run for real. Setup is OPEN-222's:
reviewer, window and max_seq_len 16,384, reserve 4,000 -> ceiling 12,384,
0.85 trigger 13,926. Every request carries a 5,400-token system head (the
coder's measured head was 5,403, CLAUDE.md section 5a).
"""

import asyncio
import tempfile
from pathlib import Path

from langchain.agents.middleware.types import ModelRequest
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

from rudra.middleware.summary_cutoff import PromptTooLong
from tests.middleware.test_prompt_ceiling import (
    SMALL_CEILING,
    SMALL_TRIGGER,
    _reviewer,
    _task_prompt,
)

HEAD_CHARS = 21600  # ~5,400 tokens under count_tokens_approximately


def turn(tag: str, n: int, chars: int) -> list:
    """One AI turn fanning out `n` parallel reads, and their results."""
    calls = [
        {"name": "read_file", "args": {"file_path": f"/{tag}{i}.py"}, "id": f"{tag}c{i}", "type": "tool_call"}
        for i in range(n)
    ]
    return [
        AIMessage(content=f"reading {tag}", tool_calls=calls, id=f"{tag}a"),
        *[ToolMessage(content="x" * chars, tool_call_id=f"{tag}c{i}", id=f"{tag}t{i}") for i in range(n)],
    ]


async def probe(a_chars: int, b_chars: int, label: str) -> None:
    mw = _reviewer(Path(tempfile.mkdtemp()))
    system = SystemMessage(content="s" * HEAD_CHARS)
    # turn A is sheddable; turn B is two parallel reads the cutoff walks back to as one batch
    messages = [_task_prompt(), *turn("A", 1, a_chars), *turn("B", 2, b_chars)]
    size = mw._count_tokens(messages, system, [])
    head = mw._count_tokens([], system, [])
    cutoff = mw._determine_cutoff_index(messages)
    tail = mw._tail_tokens(messages[cutoff:]) if cutoff > 0 else None
    calls = {"summary": 0}

    async def summary(_messages: list) -> str:
        calls["summary"] += 1
        return "earlier reads summarised"

    mw._acreate_summary = summary

    async def handler(_request: ModelRequest) -> str:
        return "sent"

    request = ModelRequest(
        model=mw.model, messages=messages, system_message=system, tool_choice=None,
        tools=[], response_format=None, state={"messages": messages}, runtime=None,
    )
    try:
        await mw.awrap_model_call(request, handler)
        outcome = "SENT"
    except PromptTooLong:
        outcome = "PromptTooLong"
    band = "in the band" if SMALL_CEILING < size < SMALL_TRIGGER else "outside the band"
    print(
        f"  {label}: request {size} ({band}), head {head}, kept tail {tail} "
        f"-> summary calls {calls['summary']}, {outcome}"
    )


print(f"ceiling {SMALL_CEILING}, 0.85 trigger {SMALL_TRIGGER}")
asyncio.run(probe(20000, 4000, "fits after compaction "))
asyncio.run(probe(1000, 14000, "cannot fit            "))
