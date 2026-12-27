"""Print what one reviewer replay did, step by step (OPEN-224).

argv: <replayed project dir> [<project dir> ...]

Reads the newest .rudra/run/logs/debug-*.jsonl in each project and prints, with
seconds since the log opened: every model call (seconds, tokens, whether it was
the compaction summary or was cut at the output cap), every tool call and its
result, every NOTICE (guard halts, refused compactions, deduped reads,
machine-path explanations) and the subagent_done record. Payloads are cut to
--width characters (default 240); --full prints them whole. Then the review
file the replay wrote.
"""

import json
import sys
from pathlib import Path

KINDS = ("model_call", "tool_call", "tool_result", "notice", "subagent_done")


def trace(project: Path, width: int | None) -> None:
    logs = project / ".rudra" / "run" / "logs"
    debug = max(logs.glob("debug-*.jsonl"), key=lambda p: p.stat().st_mtime)
    print(f"===== {project.name}  {debug.name}")
    t0 = None
    for line in debug.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        ts = rec.get("ts")
        if isinstance(ts, (int, float)) and t0 is None:
            t0 = ts
        kind = rec.get("kind")
        if kind not in KINDS:
            continue
        at = f"{ts - t0:8.1f}s" if isinstance(ts, (int, float)) and t0 is not None else "        ?"
        if kind == "model_call":
            fields = (
                "role",
                "seconds",
                "input_tokens",
                "output_tokens",
                "summary",
                "truncated",
                "ok",
            )
            body = " ".join(f"{k}={rec.get(k)}" for k in fields)
        elif kind == "subagent_done":
            fields = ("seconds", "tool_calls", "tools", "halted", "nudged", "nudge_outcome")
            body = " ".join(f"{k}={rec.get(k)}" for k in fields)
        else:
            body = f"{rec.get('name')}: {rec.get('payload')}"
        body = body.replace("\n", " | ")
        if width and len(body) > width:
            body = body[:width] + " ..."
        print(f"{at} {kind:13} {body}")
    reviews = sorted(logs.glob("review-*.md"), key=lambda p: p.stat().st_mtime)
    if reviews:
        print(f"----- {reviews[-1].name}")
        print(reviews[-1].read_text(encoding="utf-8"))


if __name__ == "__main__":
    args = sys.argv[1:]
    width: int | None = 240
    if "--full" in args:
        args.remove("--full")
        width = None
    if "--width" in args:
        i = args.index("--width")
        width = int(args[i + 1])
        del args[i : i + 2]
    for arg in args:
        trace(Path(arg).expanduser().resolve(), width)
