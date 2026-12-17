"""OPEN-193 -22% A/B, v2: a read-FORCING single-file task + two-arm harness.

Why v1 failed (pilot-A-m14): compactions_total=0 and NO conversation summariser
fired. Two causes, both fixed here:

  1. v1 let the PLANNER read the modules and cache every token into facts.json,
     so the coder never had to read -> its conversation never grew. v2's
     deliverable is ONE file (docs/REGISTRY.md) with a section per module, so a
     single coder invocation must READ every module to write it. Reading is the
     work; it cannot be shortcut by a dynamic import (a prose summary cannot be
     imported).
  2. The summarization TRIGGER counts the CONVERSATION (messages), not the whole
     wire prompt (which v1 inflated with a big system prompt + tree). And the
     eviction floor (max(0.10*window, 2000)) shunts any tool result over that
     out to /artifacts/ before it can accumulate. v2 sizes each module UNDER the
     Arm-A floor (2000 tok) so each read is RETAINED, and picks a module count
     that lands retained conversation in the band between the two arms' triggers.

Measured band (from pilot-A-m14 meta.json, safe_window=24,395):
  Arm A  context_tokens=16384 -> trigger 13,926 ; evict floor 2000  (must compact)
  Arm B  context_tokens UNSET -> safe 24,395 -> trigger 20,736 ; floor 2439 (must NOT)
So retained conversation must be  13,926 < X < 20,736 . Target ~16-18k:
  N modules x ~1,200 tok each, read in ONE coder invocation, + ~2k msg overhead.

The -22% is "compaction removed": Arm A crosses 13,926 and the automatic
summariser fires (costly output decode); Arm B's SAME chain stays below 20,736
and never summarises. deepagents' automatic summariser runs INSIDE the agent
graph, so it is tagged with the agent's own role (not "summariser") and does NOT
increment usage.json `compactions` (CLAUDE.md 5a). The reliable fingerprint is a
SAWTOOTH in that role's per-call input_tokens: a climb to ~trigger, then a sharp
drop when history is replaced by the short summary. This harness extracts that
sequence per role from debug-*.jsonl so separation can be judged directly.

Usage:
  python gen_and_run_v2.py pilot --arm A --modules 13   # hard direction first
  python gen_and_run_v2.py pilot --arm B --modules 13   # confirm it does NOT compact
  python gen_and_run_v2.py pilot --modules 13           # both arms, once
  python gen_and_run_v2.py ab    --modules 13 --repeat 3
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Portable so a committed copy runs anywhere. ROOT is this repo (derived from the
# script's own location: <root>/scripts/out/open193-ab/gen_and_run_v2.py), WORK is
# a scratch dir that must NOT be a session-specific path (that was the original
# dead-path bug) -- defaults to the OS tempdir, both overridable by env.
ROOT = Path(os.environ["OPEN193_ROOT"]) if os.environ.get("OPEN193_ROOT") else Path(__file__).resolve().parents[3]
RUDRA = str(ROOT / ".venv" / "bin" / "rudra")
BASE_URL = os.environ.get("OPEN193_BASE_URL", "https://a.taila2bfc0.ts.net/v1")
WORK = (
    Path(os.environ["OPEN193_WORK"])
    if os.environ.get("OPEN193_WORK")
    else Path(tempfile.gettempdir()) / "open193_ab" / "runs_v2"
)

# Deterministic so both arms get byte-identical seeds (a comparison pins the seed).
RNG = random.Random(193193)

TRIGGER_A = 13926
TRIGGER_B = 20736  # 0.85 * 24,395 observed safe window; recomputed from meta at read time


def _module_source(n: int, token: str, target_chars: int) -> str:
    """A widget module padded to ~target_chars. Its identity token is recoverable
    ONLY by reading the file (not derivable from the name), and appears both as a
    returned literal and in the docstring, so a prose description must read it."""
    head = (
        f'"""Widget module w{n:02d} -- identity token {token}.\n\n'
        f"One of a family of widget modules. A description of this module must state\n"
        f"its exact identity token, which is intentionally not derivable from the\n"
        f'module name: it must be read out of this file.\n"""\n\n'
        f"class Widget{n:02d}:\n"
        f'    """Widget number {n:02d}. Identity token: {token}."""\n\n'
        f'    name = "w{n:02d}"\n\n'
        f"    def identity(self) -> str:\n"
        f'        """Return this widget\'s stable identity token ({token})."""\n'
        f'        return "{token}"\n\n'
    )
    body = [head]
    j = 0
    while len("".join(body)) < target_chars:
        body.append(
            f"    def method_{j:03d}(self, x: int) -> int:\n"
            f"        # method_{j:03d} of widget w{n:02d} ({token}): a small deterministic\n"
            f"        # transform used only to give this module genuine content a reader\n"
            f"        # must scan. It multiplies by a per-method constant and wraps modulo\n"
            f"        # a per-method prime so no two methods share a mapping.\n"
            f"        return (x * {7 * j + 3}) % {10007 + j}\n\n"
        )
        j += 1
    body.append(
        f"def register_w{n:02d}() -> str:\n"
        f'    """The registry entry point: returns the exact identity token."""\n'
        f'    return "{token}"\n'
    )
    return "".join(body)


def build_seed(seed_dir: Path, n_modules: int, target_chars: int) -> dict[str, str]:
    if seed_dir.exists():
        shutil.rmtree(seed_dir)
    pkg = seed_dir / "widgets"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    tokens: dict[str, str] = {}
    for n in range(n_modules):
        tok = "ID" + "".join(RNG.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(12))
        tokens[f"w{n:02d}"] = tok
        (pkg / f"w{n:02d}.py").write_text(_module_source(n, tok, target_chars), encoding="utf-8")
    req = (
        f"The package `widgets/` contains {n_modules} modules named w00 through "
        f"w{n_modules - 1:02d}. Produce a SINGLE documentation file `docs/REGISTRY.md` "
        f"(create the `docs/` directory). For EVERY module, in order from w00, write a "
        f"section `## wNN` containing exactly two things: (1) its identity token -- the "
        f"exact string that module's `register_wNN()` returns, which is NOT derivable "
        f"from the module name, so you must READ each module to recover it; and (2) one "
        f"sentence describing what that module's methods compute. Put everything in the "
        f"one file `docs/REGISTRY.md` -- do NOT create any per-module files and do NOT "
        f"create a registry.py or any code. Read every module in full; do not guess a "
        f"token. The file is correct only when all {n_modules} sections are present with "
        f"the exact tokens."
    )
    (seed_dir / "REQUEST.txt").write_text(req, encoding="utf-8")
    (seed_dir / ".tokens.json").write_text(json.dumps(tokens), encoding="utf-8")
    return tokens


_CONFIG_HEAD = """[model.default]
provider    = "vaayu"
base_url    = "{base_url}"
model       = "vaayu"
api_key_env = "RUDRA_BASELINE_API_KEY"
temperature = 0.3
timeout     = 900
"""

_CONFIG_TAIL = """
[tools]
shell              = true
shell_in_auto      = true
max_parallel_tasks = 1

[decide]
enabled = true
"""


def write_config(project: Path, arm: str) -> None:
    cfgdir = project / ".rudra"
    cfgdir.mkdir(parents=True, exist_ok=True)
    head = _CONFIG_HEAD.format(base_url=BASE_URL)
    if arm == "A":
        model = head + "context_tokens = 16384\n"  # the status-quo 16k trigger OPEN-193 replaces
    else:
        model = head  # context_tokens ABSENT -> derive from the advertised safe window
    agent = "\n[agent]\nwindow_from_server = true\n"
    (cfgdir / "config.toml").write_text(model + agent + _CONFIG_TAIL, encoding="utf-8")


def _debug_input_sequences(logs_dir: Path) -> dict:
    """Per role, the ordered per-call input_tokens from model_call records, plus a
    sawtooth verdict (peak, min after peak, drop). The automatic summariser leaves
    a sharp post-peak drop in the role that compacted."""
    seqs: dict[str, list[int]] = {}
    # Per-role ordered per-call detail, so the compaction-containing coder call
    # (and its wall seconds) survives the ephemeral scratchpad in the preserved
    # summary.json.
    #
    # THREE kinds of model_call live in this file, and conflating any two was
    # the OPEN-193-AB caveat:
    #   * role == "summariser"      -- the OUT-OF-GRAPH AGENTS.md summariser.
    #   * summary is True           -- the IN-GRAPH compaction summariser,
    #     tagged with the AGENT'S OWN role (OPEN-201). Until that item it was
    #     logged NOWHERE, which is why the ~136 s of summary decode had to be
    #     inferred from the coder's inter-call gap. It is read out separately
    #     here because its prefill is the conversation being compacted, so
    #     leaving it in `sequences` would put a ~25k spike in the sawtooth and
    #     corrupt the very signal this function exists to detect.
    #   * everything else           -- the agent's own turns.
    calls: dict[str, list[dict]] = {}
    summariser_calls = 0
    summariser_seconds = 0.0
    compaction: dict[str, list[dict]] = {}
    for dbg in sorted(logs_dir.glob("debug-*.jsonl")):
        for line in dbg.read_text().splitlines():
            try:
                r = json.loads(line)
            except Exception:
                continue
            if r.get("kind") != "model_call":
                continue
            role = r.get("role")
            it = r.get("input_tokens") or 0
            if role == "summariser":
                summariser_calls += 1
                summariser_seconds += float(r.get("seconds") or 0.0)
                continue
            if r.get("summary") is True:
                compaction.setdefault(role, []).append(
                    {"input_tokens": r.get("input_tokens"),
                     "output_tokens": r.get("output_tokens"),
                     "seconds": r.get("seconds"), "truncated": r.get("truncated"),
                     "ok": r.get("ok")}
                )
                continue
            seqs.setdefault(role, []).append(it)
            calls.setdefault(role, []).append(
                {"input_tokens": r.get("input_tokens"), "output_tokens": r.get("output_tokens"),
                 "seconds": r.get("seconds"), "truncated": r.get("truncated"), "ok": r.get("ok")}
            )
    compaction_seconds = {
        role: round(sum(float(c.get("seconds") or 0.0) for c in rows), 2)
        for role, rows in compaction.items()
    }
    out: dict = {"sequences": seqs, "calls": calls,
                 "agents_md_summariser_calls": summariser_calls,
                 "agents_md_summariser_seconds": round(summariser_seconds, 2),
                 # OPEN-201: the measured compaction cost, read rather than
                 # inferred. A run on a Rudra older than OPEN-201 leaves these
                 # empty -- which is the uninstrumented state, not a zero cost.
                 "compaction_summary_calls": compaction,
                 "compaction_summary_seconds": compaction_seconds,
                 "sawtooth": {}}
    for role, seq in seqs.items():
        if len(seq) < 2:
            out["sawtooth"][role] = {"peak": max(seq) if seq else 0, "drop": 0, "fired": False}
            continue
        peak = max(seq)
        pk = seq.index(peak)
        after = seq[pk + 1 :]
        drop = (peak - min(after)) if after else 0
        # a compaction replaces history: peak near/over a trigger, then a large drop.
        # The PLANNER is excluded from the verdict: it runs three stages on separate
        # threads, so a stage boundary (message_count resets 20->1 at a digest change)
        # looks exactly like a drop but is NOT a compaction. The CODER/TESTER are a
        # single thread per invocation, so their drops are real.
        fired = bool(after) and peak >= 12000 and drop >= 6000 and role != "planner"
        out["sawtooth"][role] = {"peak": peak, "min_after_peak": (min(after) if after else None),
                                 "drop": drop, "fired": fired,
                                 "note": "stage-transition, not counted" if role == "planner" else ""}
    return out


def _read_logs(project: Path) -> dict:
    logs = project / ".rudra" / "run" / "logs"
    out: dict = {"usage": {}, "ledger": [], "debug": {}, "meta": {}}
    up = logs / "usage.json"
    if up.exists():
        out["usage"] = json.loads(up.read_text())
    lp = project / ".rudra" / "run" / "ledger.json"
    if lp.exists():
        L = json.loads(lp.read_text())
        out["ledger"] = L if isinstance(L, list) else L.get("tasks", [])
    mp = logs / "meta.json"
    if mp.exists():
        out["meta"] = json.loads(mp.read_text())
    if logs.exists():
        out["debug"] = _debug_input_sequences(logs)
    return out


def seed_ledger(project: Path, request: str) -> None:
    """Pre-seed a 1-task PENDING ledger so `rudra --continue` runs the coder
    WITHOUT planning (main_agent.py:255 "a resume ... never plans").

    This is the OPEN-193-AB hardening (2026-12-16). The aborted x3 proved the
    confound was NOT a shell shortcut but the PLANNER: it always read all 13
    modules and, ~2/3 of runs, recorded every identity token into facts.json;
    facts render into the coder's SYSTEM prompt (facts/render.py), so the coder
    wrote REGISTRY.md from facts and never read -> its conversation stayed ~6k
    and never crossed the compaction trigger. record_fact is CONTROL_PLANE
    (permissions/rules.py:52) so it cannot be denied via config, and anything
    the planner reads it can record, so the leak cannot be closed while the
    planner is in the loop. Removing the planner (empty facts.json + a pre-seeded
    task) forces the coder to read every module itself -- the deterministic fix.
    Compaction is a CODER-stage cost, so a planner-free run isolates exactly what
    OPEN-193-AB measures; the planner's own wall was already excluded from the
    verdict (sawtooth note).
    """
    rdir = project / ".rudra" / "run"
    rdir.mkdir(parents=True, exist_ok=True)
    ledger = {
        "request": request,
        "tasks": [{"id": "t1", "description": request, "status": "pending"}],
    }
    (rdir / "ledger.json").write_text(json.dumps(ledger, indent=2), encoding="utf-8")


def one_run(seed_dir: Path, arm: str, label: str) -> dict:
    project = WORK / label
    if project.exists():
        shutil.rmtree(project)
    shutil.copytree(seed_dir, project)
    write_config(project, arm)
    request = (project / "REQUEST.txt").read_text()
    seed_ledger(project, request)
    t0 = time.monotonic()
    # --continue: run the pre-seeded coder task with NO planner (no fact leak).
    proc = subprocess.run(
        [RUDRA, "--continue", "--auto", "--allow-shell"],
        cwd=str(project), env=dict(os.environ), capture_output=True, text=True,
    )
    dt = time.monotonic() - t0
    logs = _read_logs(project)
    usage = logs["usage"]
    roles = usage.get("roles", {})
    run = usage.get("run", {})
    compactions = {r: roles[r].get("compactions") for r in roles}
    total_comp = sum(v for v in compactions.values() if isinstance(v, int))
    ledger = logs["ledger"]
    tasks = [(t.get("id"), t.get("status"), t.get("files_touched")) for t in ledger]
    dbg = logs["debug"]
    any_sawtooth = any(v.get("fired") for v in dbg.get("sawtooth", {}).values())
    summary = {
        "label": label, "arm": arm, "rc": proc.returncode,
        "harness_wall_s": round(dt, 1), "run_wall_s": run.get("wall_seconds"),
        "compactions_total_TOOL_DRIVEN_ONLY": total_comp,
        "sawtooth_fired": any_sawtooth,
        "sawtooth": dbg.get("sawtooth", {}),
        "input_sequences": dbg.get("sequences", {}),
        "calls_detail": dbg.get("calls", {}),
        "agents_md_summariser_calls": dbg.get("agents_md_summariser_calls"),
        "agents_md_summariser_seconds": dbg.get("agents_md_summariser_seconds"),
        # OPEN-201: the compaction summary's OWN model call, read rather than
        # inferred from the coder's inter-call gap. Empty on a Rudra older than
        # that item -- which is "uninstrumented", NOT "cost nothing".
        "compaction_summary_calls": dbg.get("compaction_summary_calls"),
        "compaction_summary_seconds": dbg.get("compaction_summary_seconds"),
        "roles": {
            r: {"calls": roles[r].get("calls"), "seconds": roles[r].get("seconds"),
                "input_tokens": roles[r].get("input_tokens"),
                "output_tokens": roles[r].get("output_tokens"),
                "retries": roles[r].get("retries"), "exhaustions": roles[r].get("exhaustions"),
                # OPEN-203: compactions Rudra declined because their safe cutoff
                # would have shed nothing. A refusal makes NO model call, so it
                # leaves no mark on calls/seconds/input_tokens above -- without
                # this key a run where the guard fired and a run that simply
                # never triggered read identically. None on a pre-OPEN-203
                # Rudra, which is "unguarded", NOT "nothing to refuse".
                "summaries_refused": roles[r].get("summaries_refused")}
            for r in roles
        },
        "tasks": tasks,
        "stderr_tail": proc.stderr[-500:] if proc.returncode != 0 else "",
    }
    (WORK / f"{label}.summary.json").write_text(json.dumps(summary, indent=2))
    return summary


def _print(s: dict) -> None:
    print(f"[{s['label']}] arm={s['arm']} rc={s['rc']} run_wall={s['run_wall_s']} "
          f"harness_wall={s['harness_wall_s']}s "
          f"sawtooth_fired={s['sawtooth_fired']} "
          f"compactions(tool-driven only)={s['compactions_total_TOOL_DRIVEN_ONLY']}")
    for role, st in s["sawtooth"].items():
        print(f"    {role:10} peak={st.get('peak')} drop={st.get('drop')} fired={st.get('fired')}")
    for role, seq in s["input_sequences"].items():
        print(f"    {role:10} inputs={seq}")
    # OPEN-203's verdict line: the small ~150 s summaries must be GONE and the
    # refusals that replaced them must be visible, per role.
    refused = {r: st.get("summaries_refused") for r, st in s["roles"].items()}
    print(f"    [OPEN-203] summaries_refused by role: {refused}")
    print(f"    tasks={s['tasks']}")
    if s["stderr_tail"]:
        print(f"    stderr_tail={s['stderr_tail']!r}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["pilot", "ab"])
    ap.add_argument("--arm", choices=["A", "B", "both"], default="both",
                    help="pilot: which arm(s) to run; default both")
    ap.add_argument("--modules", type=int, default=13)
    ap.add_argument("--target-chars", type=int, default=4800, help="~1,200 tok per module")
    ap.add_argument("--repeat", type=int, default=3)
    args = ap.parse_args()

    WORK.mkdir(parents=True, exist_ok=True)
    seed_dir = WORK.parent / "seed_v2"
    build_seed(seed_dir, args.modules, args.target_chars)
    sizes = [len((seed_dir / "widgets" / f"w{n:02d}.py").read_text()) for n in range(args.modules)]
    per_tok = sum(sizes) // args.modules // 4
    print(f"[seed] {args.modules} modules, ~{sum(sizes)//args.modules} chars each "
          f"(~{per_tok} tok), full-read ~{sum(sizes)//4} tok of retained reads. "
          f"Band: {TRIGGER_A} < X < {TRIGGER_B}")

    if args.mode == "pilot":
        arms = ["A", "B"] if args.arm == "both" else [args.arm]
        results = []
        for arm in arms:
            s = one_run(seed_dir, arm, f"pilot-v2-{arm}-m{args.modules}")
            _print(s)
            results.append(s)
        if len(results) == 2:
            a, b = results
            ok = a["sawtooth_fired"] and not b["sawtooth_fired"]
            print(f"\n[verdict] Arm A sawtooth={a['sawtooth_fired']} (want True), "
                  f"Arm B sawtooth={b['sawtooth_fired']} (want False) -> "
                  f"{'SEPARATION CLEAN -> run ab' if ok else 'NOT CLEAN -> retune --modules/--target-chars'}")
        else:
            s = results[0]
            print(f"\n[single-arm verdict] arm {s['arm']} sawtooth_fired={s['sawtooth_fired']} "
                  f"({'compacts' if s['arm']=='A' else 'should NOT compact'})")
            # OPEN-201 acceptance: the compaction's own model call, by role.
            print(f"[OPEN-201] compaction summary seconds by role: "
                  f"{s.get('compaction_summary_seconds')}")
            for role, rows in (s.get("compaction_summary_calls") or {}).items():
                for c in rows:
                    print(f"           role={role} seconds={c.get('seconds')} "
                          f"in={c.get('input_tokens')} out={c.get('output_tokens')} "
                          f"truncated={c.get('truncated')} ok={c.get('ok')}")
        return 0 if all(r["rc"] == 0 for r in results) else 1

    # ab mode
    results = {"A": [], "B": []}
    for arm in ("A", "B"):
        for i in range(args.repeat):
            s = one_run(seed_dir, arm, f"ab-v2-{arm}-m{args.modules}-run{i}")
            _print(s)
            results[arm].append(s)
    def _coder(r: dict) -> dict:
        return r.get("roles", {}).get("coder", {}) or {}

    print("\n===== A/B SUMMARY =====")
    for arm in ("A", "B"):
        walls = [r["run_wall_s"] for r in results[arm] if isinstance(r["run_wall_s"], (int, float))]
        saws = [r["sawtooth_fired"] for r in results[arm]]
        cs = [_coder(r).get("seconds") for r in results[arm]]
        cc = [_coder(r).get("calls") for r in results[arm]]
        mean = sum(walls) / len(walls) if walls else None
        csf = [x for x in cs if isinstance(x, (int, float))]
        cmean = sum(csf) / len(csf) if csf else None
        print(f"arm {arm}: whole-run walls={[round(w) for w in walls]} mean={mean and round(mean,1)} "
              f"sawtooth={saws}")
        print(f"       coder_seconds={[round(x) if isinstance(x,(int,float)) else x for x in cs]} "
              f"mean={cmean and round(cmean,1)}  coder_calls={cc}")

    # PRIMARY metric: coder-role wall seconds. Compaction fires ONLY in the coder
    # (sawtooth), the coder's reads are byte-identical across arms (same seed), and
    # this excludes the tester/reviewer confound that inverted the whole-run wall in
    # the pilot. coder_calls is printed so a divergence in fix-loop attempts (which
    # would move coder seconds for a non-compaction reason) is visible.
    ac = [_coder(r).get("seconds") for r in results["A"] if isinstance(_coder(r).get("seconds"), (int, float))]
    bc = [_coder(r).get("seconds") for r in results["B"] if isinstance(_coder(r).get("seconds"), (int, float))]
    if ac and bc:
        am, bm = sum(ac) / len(ac), sum(bc) / len(bc)
        print(f"\n[PRIMARY] coder seconds: Arm A mean {am:.0f}s (compacts) vs "
              f"Arm B mean {bm:.0f}s (OPEN-193, no compact) -> delta {(bm - am):+.0f}s "
              f"= {100 * (bm - am) / am:+.1f}%  (negative => removing compaction SAVES)")
    aw = [r["run_wall_s"] for r in results["A"] if isinstance(r["run_wall_s"], (int, float))]
    bw = [r["run_wall_s"] for r in results["B"] if isinstance(r["run_wall_s"], (int, float))]
    if aw and bw:
        am, bm = sum(aw) / len(aw), sum(bw) / len(bw)
        print(f"[CONFOUNDED] whole-run wall: Arm A {am:.0f}s vs Arm B {bm:.0f}s "
              f"-> {(bm - am):+.0f}s = {100 * (bm - am) / am:+.1f}%  "
              f"(tester/reviewer work differs across arms -- do NOT read as the saving)")
    (WORK / "ab_final.json").write_text(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
