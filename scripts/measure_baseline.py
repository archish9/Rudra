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

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from rudra.state.archive import archive_home, project_slug

_HERE = Path(__file__).resolve().parent
_SEED = _HERE / "baseline_project"
_OUT = _HERE / "out"
# OPEN-204: the DURABLE half. `_OUT` is gitignored (.gitignore:229), so every
# summary written there was invisible to `git status` and one `git clean -xfd`
# from gone -- which is how OPEN-196's `pre-r6` arms, OPEN-193-AB's six
# summaries and OPEN-194's two baselines were all lost. This sibling is NOT
# ignored, so an unstaged measurement shows up as untracked and is committed
# with the row it belongs to (the `scripts/out/open203/evidence/` shape, which
# needed a `git add -f` by hand -- made automatic rather than left to per-item
# discipline that two items out of three forgot).
_EVIDENCE = _HERE / "evidence"

# Role model fields safe to surface -- an explicit allow-list, never the whole
# model dict, because `api_key` may sit beside these (CLAUDE.md §8a: a baseline
# summary is going to be pasted into a public GitHub issue).
_MODEL_SAFE_FIELDS = ("provider", "model", "base_url")


_ARM_ENV = "RUDRA_BASELINE_STABLE_PROMPT_HEAD"
_ARM_TRUE = ("1", "true", "yes", "on")
_ARM_FALSE = ("0", "false", "no", "off")

# OPEN-216's A/B knob: which `[agent] ponytail` level the seed project runs.
_PONYTAIL_ENV = "RUDRA_BASELINE_PONYTAIL"


def stable_prompt_head_arm() -> bool:
    """Which OPEN-194 arm this baseline runs. Defaults to the PRODUCT default.

    OPEN-205: an unset `RUDRA_BASELINE_STABLE_PROMPT_HEAD` used to render
    `false` while Rudra ships the flag ON (`config/schema.py`), so a baseline
    that forgot the variable silently measured the non-default product and
    nothing in its output said which arm had run. The default is READ off the
    dataclass field rather than copied as a literal, because a copied literal is
    what drifted.

    An unrecognised spelling RAISES rather than becoming an arm: this runs
    before the first model call, so refusing costs nothing and guessing costs
    the whole measurement.
    """
    import dataclasses

    from rudra.config import AgentConfig

    raw = os.environ.get(_ARM_ENV, "").strip().lower()
    if not raw:
        shipped = {f.name: f.default for f in dataclasses.fields(AgentConfig)}
        return bool(shipped["stable_prompt_head"])
    if raw in _ARM_TRUE:
        return True
    if raw in _ARM_FALSE:
        return False
    raise ValueError(
        f"{_ARM_ENV}={raw!r} is not an arm: say one of "
        f"{', '.join(_ARM_TRUE + _ARM_FALSE)}, or unset it for the product default"
    )


def ponytail_arm() -> str:
    """Which OPEN-216 arm this baseline runs. Defaults to the PRODUCT default.

    `stable_prompt_head_arm`'s rules, for the same reasons (OPEN-205): an unset
    variable reads the AgentConfig field default rather than a copied literal,
    and an unrecognised level RAISES before the first model call.
    """
    import dataclasses

    from rudra.config import AgentConfig
    from rudra.config.schema import VALID_PONYTAIL_LEVELS

    raw = os.environ.get(_PONYTAIL_ENV, "").strip().lower()
    if not raw:
        shipped = {f.name: f.default for f in dataclasses.fields(AgentConfig)}
        return str(shipped["ponytail"])
    if raw in VALID_PONYTAIL_LEVELS:
        return raw
    raise ValueError(
        f"{_PONYTAIL_ENV}={raw!r} is not a level: say one of "
        f"{', '.join(VALID_PONYTAIL_LEVELS)}, or unset it for the product default"
    )


def project_lines(project_dir: Path) -> int:
    """Lines the run left in the project: OPEN-216's "lines added" (design §8).

    Every file Rudra's own walk lists (build output pruned), minus Rudra's state
    and the project's venv. The seed projects start empty, so this is what the
    run wrote. A file that is not UTF-8 text is skipped, not counted as zero.
    """
    from rudra.verify.stubs import project_files

    total = 0
    for name in project_files(Path(project_dir)):
        if Path(name).parts[:1] in ((".rudra",), (".venv",)):
            continue
        try:
            text = (Path(project_dir) / name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        total += text.count("\n")
    return total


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


def _flags(meta: dict) -> dict:
    """The prompt-shape and window arms the RUN recorded (OPEN-205).

    Read off `meta.json`'s `env` block -- what actually ran -- not off the
    harness's own intent. Absent is `None` and not `False`: an archive taken
    before OPEN-205 records neither flag, and "off" and "unknown" are different
    claims (the `cache_reads` rule, one block over).
    """
    env = meta.get("env")
    env = env if isinstance(env, dict) else {}
    return {
        "stable_prompt_head": env.get("stable_prompt_head"),
        "window_from_server": env.get("window_from_server"),
        # OPEN-216: which prompts ran. Absent on an archive older than it.
        "ponytail": env.get("ponytail"),
    }


def _status(task: dict) -> str:
    """The task's status, lowered. TaskStatus is a StrEnum serialised lowercase
    (loop/ledger.py:34-37 -- "done"/"blocked"), but the brief's fixtures wrote
    it uppercase, so match case-insensitively and be right for both."""
    return str(task.get("status", "")).lower()


def _ledger_summary(ledger: dict) -> dict:
    tasks = [t for t in (ledger.get("tasks") or []) if isinstance(t, dict)]
    done = [t for t in tasks if _status(t) == "done"]
    blocked = [t for t in tasks if _status(t) == "blocked"]
    attempts = sum(_int(t.get("attempts", 0)) for t in tasks)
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
        if isinstance(t, dict) and _status(t) == "done" and t.get("files_touched") == []
    )


def summarise(usage: dict, ledger: dict, meta: dict, prompts: list[dict]) -> dict:
    """Fold a run's four artefacts into one comparison row. Pure, never raises.

    Each artefact is coerced to its expected shape: a corrupt run can leave a
    valid-but-non-dict JSON value on disk, and a summary builder that crashes on
    it has destroyed the only copy of the measurement (Review Focus #1).
    """
    usage = usage if isinstance(usage, dict) else {}
    ledger = ledger if isinstance(ledger, dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    prompts = prompts if isinstance(prompts, list) else []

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
        # The arm this run was measured under, without which no cache ratio and
        # no digest count in the row above means anything (OPEN-205).
        "flags": _flags(meta),
        "models": _models(meta),
        "ledger": _ledger_summary(ledger),
        "files_touched_empty_on_done": _files_touched_empty_on_done(ledger),
    }


# ---------------------------------------------------------------------------
# The runner half: scaffold a user-style project, run Rudra, read the archive.
# Not unit-tested where it launches a subprocess; `scaffold`, `read_artefacts`,
# `locate_archive` and `build_report` are pure enough to test and are tested.
# ---------------------------------------------------------------------------


def scaffold(project_dir: Path) -> Path:
    """Render the seed config into ``<project>/.rudra/config.toml``, the way a
    user would configure a project. Writes NO ``.env`` (CLAUDE.md §9). The
    endpoint, model and key-var name come from the environment with Vaayu
    defaults, so one checkout can point the baseline at any OpenAI-wire server.
    """
    project_dir = Path(project_dir)
    values = {
        "provider": os.environ.get("RUDRA_BASELINE_PROVIDER", "vaayu"),
        "base_url": os.environ.get("RUDRA_BASELINE_BASE_URL", "http://localhost:8000/v1"),
        "model": os.environ.get("RUDRA_BASELINE_MODEL", "vaayu"),
        "api_key_env": os.environ.get("RUDRA_BASELINE_API_KEY_ENV", "RUDRA_BASELINE_API_KEY"),
        "context_tokens": int(os.environ.get("RUDRA_BASELINE_CONTEXT_TOKENS", "16384")),
        "timeout": int(os.environ.get("RUDRA_BASELINE_TIMEOUT", "900")),
        # OPEN-208: a richer seed than tempconv has longer coder invocations; a
        # slow concurrency-1 Vaayu one can exceed the 1200 s span-deadline default
        # and halt, producing a discardable run. Raised here, env-overridable.
        "max_invocation_seconds": int(
            os.environ.get("RUDRA_BASELINE_MAX_INVOCATION_SECONDS", "3600")
        ),
        # OPEN-194's A/B knob: render [agent] stable_prompt_head per arm. A TOML
        # bool is lowercase, so the arm is spelled true/false here.
        "stable_prompt_head": "true" if stable_prompt_head_arm() else "false",
        # OPEN-216's A/B knob, rendered as a TOML string.
        "ponytail": ponytail_arm(),
    }
    template = (_SEED / "config.toml.template").read_text(encoding="utf-8")
    rendered = template.format(**values)
    config_dir = project_dir / ".rudra"
    config_dir.mkdir(parents=True, exist_ok=True)
    config_path = config_dir / "config.toml"
    config_path.write_text(rendered, encoding="utf-8")
    return config_path


def _read_json(path: Path | None) -> dict:
    """Read one artefact as a dict. A missing, unreadable, non-JSON or
    valid-but-non-dict file is ``{}`` -- the reader guarantees the shape so no
    caller crashes on a corrupt run's only surviving copy."""
    if path is None:
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _find_file(source: Path, name: str) -> Path | None:
    """An artefact sits flat in an archive dir, but under ``.rudra/run`` in a
    live project (``ledger.json`` in ``run/``, the rest in ``run/logs/``)."""
    for rel in (name, f".rudra/run/logs/{name}", f".rudra/run/{name}"):
        candidate = source / rel
        if candidate.is_file():
            return candidate
    return None


def _find_debug(source: Path) -> Path | None:
    for rel in (".", ".rudra/run/logs"):
        directory = source / rel
        if directory.is_dir():
            hits = sorted(directory.glob("debug-*.jsonl"))
            if hits:
                return hits[-1]
    return None


def _read_prompt_records(debug_path: Path | None) -> list[dict]:
    """The ``prompt`` records (OPEN-187) carry role + system_digest. Read off a
    possibly-truncated JSONL log: a malformed line is skipped, never fatal."""
    if debug_path is None:
        return []
    out: list[dict] = []
    try:
        text = debug_path.read_text(encoding="utf-8")
    except OSError:
        return []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("kind") == "prompt":
            out.append(record)
    return out


def read_artefacts(source: Path) -> tuple[dict, dict, dict, list[dict]]:
    """Read ``usage``, ``ledger``, ``meta`` and the prompt records from a run,
    whether ``source`` is the flat archive copy or the live project tree."""
    usage = _read_json(_find_file(source, "usage.json"))
    ledger = _read_json(_find_file(source, "ledger.json"))
    meta = _read_json(_find_file(source, "meta.json"))
    prompts = _read_prompt_records(_find_debug(source))
    return usage, ledger, meta, prompts


def locate_archive(project_dir: Path, *, home: Path | None = None) -> Path | None:
    """The newest archived run for this project, or None if it never archived.

    Uses Rudra's own ``project_slug`` / ``archive_home`` so a change to the
    archive layout moves this with it rather than drifting from it.
    """
    runs = archive_home(home) / project_slug(Path(project_dir))
    if not runs.is_dir():
        return None
    run_dirs = [d for d in runs.iterdir() if d.is_dir()]
    if not run_dirs:
        return None
    return max(run_dirs, key=lambda d: d.stat().st_mtime)


def build_report(project_dir: Path, archive_dir: Path | None, *, extra: dict | None = None) -> dict:
    """Summarise one run. Prefers the archive copy (it outlives the project);
    falls back to the live project tree. ``archived`` says which it read."""
    source = archive_dir if archive_dir is not None else Path(project_dir)
    usage, ledger, meta, prompts = read_artefacts(source)
    report = summarise(usage, ledger, meta, prompts)
    report["archived"] = archive_dir is not None
    report["archive_path"] = str(archive_dir) if archive_dir is not None else None
    if extra:
        report.update(extra)
    return report


# ---------------------------------------------------------------------------
# OPEN-204: the curated, durable copy of one measurement.
# ---------------------------------------------------------------------------

# The artefacts every past row actually cited. Small, and complete enough that
# `summarise` can be re-run against the folder to re-derive every number in it.
_CURATED_JSON = ("meta.json", "usage.json", "ledger.json")
# OPEN-216: the end-of-run review, archived as review.md. Small, and the only
# record of whether the reviewer followed its format.
_CURATED_TEXT = ("review.md",)

# The debug-log kinds a row cites: the two measurements (`model_call`,
# OPEN-201's `summary: true` among them; `notice`, every guard halt and retry)
# plus `prompt` (OPEN-187), whose `system_digest` is OPEN-194's whole metric.
# `ai_text` and `tool_call` carry uncapped payloads (trace/debug.py) and are
# what makes a debug log large enough to look deletable.
_EVIDENCE_KINDS = ("model_call", "notice", "prompt")

_DEBUG_SLICE_NAME = "debug-slice.jsonl"


def evidence_root() -> Path:
    """Where the durable copy goes. Deliberately NOT under ``scripts/out/``."""
    return _EVIDENCE


def _curated_row(record: dict) -> dict:
    """One debug row, small enough to keep forever.

    A ``prompt`` record carries ``system_text`` only on the call where the head
    changed, and that text is the ~10 k-char head the digest already identifies.
    It is dropped -- and the drop is MARKED, because a copy that reads as
    verbatim and is not is worse than a copy that says what it left out
    (CLAUDE.md §8a: a wrong number is worse than a missing one).
    """
    if record.get("kind") != "prompt" or "system_text" not in record:
        return record
    trimmed = {k: v for k, v in record.items() if k != "system_text"}
    trimmed["system_text_omitted"] = True
    return trimmed


def _write_debug_slice(debug_path: Path, destination: Path) -> bool:
    """Filter one debug log down to the rows a row cites. False if unreadable."""
    try:
        text = debug_path.read_text(encoding="utf-8")
    except OSError:
        return False
    rows: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("kind") in _EVIDENCE_KINDS:
            rows.append(json.dumps(_curated_row(record)))
    try:
        destination.write_text("".join(f"{row}\n" for row in rows), encoding="utf-8")
    except OSError:
        return False
    return True


def curate_evidence(source: Path, destination: Path) -> list[str]:
    """Copy one run's small artefacts out of ``source`` into ``destination``.

    ``source`` is the archive copy or the live project tree -- ``_find_file``
    answers both, so a run that died before ``close()`` and never archived is
    still preserved. Returns the names written, sorted.

    Never raises: this is the only copy of the measurement, and the summary it
    belongs to has already been written by the time this runs.
    """
    source = Path(source)
    destination = Path(destination)
    written: list[str] = []
    try:
        destination.mkdir(parents=True, exist_ok=True)
    except OSError:
        return []
    for name in (*_CURATED_JSON, *_CURATED_TEXT):
        found = _find_file(source, name)
        if found is None:
            continue
        try:
            shutil.copy2(found, destination / name)
        except OSError:
            # One unreadable artefact is a gap, not a reason to drop the rest
            # (archive.py's rule, one level out).
            continue
        written.append(name)
    debug_path = _find_debug(source)
    if debug_path is not None and _write_debug_slice(debug_path, destination / _DEBUG_SLICE_NAME):
        written.append(_DEBUG_SLICE_NAME)
    return sorted(written)


def write_evidence(summary: dict, *, root: Path | None = None) -> Path | None:
    """Write the durable copy of one measurement. Returns where, or None.

    The summary is what a row quotes; the per-run folders are what lets a
    session six weeks later check the quote. Each run's source is read off the
    report itself -- the archive when it archived, the project tree when it did
    not -- so this needs nothing `main` has not already written down.
    """
    base = Path(root) if root is not None else evidence_root()
    destination = base / f"{summary.get('label', 'run')}-{summary.get('timestamp', '')}"
    try:
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "summary.json").write_text(
            json.dumps(summary, indent=2) + "\n", encoding="utf-8"
        )
    except OSError as error:
        print(f"WARNING: could not write the durable copy: {error}", file=sys.stderr)
        return None
    for index, report in enumerate(summary.get("runs") or []):
        if not isinstance(report, dict):
            continue
        source = report.get("archive_path") or report.get("project_dir")
        if not source:
            continue
        curate_evidence(Path(source), destination / f"run{report.get('repeat_index', index)}")
    return destination


def _spread(reports: list[dict]) -> dict:
    """min / max / mean / range of ``wall_seconds`` over the archived runs.

    A run with no wall clock (crashed, no archive) is excluded: it is not a
    slow arm, it is a killed one, and must not widen or narrow the spread.
    """
    walls = [
        r["run"]["wall_seconds"]
        for r in reports
        if r.get("archived") and isinstance(r.get("run", {}).get("wall_seconds"), (int, float))
    ]
    if not walls:
        return {"n": 0, "min": None, "max": None, "mean": None, "range": None}
    return {
        "n": len(walls),
        "min": min(walls),
        "max": max(walls),
        "mean": sum(walls) / len(walls),
        "range": max(walls) - min(walls),
    }


def _run_once(request: str, project_dir: Path, rudra_bin: str, console_log: Path) -> int:
    """Scaffold, then run Rudra once unattended. Console output goes OUTSIDE the
    project: the agent's virtual filesystem would otherwise read its own log as
    a project file (observed on OPEN-188's run)."""
    scaffold(project_dir)
    with console_log.open("w", encoding="utf-8") as handle:
        proc = subprocess.run(
            [rudra_bin, "--auto", "--allow-shell", request],
            cwd=project_dir,
            stdout=handle,
            stderr=subprocess.STDOUT,
            check=False,
        )
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", required=True, help="names the output files")
    parser.add_argument("--repeat", type=int, default=1, help="runs (n=1 is not a measurement)")
    parser.add_argument(
        "--project-root",
        type=Path,
        default=None,
        help="parent for the per-repeat projects (default: a fresh temp dir)",
    )
    parser.add_argument(
        "--request-file",
        type=Path,
        default=_SEED / "REQUEST.txt",
        help="the fixed request (default: the committed seed)",
    )
    parser.add_argument(
        "--rudra-bin",
        default=os.environ.get("RUDRA_BIN", "rudra"),
        help="the rudra executable to drive",
    )
    args = parser.parse_args(argv)

    if args.repeat < 1:
        print("--repeat must be >= 1", file=sys.stderr)
        return 2
    if args.repeat == 1:
        print("WARNING: --repeat 1 is not a measurement; later plans must say n=1", file=sys.stderr)

    request = args.request_file.read_text(encoding="utf-8").strip()
    _OUT.mkdir(exist_ok=True)
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    root = (
        Path(args.project_root)
        if args.project_root
        else Path(tempfile.mkdtemp(prefix="rudra-baseline-"))
    )
    root.mkdir(parents=True, exist_ok=True)

    # Read ONCE, before the first run: an arm that changed mid-measurement is
    # not a measurement, and an unrecognised spelling must stop here rather than
    # after the first model call.
    requested_arm = stable_prompt_head_arm()
    requested_ponytail = ponytail_arm()

    reports: list[dict] = []
    for index in range(args.repeat):
        project_dir = root / f"{args.label}-run{index}"
        project_dir.mkdir(parents=True, exist_ok=True)
        console_log = _OUT / f"baseline-{args.label}-{timestamp}-run{index}.console.log"
        print(f"[{index + 1}/{args.repeat}] running rudra in {project_dir} ...", file=sys.stderr)
        return_code = _run_once(request, project_dir, args.rudra_bin, console_log)
        archive = locate_archive(project_dir)
        if archive is not None:
            shutil.copytree(
                archive,
                _OUT / f"baseline-{args.label}-{timestamp}-run{index}-archive",
                dirs_exist_ok=True,
            )
        report = build_report(
            project_dir,
            archive,
            extra={
                "label": args.label,
                "repeat_index": index,
                # What the HARNESS asked for, beside `flags`, which is what the
                # RUN recorded. Two sources on purpose: a disagreement means the
                # flag never reached the product (OPEN-207's class of defect).
                "stable_prompt_head_requested": requested_arm,
                "ponytail_requested": requested_ponytail,
                "project_lines": project_lines(project_dir),
                "return_code": return_code,
                "project_dir": str(project_dir),
                "console_log": str(console_log),
            },
        )
        reports.append(report)
        status = "archived" if report["archived"] else "NO ARCHIVE"
        print(f"    -> rc={return_code}, {status}", file=sys.stderr)

    summary = {
        "label": args.label,
        "timestamp": timestamp,
        "stable_prompt_head_requested": requested_arm,
        "repeat": args.repeat,
        "request": request,
        "runs": reports,
        "wall_seconds_spread": _spread(reports),
    }
    out_path = _OUT / f"baseline-{args.label}-{timestamp}.json"
    out_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"written: {out_path}")
    # The durable second copy (OPEN-204). Written LAST, so a failure here cannot
    # cost the working copy above, and never fatal for the same reason.
    durable = write_evidence(summary)
    if durable is not None:
        print(f"durable copy (untracked, NOT ignored -- commit it with the row): {durable}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
