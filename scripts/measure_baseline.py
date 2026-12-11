"""Take Rudra's own repeatable, archived baseline run against Vaayu (OPEN-196).

`summarise` is pure and unit-tested: it folds a run's four on-disk artefacts
(``usage.json``, ``ledger.json``, ``meta.json`` and the ``prompt`` records from
``debug-<id>.jsonl``) into one comparison row. Every later plan (05-11) cites
the row this produces rather than the design's §7 arithmetic.

`scaffold` and `main` launch a real `rudra` process and need a running Vaayu
server; they are not covered by tests. See ``scripts/README-baseline.md`` for
the Vaayu configuration a baseline is valid against, how to read the summary,
and what voids it.

Every value is read with ``.get`` and a default: the artefacts come off disk
from a run that may have been interrupted, and a script that crashes on a
partial archive has destroyed the only copy of the measurement.
"""

from __future__ import annotations

# Role model fields safe to surface -- an explicit allow-list, never the whole
# model dict, because `api_key` may sit beside these (CLAUDE.md §8a: a baseline
# summary is going to be pasted into a public GitHub issue).
_MODEL_SAFE_FIELDS = ("provider", "model", "base_url")


def _int(value: object, default: int = 0) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _distinct_digests_by_role(prompts: list[dict]) -> dict[str, set[str]]:
    """Unique ``system_digest`` per role over the ``prompt`` records.

    OPEN-194's whole before/after metric. A record missing a role or a digest,
    or one that is not a ``prompt`` record, contributes nothing rather than
    raising -- the list is read off a possibly-truncated debug log.
    """
    by_role: dict[str, set[str]] = {}
    for record in prompts:
        if not isinstance(record, dict):
            continue
        if record.get("kind") != "prompt":
            continue
        role = record.get("role")
        digest = record.get("system_digest")
        if not role or not digest:
            continue
        by_role.setdefault(role, set()).add(digest)
    return by_role


def _role_summary(stats: dict, digest_count: int) -> dict:
    calls = _int(stats.get("calls", 0))
    retries = _int(stats.get("retries", 0))
    exhaustions = _int(stats.get("exhaustions", 0))
    # A rate with no denominator is not 0 -- it is unknown (CLAUDE.md §8a).
    failure_rate = (retries + exhaustions) / calls if calls else None
    return {
        "calls": calls,
        "seconds": stats.get("seconds", 0.0),
        "input_tokens": stats.get("input_tokens", 0),
        "output_tokens": stats.get("output_tokens", 0),
        # cache fields pass through verbatim: a summed None and a summed 0 are
        # different claims (CLAUDE.md §8a -- check cache_reads before input).
        "cached_input_tokens": stats.get("cached_input_tokens"),
        "cache_reads": stats.get("cache_reads"),
        "compactions": _int(stats.get("compactions", 0)),
        "retries": retries,
        "exhaustions": exhaustions,
        "failure_rate": failure_rate,
        "distinct_system_digests": digest_count,
    }


def _models(meta: dict) -> dict:
    out: dict[str, dict] = {}
    for role, cfg in (meta.get("models") or {}).items():
        if not isinstance(cfg, dict):
            continue
        out[role] = {k: cfg[k] for k in _MODEL_SAFE_FIELDS if k in cfg}
    return out


def _batching(meta: dict) -> dict:
    out: dict[str, dict] = {}
    for url, block in (meta.get("batching") or {}).items():
        if not isinstance(block, dict):
            continue
        out[url] = {
            "max_seq_len": block.get("max_seq_len"),
            "ceiling_source": block.get("ceiling_source"),
            "concurrency": block.get("concurrency"),
        }
    return out


def _ledger_summary(ledger: dict) -> dict:
    tasks = ledger.get("tasks") or []
    done = [t for t in tasks if isinstance(t, dict) and t.get("status") == "DONE"]
    blocked = [t for t in tasks if isinstance(t, dict) and t.get("status") == "BLOCKED"]
    attempts = sum(_int(t.get("attempts", 0)) for t in tasks if isinstance(t, dict))
    return {
        "tasks_done": len(done),
        "tasks_blocked": len(blocked),
        "attempts": attempts,
    }


def _files_touched_empty_on_done(ledger: dict) -> int:
    """DONE tasks that touched no file -- *the single highest-signal line.*

    CLAUDE.md §8a: a DONE task with ``files_touched: []`` means a coder
    invocation was dispatched, paid for, and wrote nothing.
    """
    return sum(
        1
        for t in (ledger.get("tasks") or [])
        if isinstance(t, dict) and t.get("status") == "DONE" and t.get("files_touched") == []
    )


def summarise(usage: dict, ledger: dict, meta: dict, prompts: list[dict]) -> dict:
    """Fold a run's four artefacts into one comparison row. Pure, never raises."""
    usage = usage or {}
    ledger = ledger or {}
    meta = meta or {}
    prompts = prompts or []

    run = usage.get("run") or {}
    role_stats = usage.get("roles") or {}
    digests = _distinct_digests_by_role(prompts)

    # The role set is the union of what billed (usage.roles) and what was
    # prompted (debug prompt records): OPEN-194's metric must survive a role
    # that was prompted but whose usage block is absent on a partial archive.
    role_names = set(role_stats) | set(digests)
    roles = {
        name: _role_summary(role_stats.get(name) or {}, len(digests.get(name, set())))
        for name in sorted(role_names)
    }

    return {
        "run": {
            "wall_seconds": run.get("wall_seconds"),
            "suspended_seconds": run.get("suspended_seconds"),
            "counted_seconds": run.get("counted_seconds"),
        },
        "roles": roles,
        "batching": _batching(meta),
        "models": _models(meta),
        "ledger": _ledger_summary(ledger),
        "files_touched_empty_on_done": _files_touched_empty_on_done(ledger),
    }
