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
      OPEN-219  documented allow rule misses a shell-quoted interpreter path   pre-existing, red on this checkout
      OPEN-222  reviewer's pre-send ceiling can sit below its compaction trigger   OPEN-216 review; not on the Vaayu A/B, settle before merge
      OPEN-223  architect stage's one call hits the 1,500 planner cap, records nothing   7 of 8 A/B runs, both arms; ~13.5 min a run
      OPEN-224  reviewer misses wrong numbers in a units table (0 of 8 tries, 3 prompt rounds)   OPEN-216's reviewer; owner 2026-12-26: fix before merge; prompt fixes exhausted, owner to decide
      OPEN-225  the gate never installs the project (entry point, src/ layout)   pre-existing known limit; measured cost in the A/B
      OPEN-226  *.egg-info is not build output                                 minor
      OPEN-228  one parallel batch of guessed paths trips the 3-failure stop     pre-existing; 4 of 35 review replays ended with no verdict
      OPEN-229  a read deduped after compaction shed its answer, then halted   pre-existing; 2 of 20 review replays (rounds 2-3)
      OPEN-230  an agent's glob from the root lists .venv, one result fills the window   pre-existing; the same replay
      OPEN-215  build the `rudra audit` command CLAUDE.md names          design approved, plan next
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

### Filed 2026-12-23

| row | status | item | evidence |
|---|---|---|---|
| **OPEN-222** | PENDING (filed 2026-12-23 by OPEN-216's whole-branch review; not on the Vaayu A/B) | Raising the reviewer's output cap 800 → 4000 (OPEN-216, `llm/providers.py`) also lowers its hard pre-send ceiling, `max_seq_len − output_reserve`, where the reserve is the role's resolved cap. Below a ~26.7k advertised window the ceiling sits under the 0.85 compaction trigger, so a reviewer request between the two raises `PromptTooLong` with no compaction and prints "Review incomplete", at every ponytail level including `off`. The hole is structural (any role whose reserve exceeds 0.15 × window); this change makes the reviewer the first role to reach it at common sizes. | `subagents/build.py:235-248` (`_output_reserve_for` → `_resolve_max_output`), `middleware/summary_cutoff.py:170-199` (`_hard_ceiling`, `_enforce_ceiling`, called after compaction). Worked: `max_seq_len` 16384 and window 16384 → reviewer ceiling 12384, trigger 13926 (was 15584 at cap 800). Vaayu advertises `max_seq_len` 32768 (`scripts/evidence/d7-window-unitbox-20261220-231421/run0/meta.json`, `open208-control-20261218-082217/run1/meta.json`), so the A/B's reviewer ceiling is 28768 and unaffected. Stale docstring: `summary_cutoff.py:99-100` still says "reviewer 800". Fix options: let the trigger respect the ceiling (an OR-ed token clause), or keep the reserve apart from the cap. |
| **OPEN-223** | PENDING (filed 2026-12-26 by OPEN-216's live A/B; pre-existing, both arms) | The architect stage's only call hits the planner's 1,500-token output cap and records nothing. That happened in 7 of the 8 A/B runs, and each such call took 803–816 s. The stage is in effect skipped, so nothing it should settle (layout, boundaries, and OPEN-216's `ARCHITECT_RULES`) reaches breakdown, and each run pays about 13.5 minutes for it. | `llm/providers.py:238` (`"planner": 1500`). Evidence: `scripts/evidence/ponytail-ab-2026-12-23/README.md` §4, plus each run's `debug-slice.jsonl` (`model_call` role planner, `truncated: true`, `output_tokens: 1500`, and the `truncated` NOTICE). The `ai_text` logged for that call is 161 characters, and the record does not show what the other tokens were. Settle that first: it could be a cut-off tool call's arguments, or text the trace does not keep. Vaayu costs nothing per token (owner, 2026-12-23), so raising the planner cap is cheap to try, and a re-run measures it. |
| **OPEN-224** | PENDING (filed 2026-12-26 by OPEN-216's live A/B; this branch's reviewer; **owner 2026-12-26: fix before `open-216-ponytail` merges**) | The audit-style reviewer's verdict matched the code in only 1 of 5 runs. It said "Looks good" on two broken deliverables, and "Must fix" on two that install and run. The false Must-fix findings are install-time claims the reviewer cannot test, because it holds no shell; it lists the same thing under `Not checked:` itself. The prompt never says that a claim it could not check belongs under `Not checked:` and not in a finding. (All five followed the report format; a first version of this row said otherwise.) | `src/rudra/ponytail/__init__.py::REVIEWER_METHOD`. Evidence: `scripts/evidence/ponytail-ab-2026-12-23/README.md` §3 and the five `review.md` files. The review is advisory and gates nothing, so it cannot fail a run, but a false Must fix misleads the user. The owner ruled that it blocks the merge (2026-12-26). **Replayed 2026-12-26 (`scripts/evidence/open224-review-replay-2026-12-26/README.md`): two rounds of instruction changes took the reviewer from 3 of 10 right to 7 of 10 (2 wrong, 1 no verdict, which is OPEN-229), with no false Must fix on working code (0 of 12 since round 1, against 3 of 6) and the missing-module bug caught in every finished review of it. Still open: ultra-r0's wrong numbers (kilometre and kilogram scales inverted, kelvin offset sign flipped) have been passed as "Looks good" in every one of 6 tries, original instructions and both rounds alike. Round 2's two ultra-r0 reviews made 3 model calls and 527 and 636 output tokens each, the fewest of the round; neither put 1 kilometre through the formula, and one states the kelvin offset is correct without working it. Round 3 (2026-12-27) required a `Numbers:` line before `Verdict:`: one line per table entry, what 1 of it gives through the code's own formula, ✓ or ✗. It scored 5 of 10 (2 wrong; 3 no verdict, from OPEN-228 twice and OPEN-229) and missed ultra-r0 again, so 0 of 8 across all four instruction versions. Both ultra-r0 reviews wrote the line and got it wrong. One marked `1 mile → ... 0.000621371` ✓ and gave a false Must fix ("all temperature conversions give wrong results") whose fix would break the conversions that work. The other wrote `0 K → -273.15°C ... 273.15 ✓`. The wrong kilometre and kilogram entries are each used by a round-trip test, so "the ones no test uses first" pointed away from them. Round 3 was not kept (`round3.patch` in the evidence folder); round 2's wording stays. Rewording the prompt has run out on this model: what remains is the owner's decision, either catch a wrong table entry where Python can run it or accept the limit of an advisory reviewer.** |
| **OPEN-225** | PENDING (filed 2026-12-26 by OPEN-216's live A/B; pre-existing, a recorded known limit) | The gate never installs the project, so it never tries the package as installed. Two results: a `[project.scripts]` entry point that names a missing module passes the gate, and a `src/`-layout test suite that does not put `src/` on its path fails in a way no task can fix. | `testing/project_env.py:46-47` ("no editable install"): it installs only pytest and the declared deps (`:172-183`). Measured cost: `ia-ultra` shipped `unitbox = "unitbox.cli:main"` with no `unitbox/cli.py`, and the gate was green. `off-r0`'s t1 was BLOCKED twice on `ModuleNotFoundError: No module named 'unitbox'`, and three later tasks went DONE with `files_touched: []`, though its package installs and works (`scripts/evidence/ponytail-ab-2026-12-23/a1-checks.txt`). The docstring's own reason still has to be weighed: a flat-layout editable install fails on ordinary projects. |
| **OPEN-226** | PENDING (filed 2026-12-26; minor) | `is_build_output` does not prune `*.egg-info`, so pip's `src/<pkg>.egg-info/` lands in `files_touched` and in the harness's `project_lines`. It added 15 and 18 lines to two A/B runs' counts. | `verify/stubs.py:43-82` (`SKIP_DIRS`, `is_build_output`); `is_build_output('src/unitbox.egg-info/PKG-INFO')` returns `False` (checked 2026-12-26). The harness reads it at `scripts/measure_baseline.py:115-133`. Seen in `ultra-r0`'s ledger `files_touched` and in `ia-full`'s line count. |
| **OPEN-228** | PENDING (filed 2026-12-26 by OPEN-224's review replay; pre-existing, not this branch's) | The consecutive-failure stop counts every tool result in one parallel batch, so an agent whose FIRST batch guesses the project root is stopped before it has seen one answer. The review prompt names files by project-relative path; the reviewer prefixed them with an invented root in 2 of 15 replays and both ended with no verdict: `rv-new2-ia-full` read `/dev/stdin` and `/home/user/repos/unitbox/...` (6 calls, one batch), `rv-base-ia-ultra` read `/workspace/unitbox/...` (5 calls, one batch). Each stop came before the model had a turn to read the machine-path explanations, and each run's next text was "Let me find the actual project root" / "Let me find where the files actually are". | `subagents/runner.py:47` (`MAX_CONSECUTIVE_FAILURES = 3`) and the counter in `drain` (`elif _message_is_error(message): ... consecutive_failures += 1`, `runner.py:870-874`), which walks one batch's ToolMessages in a row; `loop/engine.py::_review_prompt` (`:1666`) lists `files_touched` as relative paths. Evidence: `~/rudra-ab/rv-new2-ia-full/` and `~/rudra-ab/rv-base-ia-ultra/` `.rudra/run/logs/debug-*.jsonl` (`machine-path` notices, then `guard`). Every agent stack shares this counter, so the fix is a decision about the guard (count a batch once?), not a reviewer prompt line. **Round 3 (2026-12-27) added two more, so 4 of 35 replays: `rv-new6-ultra-r2-run0` read `/dev/stdin/../<file>` five times in one batch (`debug-a845e0f8ae82.jsonl`), and `rv-new6-ia-full` read `/dev/stdin` and five `/workspace/...` paths in one batch (`debug-52d47c12a62d.jsonl`).** |
| **OPEN-229** | PENDING (filed 2026-12-27 by OPEN-224's round-2 replay; pre-existing, not this branch's) | After a compaction sheds a file read, re-reading that file is refused as a dedupe that says the earlier result "is still current -- use it", which it no longer is, and the third attempt halts the invocation. Replay `rv-new4-ia-ultra`: the reviewer read its five files (91.7 s), a summary call (300.4 s, `summary: true`) shed them, the model re-read all five, got five `Already read:` answers (827.1 s), re-sent the same five, and `MAX_REPEATED_CALLS` stopped it (970.0 s). Its review is `Let me re-read the files directly:` and `Review incomplete: 'read_file' on 'pyproject.toml' repeated 3x -- stopping`. Neither guard knows a compaction happened. | `middleware/repeat_guard.py:748` (dedupe on `_answered`), `:667-669` (the `Already read:` text, "That earlier result is still current -- use it"); `subagents/runner.py:48` (`MAX_REPEATED_CALLS = 3`), `:837` (read counts reset only on a non-read call, and a reviewer makes none), `:843` (the halt). Evidence: `~/rudra-ab/rv-new4-ia-ultra/.rudra/run/logs/debug-7e27c16579b1.jsonl` (`repeat-guard dedupe` NOTICEs ×10, then `guard`). Every stack carries both guards. OPEN-195 (BLOCKED) needs exactly this: the dedupe count after a lossy summary, measured in situ. **It happened again in round 3, so 2 of 20 replays in rounds 2 and 3. In `rv-new6-ia-ultra` (`debug-d211599fd7d4.jsonl`), OPEN-230's glob made the next turn 26,595 tokens, a 299.9 s summary call shed the reads, five re-reads got `Already read:` (838.2 s), and the halt came at 973.8 s.** |
| **OPEN-230** | PENDING (filed 2026-12-27 by OPEN-224's round-2 replay; pre-existing, not this branch's) | An agent's `glob` from the project root lists the project's `.venv`, and one such result is bigger than the reviewer's whole compaction trigger. Replay `rv-new4-ia-ultra`'s `glob **/*.py` returned 67,880 characters, 987 of its entries under `/.venv/`, for a project of 5 source files. The next turn's tail was 17,057 tokens against a 13,926-token trigger (`summary-cutoff` NOTICE), and the compaction that followed is OPEN-229's. Rudra's own listings skip `.venv` and the file tools do not. | `stacks/registry.py:87` (`ALL_SKIP_DIRS`, which holds `.venv`; the PROJECT FILES listing, `filesystem/tree.py:77`, and `project_files`, `verify/stubs.py:43`, both prune with it); `filesystem/rudra_state.py:92-105` (the file tools' backend filters `.rudra/` only); deepagents 0.7.4 `middleware/filesystem.py:1462-1470` (`glob` is in `TOOLS_EXCLUDED_FROM_EVICTION`) and `backends/utils.py:75` (`TOOL_RESULT_TOKEN_LIMIT = 20000`, ×4 = 80,000 chars, so 67,880 is not truncated). Evidence: the same debug log, `tool_result` for `glob`. Hiding `.venv` from the file tools would also hide it from a coder that needs to read an installed package: a decision, not a one-line fix. |
| **OPEN-219** | PENDING (filed 2026-12-23, pre-existing; not fixed by OPEN-216) | A documented `allow` rule stops matching Rudra's own type-check command when the path to Rudra's interpreter contains a shell-special character. This checkout's path has an apostrophe (`God's-Stack`). | Baseline `pytest` on `main` at `211bb95`, before any OPEN-216 change: `1 failed, 4489 passed, 2 skipped`. The failure is `tests/test_docs_permission_examples.py::test_with_a_venv_the_documented_rules_allow_the_tests_and_the_type_check` (`:102-111`). The test substitutes the raw `sys.executable` into the rule (`:104`), but the command under test is shell-quoted: `'/Users/…/God'"'"'s-Stack/Rudra/.venv/bin/python' -m mypy …`. So `execute:/Users/…/God's-Stack/…/python -m mypy*` does not match. It shows on any install path with a space or quote. The site that quotes the command is not yet located. The traceback also names `/Users/archishpatel/Documents/ai-ml/Rudra/tests/…` with `???` source; that directory does not exist, which suggests bytecode left over from before the repo moved. |
| **OPEN-215** | PENDING (design APPROVED 2026-12-23: name stays `rudra audit`; add a run id to each audit record) | `rudra audit` is named as a reader of `permissions.jsonl`, but the command does not exist. Design: `docs/superpowers/specs/2026-12-23-rudra-audit-command-design.md`. **Also:** `Documentation/06-troubleshooting.md:212` tells users to `grep '"decision":"deny"'`, but `json.dumps` writes `"decision": "deny"` with a space (`permissions/audit.py:77`). The grep matched 0 of 12 lines in the archived run `ab-v2-B-m13-run2`. Point that section at `rudra audit` when it ships. | `CLAUDE.md:747` reads "humans; `rudra audit`". `src/rudra/cli.py` registers no `audit` command (no match for "audit" in the file, 2026-12-23). History: the Step 7 docs planned it as "later `rudra audit`" (`4aacddc`, `f5af501`, `63637c4`, 2026-08-10); `1ff5f6f` (2026-10-14, "strip ledger history") dropped the word "later", so a planned command now reads as a shipped one. **Settle the name before building:** the ponytail design (`docs/superpowers/specs/2026-12-23-ponytail-default-behaviour-design.md`) brings a *code* audit into the review stage, so `rudra audit` reading permission decisions is ambiguous. Close by shipping the command and correcting `CLAUDE.md:747` to its real name. |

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
