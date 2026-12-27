# TODO — Rudra's live ledger

**This is the only ledger.** A finished row is **deleted**, not struck. Row ids
are permanent and are deliberately **not** in execution order — the order is the
*Fix next* queue below.

> ## ⚠ This board was reconstructed on 2026-11-25 and is NOT asserted complete
>
> The previous `TODO.md` was lost (it was gitignored then, and was absent). The rows
> below were recovered from `docs/`, the source tree and `git log`. Because a
> closed row is **deleted** and there is no closed ledger to recover from,
> **anything closed before 2026-11-25 left no trace and anything still open may
> be missing.** Three pre-existing rows were salvaged (OPEN-174, OPEN-181,
> OPEN-183) and are marked as such. If you remember an open item that is not
> here, add it.

---

## Fix next

**VaayuMLX integration plan (pending, separately scoped).** [Rudra work and acceptance gates](../Rudra-integration-with-VaayuMLX.md) cover MLX window discovery (`src/rudra/llm/batching.py:39`), typed busy-stream refusals (`src/rudra/llm/retry.py:102`), MLX single-slot admission, the two-turn tool probe and native run evidence.

**Next: OPEN-194 — final whole-branch review, the only step left.** The work is
implemented, measured, kept, and on `main` (tip `af5ff81`). No record of the review
was found when this file was cleaned on 2026-12-23. Once reviewed, delete the row.

```
P5  the big ones
      OPEN-194  mutable blocks out of the prompt head      docs .../10   final review only  <-- NEXT
      OPEN-195  local state block replaces the summary     docs .../11   BLOCKED (needs an in-situ compaction A/B)

Filed, not yet ordered (owner to place)
      OPEN-237  laya's skill pre-selection never runs in a real run          PLAN READY: docs/superpowers/plans/2026-12-24-open-237-skill-candidates.md (branch off main)
      OPEN-238  no laya gate checks its input fits laya's 512-token budget   filed 2026-12-24; laya clips the input without saying so

laya programme (filed 2026-12-24; proposed order 237 -> 239 -> 240 -> 241; each in a fresh session)
      OPEN-239  laya chooses which tool/MCP/skill definitions a dispatch sends   PLAN READY: docs/superpowers/plans/2026-12-24-open-239-laya-selects-definitions.md (after OPEN-237)
      OPEN-240  laya skips whole Vaayu calls in --auto runs                      PLAN READY: docs/superpowers/plans/2026-12-24-open-240-laya-skips-vaayu-calls.md
      OPEN-241  train laya on Rudra's run history, outside Rudra                 PLAN READY: docs/superpowers/plans/2026-12-24-open-241-train-laya.md (Tasks 1-2 can start now: the archive is losing runs)
```

**Plans:** `docs/superpowers/plans/2026-11-25-vaayu-cost-reduction/`
**Design:** `docs/superpowers/specs/2026-11-25-vaayu-cost-reduction-design.md`
— read §11 first; it overrides §1–§10.

**Read `00-master.md` before any row in this programme.** It carries the two
cost laws every price is computed in, the global constraints, the review focus,
and the live-verification contract.

---

## Blocked and held — do not start these

| row | state | the signal that lifts it |
|---|---|---|
| **OPEN-195** | **BLOCKED** (Rudra-side only) | The `reads_deduped`/`writes_skipped` quality numbers after a lossy capped summary (this item's design input + reopen signal). They need compaction to FIRE in situ. The seed `tempconv` task cannot do that: `context_tokens` scales both the summarization trigger and tool-result eviction (`context/budget.py::evict_limit`), so eviction sheds first. The OPEN-193-AB v2 seed (`scripts/out/open193-ab/`) CAN force it, deterministically and planner-free. |
| **OPEN-197** | **HELD** (owner, 2026-12-03: "write the design down for later") | All of: Vaayu cost queue P1–P3 closed · `$XDG_STATE_HOME/rudra/runs/` holds runs from **≥3 distinct projects** (only `pre-r6-run{0,1,2}` so far — one project). Then Phase 1 only. |

---

## Open rows

### This programme

| row | status | item | evidence |
|---|---|---|---|
| **OPEN-194** | **FINAL REVIEW** (next) | Move the mutable blocks out of the system-prompt head. Both paths. | Implemented and on `main`: `806ce7e`, `80bc603`, `8981a24`, `4502788`, `af5ff81`. Only the final whole-branch review remains. Caveat for the reviewer: the ×3 planner measurement used `tempconv`, a WEAK probe for subtle planner-reasoning drift; `files_touched_empty_on_done` went 2→3 over 3 runs (coder-path, within control variance). |
| **OPEN-195** | **BLOCKED** (Rudra-side only) | Assemble the post-compaction context from `facts.json` / `ledger.json` / `AGENTS.md` / MemPalace instead of generating it. | Blocker: see the table above. The summarize call shares the run's `session_id` and **evicts that session's cached prefix**, which is why each compaction was followed by another 7-token match. **Re-argue the case before building:** the original price (~885 s decode + 197 s re-prefill) predates the 250-token summary cap. The OPEN-193-AB run (2026-12-16) measured removing compaction at ≈ 0 % wall-clock change, within noise: a ~136 s summary decode (inferred, see OPEN-201) nearly cancels the ~103 s of prefill it saves. Evidence: `scripts/out/open193-ab/REPORT.md` (local only). **No date** |
| **OPEN-199** | PENDING (optional) | Add `"apierror"` to `_TRANSIENT_NAME_HINTS` so a bare `openai.APIError` mid-stream drop is retried. From handoff §24 (2026-12-07). | `_TRANSIENT_NAME_HINTS` holds `remoteprotocol`/`readerror` but **not** `apierror` (`llm/retry.py:66-67`, confirmed absent 2026-12-10). Vaayu's prefill-cancel now serves a 503 `server_shutting_down` frame (`app.py:481-484`); on `stream:true` `openai` raises it as a bare `APIError` with no status, which falls through to the name hints and reads **non-transient** — ending a run the old truncated stream survived. Vaayu carries the status in the message text as a working contract (pinned by a test), so "nothing breaks if you skip it" — a robustness nicety |
| **OPEN-201** | PENDING (optional; debuggability — §8a) | Instrument the in-graph compaction summariser so its model call emits a `"kind": "model_call"` debug record (role + seconds + input/output tokens + `ok`), like every other model call. | **Found by OPEN-193-AB (2026-12-16).** The automatic summarisation that fires at 85 % of the window makes a real model call (prefill the conversation + decode the ≤250-tok summary), but it is **not** logged as a `model_call` — an Arm-A run logged exactly 9 (3 coder + 3 tester + 1 planner + 1 reviewer + 1 *out-of-graph* AGENTS.md summariser), none of them the 25 k-context summary, even though `.rudra/run/artifacts/conversation_history/<run>-t1-a1-1.md` proves it ran. So its wall cost is invisible and had to be **inferred** from the coder's inter-call gap (~136 s; OPEN-193-AB couldn't read it directly). This is a §8a gap: "a number that would answer a user's complaint must be WRITTEN." It is distinct from the **out-of-graph** AGENTS.md summariser (role `summariser`, already logged) and from `usage.json` `compactions` (tool-driven only — see §5a). The call lives in deepagents' `SummarizationMiddleware`, which Rudra replaces by name in `middleware/summary_cap.py::capped_summarization_middleware` (the natural wrap point); `UsageMiddleware`/`trace/debug.py::model_call` is the record shape to match. Tag it with the **agent's own role** (so a coder compaction reads `role: coder`), consistent with §5a. Unblocks a direct (not inferred) compaction-cost number and would let OPEN-193-AB's ~136 s be confirmed with a cheap 1–2-run re-measure. |

### Parked feature

| row | status | item | evidence |
|---|---|---|---|
| **OPEN-197** | **HELD** | Cross-project lessons: learn from mistakes that recur across projects, globally, with **zero model calls in a run**. Deterministic mining of the run archive plus user promotion into `~/.rudra/skills/` or a code guard. harness2-inspired; its per-task Propose–Probe–Compose is **rejected** (≥4× rollouts). | Design: `docs/superpowers/specs/2026-12-03-cross-project-lessons-design.md`. Memory is project-scoped today (`memory/taxonomy.py` wing = project dir; recall heading "WHAT THIS PROJECT HAS LEARNED", `memory/render.py:24`). `failure_signature` hashes `file:line` (`loop/bounds.py:79-82`), so it never matches across projects — Phase 1 adds a project-independent key. The user skill source already exists (`skills/sources.py:82`). Archive now exists (OPEN-196, `pre-r6` ×3, 2026-12-11) but from **one** project; the held condition needs ≥3 distinct |

### Filed 2026-12-24

| row | status | item | evidence |
|---|---|---|---|
| **OPEN-237** | PENDING — **plan ready:** [`docs/superpowers/plans/2026-12-24-open-237-skill-candidates.md`](docs/superpowers/plans/2026-12-24-open-237-skill-candidates.md) (self-contained; branch off `main`, not `open-216-ponytail`) | laya's skill pre-selection (OPEN-179's skill half) never runs in a real run. The candidate list is always empty, so `skill_topk` is never called and no `MOST RELEVANT SKILLS` block is ever added. | `subagents/build.py:117-135` `_skill_candidate_names` reads each source with `Path(src).iterdir()` on the real disk. In a run, `context.skills_sources` holds BACKEND ROUTES, not disk paths: `skills/sources.py:52` returns `"/skills/active/"`, passed on at `agent/main_agent.py:1128`. `/skills` does not exist on the host, so `iterdir()` raises `OSError`, which is caught at `:133`, and `_resolve_skill_hint` returns `()` at `build.py:191`. Reproduced: `_skill_candidate_names(('/skills/active/',))` returns `[]`. The engine does reach the subagents (`main_agent.py:1384`), so this is the only cause. Archive: 32 runs under `~/.local/state/rudra/runs/` logged laya decisions (`backend: mlx`): 56 each of `needs_tests`/`complexity`/`domain`, and **0** `skills_topk`, although `skill_topk` logs on every path that calls laya (`decide/gates.py:332`, `:348`). The wiring test passes because it hands the resolver a real temp directory (`tests/decide/test_preselect_wiring.py:127`). OPEN-179's live record never showed this half (`docs/superpowers/plans/2026-11-19-laya-decision-integration/07-LIVE-VERIFICATION.md:77-82`). Fix (decided in the plan): list names through the run's backend with deepagents' own `_alist_skills_with_errors`, the function the skill index is built with, and add a test that feeds the production `"/skills/active/"` value. Fixing it adds a `MOST RELEVANT SKILLS` block to every coder/tester dispatch while laya is on (the plan's §2). The owner's 2026-12-24 direction, that laya should choose which tool/MCP/skill definitions reach the prompt, needs a correct candidate list too, so this fix comes first either way. |
| **OPEN-238** | PENDING (filed 2026-12-24 while checking the laya integration) | No laya gate checks that its input fits laya's budget, and nothing records it when laya clips the input. laya-mlx keeps only the first part of an over-long state and drops the rest without an error. | `decide/catalog.py:157-170` defines `fits_budget`, and its docstring says it "lets a caller refuse to ask when the prompt would overflow" (`:16-17`). No module in `src/` calls it (only `tests/decide/test_catalog.py`). laya-mlx 0.8.1 `common.py:207-208`: "a long state loses tokens here silently". The question head is capped at `head_max_len=192` (`:190`), and the state is cut to the room left inside `max_len=512` (`:233-234`). What the gates pass as state: triage gets the task description (`loop/engine.py:1183`); `recovery_route` gets the verbatim blocker, `task.block_gate_output` (`:1598-1603`); `mcp_hint` and `skill_topk` get the whole dispatch prompt (`subagents/runner.py:667`). Those three line numbers are on `open-216-ponytail` at `b1b13fd`; on `main` they are `:1169`, `:1584` and `:662`. **Unmeasured:** how often a real state is over budget. The archive cannot answer it, because the decision record never logs the raw state (`decide/log.py:4-5`). Settling it needs laya's own count: `build_sequence(..., return_truncation_stats=True)` reports `state_tokens_dropped` (`common.py:195`, `:240-248`). Whether `laya_mlx.decide` exposes that is unverified. §8a: a dropped-token count belongs in the `decision` record. |
| **OPEN-239** | PENDING — **plan ready:** [`docs/superpowers/plans/2026-12-24-open-239-laya-selects-definitions.md`](docs/superpowers/plans/2026-12-24-open-239-laya-selects-definitions.md) (self-contained; branch off `main` after OPEN-237 merges; four owner decisions in its §6 before Task 2) | Owner direction 2026-12-24: laya should decide which tool, MCP and skill definitions a coder/tester dispatch sends, so the prompt shrinks. Plan: a per-role core tool set, plus laya's picks, plus a `load_tool` tool for the rest; hidden tools stay registered and gated; the skills index lists only laya's pick in full; behind `[agent] select_definitions`, shipped off until a Vaayu A/B. | Measured head on `open-216-ponytail` @ `b1b13fd` (fake-model build): coder system ≈ 3,234 tokens + 10 tool schemas ≈ 2,381 tokens; skills section 4,301 chars. 37 archived Vaayu runs: coder (61 invocations) never used `ls`, `glob`, `grep`, `delete`, `compact_conversation`, `remember`, `search_memory`; no coder or tester read a skill file in 84 invocations. Estimated saving ≈ 2,500 tokens per coder call ≈ 18 s per call that re-reads the head (rough Vaayu rate ~7.3 ms per uncached token). A hidden registered tool still runs: `langgraph/prebuilt/tool_node.py:1270` checks registered tools, not the request's; precedent `middleware/delegation_guard.py:62-74`. |
| **OPEN-240** | PENDING — **plan ready:** [`docs/superpowers/plans/2026-12-24-open-240-laya-skips-vaayu-calls.md`](docs/superpowers/plans/2026-12-24-open-240-laya-skips-vaayu-calls.md) (self-contained; branch off `main`; owner decisions in its §5) | In `--auto` runs laya's existing gates are never asked or have nothing to act on, so no Vaayu call is ever removed. Plan: new gates that skip (G1) the clarify stage on greenfield `--auto` runs, (G2) the final "anything missing?" consult, (G3) the AGENTS.md summary; each behind a `[decide]` switch shipped off, plus `[decide] force_skip` to price a skip while laya is zero-shot; outcome labels for these and for `needs_tests` / `failure_class` (for OPEN-241). G4 (reviewer) waits for OPEN-216. | 37 archived Vaayu runs, all `--auto`, 96,009 model-seconds: planner 50.4% (clarify ~519 s/run, architect ~491 s/run), coder 22.7%, tester 19.1%, summariser 5.2%, reviewer 2.7%. `skip_clarify` returns before asking laya when not interactive (`decide/gates.py:58`). Clarify still recorded 221 facts across the runs (`language`, `test_framework`, `package_name`...), so G1's net saving is below its gross. The 32 breakdown calls after coding began (1,807 s) added no task. Expect few skips until OPEN-241. |
| **OPEN-241** | PENDING — **plan ready:** [`docs/superpowers/plans/2026-12-24-open-241-train-laya.md`](docs/superpowers/plans/2026-12-24-open-241-train-laya.md) (self-contained; training outside Rudra per owner 2026-12-24; Rudra-side branch for the exporter, `[decide] thresholds` and model identity in `meta.json`; owner decisions in its §5) | laya abstains on most questions (`complexity` 54/56, `needs_tests` never skips), so the gates remove no work. `rudra decide fit` only calibrates (temperatures change confidence, not choices) and cannot run on this Mac (needs torch). Plan: snapshot the archive, export labelled rows with Rudra's exact question text, add corpus runs / teacher / hand rows, fine-tune upstream PyTorch laya (MPS script, `laya.train.finetune`, RLCD), evaluate on a by-run split, convert/load in laya-mlx, point `[decide] mlx_repo` at it, set thresholds from measured accuracy, A/B on Vaayu. | The archive prunes to 20 runs per project (`state/archive.py:90`, `prune_runs` `:163`): 63 runs / 288 tasks on 2026-11-19 (`LABEL-SOURCES.md`), 37 runs / 59 tasks on 2026-12-24 — **runs are being lost; Task 1 (rsync snapshot) can start now.** Upstream's MPS recipe: `notebooks/laya_finetune_typed_decisions_mps.py` in https://github.com/NandhaKishorM/laya; the `gold` row shape is inferred, not documented, and Task 2 confirms it from source. laya-mlx reads `max_len`/`head_max_len` from the checkpoint config (`laya_mlx/agent.py:230-233`). |

### Carried from the lost ledger — salvaged, subject unverified

| row | status | item | evidence |
|---|---|---|---|
| **OPEN-183** | PENDING | One number is both the httpx read timeout **and** the inter-chunk timeout. | `llm/providers.py:130-133` sets `kwargs["timeout"] = settings.timeout` and `kwargs[chunk_timeout_kwarg] = settings.timeout` from one value; default 300 s (`config/schema.py:345`). Adjacent to OPEN-190 — both bound a request. **Note:** the "130–200 s/token" figure once filed under this row was wrong and has been retracted; real decode is 0.504 s/token |
| **OPEN-181** | PENDING | NVIDIA endpoints answer `400 Unsupported parameter(s): session_id`. | Filed in `docs/superpowers/plans/2026-11-19-laya-decision-integration/`. `llm/factory.py:130-141` sends `extra_body={"session_id": ...}` gated on `accepts_session_id` (`llm/providers.py:192`), which is `True` for `openai_compatible` — and an NVIDIA endpoint is configured that way. **Unverified against the current tree** |
| **OPEN-174** | PENDING | Subject not recoverable. **KEPT deliberately** (owner, 2026-11-25) rather than deleted. | Named only as a `Next:` target in a laya plan's TODO update (`docs/superpowers/plans/2026-11-19-laya-decision-integration/`). No source reference, no commit, no `docs/` text describing it. **Do not delete it, and do not act on it as written** — it is a placeholder holding the id until someone recognises the subject. If you find what it was, replace this row with the real one; a guess is worse than the placeholder |

---

## Rules (from `CLAUDE.md` §2)

1. **Never fix a bug on discovery.** File it here as `PENDING` with `file:line`
   evidence first. Then fix. Then delete the row.
2. **Evidence-based only.** Every claim cites `file:line`. If you cannot verify,
   say so.
3. **Verify before claiming done.** Run the command, show the output.
4. **Nothing is done on unit tests alone.** Every row in this programme has a
   LIVE VERIFICATION section in its plan, and its results belong in the row.
5. **Update this queue in the same edit** as any filing, closing or live run. If
   anything disagrees with it, the queue wins.
6. **One change per measured run** for anything in P3 or later, or neither side
   can attribute the result.

### The gates

```bash
.venv/bin/ruff check src/ tests/     # must print "All checks passed!"
.venv/bin/ruff format --check src/ tests/
uv run pytest -q                     # 4,106 collected on 2026-11-25; never down
```

`uv sync` **uninstalls laya.** Use `uv sync --inexact` or `scripts/dev-sync.sh`.
