Work item OPEN-203 (Rudra) — a compaction summary fires on every subagent
invocation's second turn, on a ~1k-token conversation, and compacts the task
prompt itself away. Investigate the mechanism, then fix it. This is a
CORRECTNESS item, not just a cost item: the agent loses its verbatim
instructions from turn 2 onward.

FIRST, before anything else:
- Read CLAUDE.md at the repo root in full. Obey the "NO GUESSWORK" rule: every
  file:line and every NUMBER below is a CLAIM to re-verify against the tree, not
  a fact to inherit. Line numbers drift — re-check them by opening the files.
  Several numbers below were measured against installed deepagents 0.7.4 /
  langchain 1.3.14; confirm the installed versions still match before trusting
  any of them.
- Read TODO.md, especially: the "## Fix next" block, the OPEN-203 row (which is
  the condensed form of this document), the OPEN-193-AB row and the OPEN-195
  row, plus CLAUDE.md §5a (Context Management) and §8a (Debuggability).
  TODO.md is gitignored — edit it ON DISK, do NOT commit it.

Work on a FRESH FEATURE BRANCH off main (e.g. feat/open-203-summary-trigger) in
the MAIN working tree — NOT a git worktree (owner constraint).

BEFORE YOU START: `uv pip install laya-mlx` if `laya_build(cfg)` does not return
"mlx". With `[decide] enabled = true` (the default) the run-entry gate at
`RudraAgent.run()` STOPS a run before planning when laya is not importable, so a
missing sidecar kills any measured run, not just a laya one. A plain `uv sync`
strips it; use `uv sync --inexact` or scripts/dev-sync.sh.

================================================================================
THE EVIDENCE (measured 2026-12-17, live on Vaayu — this is what you are fixing)
================================================================================

Source run: one Arm-A case of `scripts/out/open193-ab/gen_and_run_v2.py`
(`pilot --arm A --modules 13`), rc=0, wall 4249.3 s, sawtooth fired on the
coder, task DONE with files_touched=['docs/REGISTRY.md','test_REGISTRY.py'].

PRESERVED EVIDENCE — read these first, they are the whole case:
  scripts/out/open203/evidence/model_calls.json          (20 model_call records, t_rel added)
  scripts/out/open203/evidence/77e3d0440c40-t1-tester.md (1,440 B — THE correctness proof)
  scripts/out/open203/evidence/77e3d0440c40-t1-a1-1.md   (74 KB, coder attempt 1)
  scripts/out/open203/evidence/77e3d0440c40-t1-a2-2.md   (80 KB, coder attempt 2)
  scripts/out/open203/evidence/meta.json
  scripts/out/open203/evidence/pilot-v2-A-m13.summary.json
  (`scripts/out/` is gitignored — these were force-added deliberately, because
   OPEN-193-AB's raw evidence was lost exactly this way. Keep them.)
Also durable, written by state/archive.py:
  ~/.local/state/rudra/runs/pilot-v2-A-m13-15c7e733/77e3d0440c40/

The run made 6 `"summary": true` model_call records (that field exists because
of OPEN-201, closed 2026-12-17, commit 2c36f85). ALL SIX are truncated at
exactly 250 output tokens — the OPEN-191 cap is cutting every summary short:

  role=coder   seconds=148.33  in=962    out=250  truncated=True
  role=coder   seconds=285.15  in=21942  out=250  truncated=True   <- a REAL compaction
  role=coder   seconds=153.52  in=1449   out=250  truncated=True
  role=coder   seconds=291.30  in=22973  out=250  truncated=True   <- a REAL compaction
  role=tester  seconds=150.66  in=983    out=250  truncated=True
  role=tester  seconds=157.23  in=971    out=250  truncated=True

  coder 878.3 s + tester 307.9 s = 1,186.2 s = 28 % of the run's wall.
  Four of the six fired at in=962/1,449/983/971 — one per invocation
  (coder x2, tester x2), immediately after that invocation's FIRST model call.
  ~610 s of the run is those four.

THE CORRECTNESS HALF — `77e3d0440c40-t1-tester.md` is 1,440 bytes and contains:
  * one `## Summarized at 2026-12-17T05:40:24` block holding EXACTLY ONE
    message: the tester's opening HumanMessage — the PROJECT FILES listing plus
    the VERBATIM task request, ending "Write tests for it, run them, and report
    what happened." So from turn 2 that agent reads a <=250-token SUMMARY of its
    own instructions instead of the instructions.
  * a second `## Summarized at 2026-12-17T05:46:39` block with NOTHING under it
    — it offloaded nothing at all and still cost 157.23 s.

================================================================================
WHAT IS ALREADY ESTABLISHED (verified locally, no network — re-verify anyway)
================================================================================

`compute_summarization_defaults(model)` (deepagents/middleware/summarization.py,
~:249) decides trigger/keep from `model.profile["max_input_tokens"]`.
`llm/factory.py` (~:150-159) sets that key from `effective_context_tokens`, and
ONLY when it is not None — its own comment says this converts deepagents' 170k
trigger to ("fraction", 0.85) "only when this key is an int".

Measured by constructing the real Arm-A coder model and calling the real
function (no network; reproduce it before trusting it):

    context_tokens=16384 (Arm A):  trigger=('fraction', 0.85)  keep=('fraction', 0.1)
                                   truncate_args={'trigger': ('fraction',0.85),
                                                  'keep': ('fraction',0.1)}
    context_tokens unset:          trigger=('tokens', 170000)  keep=('messages', 6)
                                   truncate_args={'trigger': ('messages',20),
                                                  'keep': ('messages',20)}

So on Arm A: trigger = 0.85 x 16384 = 13,926 tokens, and **keep = 0.1 x 16384 =
1,638 tokens**.

LEADING HYPOTHESIS — PLAUSIBLE, NOT PROVEN. DO NOT IMPLEMENT AGAINST IT UNTIL
YOU HAVE CONFIRMED IT:
  The summary's input is the OLD part of the conversation (what
  `_partition_messages` hands to `_create_summary`), not the whole thing. With
  keep = 1,638 tokens, the only message older than the kept tail after turn 1 is
  the opening task prompt — which is ~962 tokens, matching `in=962` and matching
  the tester history file exactly. The trigger is then crossed not by the
  conversation but by the SYSTEM PROMPT, which Rudra makes large (facts, the
  PROJECT FILES listing, skills inlined per OPEN-168, recall, the MCP catalog) —
  CLAUDE.md §5a already flags that nothing measures system-prompt growth as a
  whole.

  THE CRUX TO SETTLE FIRST: does the `total_tokens` that reaches
  `_should_summarize(messages, total_tokens)`
  (langchain/agents/middleware/summarization.py ~:583) INCLUDE the system
  message? Read the caller. If it does, a big system prompt alone can trip
  compaction on an empty conversation, and that is the bug. Note there is a
  second path, `_should_summarize_based_on_reported_tokens` (~:561), which reads
  the last AIMessage's `usage_metadata.total_tokens` — that number definitely
  includes the system prompt, because it is what the provider billed. Establish
  WHICH path fired before fixing either.

  Also check `_determine_cutoff_index` / `_partition_messages`: a `keep` of
  1,638 tokens against Rudra's prompts may make the first user message
  summarizable the moment anything is appended.

================================================================================
WHAT TO BUILD
================================================================================

1. ESTABLISH THE MECHANISM FIRST, with a test that reproduces it offline. Do not
   start from a live run — the 4,249 s Arm-A case is expensive and the repro
   above is free. A unit test that drives the real middleware with a Rudra-sized
   system prompt and a small conversation, and asserts a summary is requested,
   IS the diagnosis. Write it before any fix (TDD).

2. FIX THE ROOT CAUSE, not the symptom. Candidate directions, in the order they
   should be considered, but let the evidence choose:
   a. The task prompt must never be summarized away. Whatever else changes, the
      opening HumanMessage carrying the request is the agent's instructions.
   b. `keep` at 10 % of the window is likely too small for Rudra's prompt sizes.
   c. If the trigger counts the system prompt, then a window-fraction trigger is
      being compared against something it was not meant to bound — the
      conversation is what compaction can shed; the system prompt is rebuilt in
      full every call and compaction cannot touch it (CLAUDE.md §5a).
   Rudra already owns this seam: `middleware/summary_cap.py::capped_summarization_
   middleware` is the ONE place Rudra builds this middleware, and
   `create_summarization_middleware` accepts `trigger`/`keep` only via
   `compute_summarization_defaults` — check whether the deepagents factory lets
   you pass them, and if not, say so rather than monkeypatching.

3. DO NOT widen the scope into OPEN-195 (which deletes the generated summary
   entirely) or OPEN-202 (`compact_conversation`'s summary is both uncapped and
   unlogged). Both are filed. If the fix here makes either cheaper, note it.

4. WHILE YOU ARE HERE, reconsider the 250-token cap: all six summaries were
   truncated at it. A summary of a 22,973-token conversation cut off at 250
   tokens may be losing information the agent needs. That is OPEN-191's number
   and OPEN-195's argument — report what you see, change it only with a measured
   reason, and say which.

================================================================================
ACCEPTANCE (verify, don't assert — CLAUDE.md §2.4)
================================================================================

1. A UNIT TEST (no network) that FAILS before the fix and PASSES after,
   reproducing the turn-1 summary with a Rudra-sized system prompt. Confirm it
   goes red by reverting your fix — a test that never failed proves nothing.
2. A test pinning that the opening task-prompt HumanMessage survives whatever
   compaction does.
3. Gates green: `.venv/bin/ruff check src/ tests/` -> "All checks passed!";
   `.venv/bin/ruff format --check src/ tests/`; suite via
   `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest -q`
   (NEVER `uv run pytest` or plain `uv sync` — both UNINSTALL the required laya
   sidecar; and `.venv/bin/python -m pytest` without the venv on PATH fails
   `test_the_two_halves_agree_about_which_python_is_rudras`).
   Baseline to beat on this machine as of 2026-12-17 (commit b616bc3):
   **4365 passed / 2 skipped / 0 failed**. Must not regress.
4. LIVE VERIFICATION (owner rule 4 — nothing is done on unit tests alone).
   Re-run ONE Arm-A case: `RUDRA_BASELINE_API_KEY=placeholder \
   .venv/bin/python scripts/out/open193-ab/gen_and_run_v2.py pilot --arm A --modules 13`
   against https://a.taila2bfc0.ts.net/v1 (probe /v1/models first; Vaayu does not
   enforce the key, any non-empty placeholder works — never write a real key
   anywhere). GET EXPLICIT OWNER GO-AHEAD FIRST: it is ~70 min of real spend, and
   do NOT start VPN/Tailscale yourself.
   PASS = the harness's `[OPEN-201] compaction summary seconds by role` line
   shows the ~150 s small summaries GONE, the real compactions still firing
   (sawtooth_fired=True on the coder), and the task still DONE with a non-empty
   files_touched. Compare against the six records quoted above.

================================================================================
WHEN DONE
================================================================================
- Update TODO.md ON DISK (do NOT commit it): delete the OPEN-203 row, add a
  close note to "## Fix next" in the style of the OPEN-201/OPEN-192 blockquotes,
  and carry any corrected number into the OPEN-193-AB and OPEN-195 rows — both
  of those rows reason about compaction cost and this item changes it.
- If the trigger/keep story changes what CLAUDE.md §5a says about
  "Auto-summarization at 85% of the window", fix §5a too. It was already wrong
  once about this subsystem (it claimed the summary call was logged when it was
  not — that is lesson 4, and it is why OPEN-201 existed).
- Commit the CODE + TESTS (tracked). Keep scripts/out/open203/evidence/ — force-
  add if git ignores it.
- NO pull request, NO CI — the repo accepts neither; do not propose them.
  Commit/merge only; do not push unless asked.
