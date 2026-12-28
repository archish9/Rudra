# OPEN-240 — laya skips whole Vaayu calls in `--auto` runs

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let laya remove whole Vaayu calls that a run does not need: the clarify stage, the final "is anything missing?" planner call, and the AGENTS.md summary. Each skip happens only when laya is confident, and the fallback is always today's path. Also record the training labels for these questions and for two existing ones, so OPEN-241 can train laya on them.

**Architecture:** Each skip is one new laya question and one gate function in `decide/gates.py`, called at the existing call site in `loop/engine.py` and `loop/parallel.py`. Each sits behind its own `[decide]` switch, shipped off, and writes a skip record, a NOTICE and a `usage.json` counter. Each records its label through the existing `decide/log.py::record_label` at the moment the outcome is knowable.

**Tech stack:** Python 3.12, `rudra.decide` (laya-mlx 0.8.1), the loop engine, the planner.

**Spec:** this document. It carries the design and the plan together, at the owner's direction (2026-12-24).

> **Update 2026-12-27:** OPEN-216 (`open-216-ponytail`) and OPEN-215 merged into `main` in `07489d6`, after OPEN-216's live A/B was recorded (`878914e`); both branches are deleted. The reviewer on `main` is OPEN-216's audit reviewer, so Task 6 no longer waits for a merge; D4 is still the owner's. Line numbers and measurements below were taken before that merge: re-check each one on `main`.

---

## 0. Read this first

- **Independent of OPEN-239** in code, except for one thing: Task 5's labels read the `task_id` key from OPEN-239 Task 1 (`context/dispatch.py::current_keys`). Land OPEN-239 Task 1 first, or give this project its own copy of that ContextVar module and reconcile when both land.
- **Branch:** from `main`, named `open-240-skip-vaayu-calls`. Not from `open-216-ponytail`, which rewrites the reviewer (OPEN-217, OPEN-218); that is why Task 6 waits for it.
- **Line numbers** are on `main` @ `211bb95`. Re-check each one before use (CLAUDE.md's first rule).
- **Expect few skips until OPEN-241 trains laya.** Today laya is zero-shot and rarely confident. This project builds the gates, the switches and the labels, and measures what a skip saves and risks with a forced arm (Task 7). The savings arrive when a trained laya starts acting.
- **Confirm the owner decisions in §5 before the task that needs each.**
- **Live runs are Vaayu only.** If Vaayu is down, wait.
- **Tests:** `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest -q`. Never `uv run pytest`; never a bare `uv sync` (both uninstall laya).

## 1. What we are doing, and why

On Vaayu, the cost of a run is mostly model calls, and most of a call's time is Vaayu writing output. Removing a whole call removes its input *and* its output, which is far more than trimming a prompt can save (OPEN-239 is worth up to ~2 minutes per run).

laya already has gates that remove a call when it is confident: clarify in interactive runs, the tester, and the planner re-consult after a block. But in the runs the owner actually does, `--auto` with small projects, those gates are never asked or have nothing to act on (§2). This project adds the gates that fit those runs, and the labels a trained laya needs.

## 2. Evidence (measured)

37 archived runs under `~/.local/state/rudra/runs/`, all on Vaayu, **all `--auto`** (`meta.json` `env.mode = "auto"`, `interactive: false`). They hold 59 tasks: 58 done, 1 pending, 0 blocked; 58 passed on the first attempt.

**Where Vaayu's time went.** These are 96,009 seconds of model time, from the `model_call` records:

| Role | Calls | Seconds | Share |
|---|---|---|---|
| planner | 241 | 48,359 | 50.4% |
| coder | 143 | 21,823 | 22.7% |
| tester | 93 | 18,310 | 19.1% |
| summariser (AGENTS.md) | 33 | 4,972 | 5.2% |
| reviewer | 51 | 2,545 | 2.7% |

**The planner's share, by stage.** Each `model_call` is attributed to the stage named in the preceding `prompt` record's system text (`## YOUR STAGE: ESTABLISH THE FACTS` / `DECIDE HOW IT WILL BE BUILT` / `BREAK IT INTO WORK`):

| Stage | Calls | Seconds | Per run | Output tokens | New input tokens |
|---|---|---|---|---|---|
| clarify | 78 | 19,186 | ~519 s | 28,840 | 235,883 |
| architect | 60 | 18,177 | ~491 s | 29,856 | 197,307 |
| breakdown (initial) | 54 | 5,562 | ~150 s | 7,635 | 111,616 |
| breakdown after coding began | 32 | 1,807 | ~49 s | 830 | 126,650 |
| unattributed (older logs) | 17 | 3,625 | | | |

**What the existing gates did.** From the `decision` records:

- **Clarify gate:** never asked. `skip_clarify` returns `False` before asking laya when the run is not interactive (`decide/gates.py:58`).
- **Tester skip (`needs_tests`):** 56 decisions, 0 skips. laya was confident 33 times, and every confident answer was "tests needed".
  - Tester invocations average ~880 s each (23 invocations, 20,296 s).
- **Recovery route (`failure_class`):** never asked; no task blocked.
- **Continuation nudges:** 0 in 117 subagent invocations.

**What the clarify stage does in `--auto`.** It still runs and does real work, from the `tool_call` records:

- It recorded **221 facts** across the runs. The sources: 152 `asked`, 30 `inferred`, 39 `detected`.
- Most common keys: `language` 17, `test_framework` 17, `test_cases` 17, `package_name` 15, `success_criteria` 13.
- It also made 93 `read_file` calls.
- The architect recorded 119 facts of its own: `layout`, `boundaries`, `error_handling`, `tests`, and others.
- 12 of 37 runs show clarify recording no fact. Older logs without `prompt` records can't be attributed to a stage, so treat that count as a ceiling.
- **The architect stage can record facts too.** It gets the interaction tools minus `ask_user` (`agent/planner_agent.py:745-751`). The breakdown stage cannot (`:736-743`).

**The final "anything missing?" call.** When the ledger empties, `work()` asks the breakdown stage once whether anything is missing (`loop/engine.py:2478`; parallel loop `loop/parallel.py:534`). The 32 breakdown calls made after coding began cost 1,807 s, and **none of them added a task** (0 `add_tasks` calls).

**The AGENTS.md summary** (`loop/engine.py:1876`, called at `:2570` and `loop/parallel.py:638`) is one model call per run that folds the Session Log into Architecture Notes. Its docstring says a failure "costs polish rather than the run": the deterministic Session Log entries are written either way. 33 calls, ~151 s each.

**The reviewer** (`loop/engine.py:1704`, called at `:2569` and `loop/parallel.py:637`) is advisory and gates nothing: 33 invocations, 2,548 s.

**Token costs on Vaayu** (rough, one call each, from run `ab-v2-B-m13-run2-ebeb2222/4b64666e055b`): ~0.54 s per output token, ~7.3 ms per uncached input token. Vaayu serves one request at a time (`meta.json` `batching.*.concurrency = 1`).

## 3. Gates

| | Skip | Gross cost removed (per run, archive average) | Risk when laya is wrong |
|---|---|---|---|
| G1 | The clarify stage in `--auto`, on a greenfield project | ~519 s gross. Net is lower: the architect must record the facts clarify would have, so some writing moves rather than disappears. Net somewhere between ~50 s (the input re-read alone) and ~520 s; Task 7 measures it | The coder works from fewer or worse facts |
| G2 | The final "anything missing?" breakdown call | ~49 s | Missing work is never planned; the run reports done with a gap. The reviewer still runs |
| G3 | The AGENTS.md Architecture Notes summary | ~134 s | The notes go stale for one run; the next run's summary folds everything in |
| G4 | The reviewer (decision D4) | ~69 s | No review for that run |

**Rules every gate follows** (the existing gates' rules, `decide/gates.py:1-20`, `:130-138`):

- laya can only remove a call. Never cause one.
- Unsure, unavailable or malformed means today's path.
- Act only when `should_act(d)` is true *and* the answer clears a margin in the skip direction (P ≥ 0.75, like `AMBIGUITY_MARGIN`, `gates.py:45`).
- **Before asking, check the state fits laya's budget** with `decide/catalog.py::fits_budget` (`:157-170`). If it does not fit, don't ask: take today's path. This closes OPEN-238's risk for these three gates. **Measured 2026-12-28 (OPEN-238):** `fits_budget`'s estimate let no clipped state through over 594 archived states, but it refused 56 that laya read in full, including 43 of 80 requests (`docs/superpowers/specs/2026-12-28-open-238-laya-clips-input/HOW-IT-WORKS.md` §6). Which guard to use is OPEN-257 (owner). G2's state is a request plus a task list and can be long.

### G1 — clarify in `--auto`

- **Question,** new in `decide/catalog.py`: `REQUEST_COMPLETE = {"request_complete": {"type": "noul", "instructions": "Does the request in `request` already say what to build, in which language, and how to check it works, so that no facts need working out before the design?"}}`.
  - **State:** `{"request": request}`.
- **Gate:** `skip_clarify_auto(engine, request, *, greenfield: bool, interactive: bool, enabled: bool) -> bool`.
  - True only when `enabled`, `not interactive`, `greenfield`, `fits_budget`, `should_act`, and `value >= 0.75`.
  - The existing `skip_clarify` (interactive runs) is unchanged.
- **Call site:** `loop/engine.py::plan` (`:2322-2349`), beside the existing `skip_clarify` call, with the same `asyncio.to_thread` offload.
  - If either gate says skip, clarify is skipped.
  - If the auto gate made the skip, the architect's initial consult receives `feedback=CLARIFY_SKIPPED_NOTE`.
- **`consult_planner` ignores `feedback` for an initial consult today:** `message = _STAGE_MESSAGES[stage].format(request=request)` (`agent/planner_agent.py:1562-1563`).
  - **Change:** for `reason == "initial"` with a non-empty `feedback`, append `"\n\n" + feedback.strip()` to the message.
  - With an empty `feedback`, the message must stay byte-identical (pinned in Task 2).
- **`CLARIFY_SKIPPED_NOTE`** (exact copy is the owner's, D1; proposed): "The facts stage did not run for this request. Before you design, record with record_fact each fact a coder needs that the request settles: the language, the package or module names, the test framework, and how success is checked. Record only what the request says or clearly implies."

### G2 — the final "anything missing?" call

- **Question:** `WORK_COMPLETE = {"work_complete": {"type": "noul", "instructions": "Every task in `done` is finished. Together, do they deliver everything the request in `request` asks for?"}}`.
  - **State:** `{"request": request, "done": "\n".join(f"- {t.description}" for t in done tasks)}`.
- **Gate:** `skip_final_consult(engine, request: str, done: Sequence[str], *, enabled: bool) -> bool`.
- **Call sites:** the `reason="ledger_empty"` consult only (`loop/engine.py:2478`, `loop/parallel.py:534`).
  - Never the `stale_failures` consult (`:2465-2472`) or `never_planned` (`:2499`). Those are about a red suite or an empty plan, not about coverage.

### G3 — the AGENTS.md summary

- **Question:** `ARCHITECTURE_CHANGED = {"architecture_changed": {"type": "noul", "instructions": "Did the finished tasks in `done` add or change the project's structure (new modules, packages, entry points or boundaries), rather than only fill in code inside the structure that already existed?"}}`.
  - **State:** `{"done": "\n".join(f"- {t.description} ({', '.join(t.files_touched)})" ...)}`.
- **Gate:** `skip_architecture_summary(engine, done: Sequence[str], *, notes_exist: bool, enabled: bool) -> bool`.
  - Skips only when `notes_exist` (the Architecture Notes section already has a body) and laya is confident the answer is **false** (P(true) ≤ 0.25).
  - A first run, with no notes yet, always summarises.
- **Call site:** inside `summarise_architecture` (`loop/engine.py:1876`), after the "something reached DONE" check and before the model is built. One gate covers both loops, because both call this function.

### G4 — the reviewer (only if the owner says yes, D4)

The design is deferred to Task 6, which waits for OPEN-216. OPEN-216 rewrites the reviewer as an audit with a saved report, and a skip decision should be labelled by that report's finding count.

## 4. Records, switches and labels

**Switches:** new `DecideConfig` fields (`config/schema.py:288`), all `False`:

- `skip_clarify_auto`
- `skip_final_consult`
- `skip_architecture_summary`
- `skip_review` (only if Task 6 is built)

**Measurement aid:** `force_skip: tuple[str, ...] = ()`. These are question ids for which the gate acts *as if laya were confident*, bypassing laya. It exists so Task 7 can price a skip while laya is still zero-shot. A forced skip is written to the skip record (`forced: true`) and to a NOTICE every time it fires. Decision D3.

**`meta.json`:** the `env` dict records the switches and `force_skip` (`state/archive.py:300`), following OPEN-205's rule that a flag changing what ran must be in the folder.

**Records** (CLAUDE.md §8a: `rudra.*` logger, written when it happens):

- **The skip record:** `CALL_SKIPPED_KIND = "vaayu_call_skipped"` with `{gate, question_id, forced, confidence, value}`. Written at the moment of the skip, plus `trace.notice(..., name=gate)`.
  - Precedent: the clarify-gate NOTICE at `loop/engine.py:2337-2343`.
- **`usage.json` `run` block counters:** `stages_skipped`, `consults_skipped`, `summaries_skipped`, `reviews_skipped`.

**Labels:** `decide/log.py::record_label` (`:49`, `kind = "decision_label"`). It takes `question_id`, `stage`, `features` (scalars only) and `label`. It must never carry raw request or task text; OPEN-241's exporter rebuilds the state text from the ledger and the `prompt` records.

| Question | When the outcome is knowable | `features` | `label` |
|---|---|---|---|
| `request_complete` | run end, beside `_record_clarify_label` (`agent/main_agent.py:282`) | `skipped`, `forced`, `clarify_facts_n`, `architect_facts_n`, `tasks_n`, `attempts_total`, `run_converged` | `None`, `pending=True`: the gold comes from OPEN-241's teacher labelling. No archive field says whether a request was complete. |
| `work_complete` | after a final consult that ran | `done_n`, `tasks_added` | `tasks_added == 0` |
| `architecture_changed` | after a summary that ran | `notes_chars_before`, `notes_chars_after`, `similarity` (`difflib.SequenceMatcher(None, before, after).ratio()`) | `similarity < 0.9` (proposed cut; keep the raw ratio so OPEN-241 can re-cut it) |
| `needs_tests` (existing gate) | task end, in `run_task` (`loop/engine.py:1072`) | `tester_ran`, `tests_in_gate` (the gate made a test judgement, i.e. `not tests_produced_no_judgement(report)`), `code_files_touched_n`, `doc_only` (every touched file is `.md`/`.txt`/`.rst` or under `docs/`) | `not doc_only` (a proxy; the raw features let OPEN-241 re-derive it). `LABEL-SOURCES.md` §#3 asked for exactly these signals. |
| `failure_class` (existing gate) | when a blocked task's recovery resolves (its `unblocks` task finishes and the blocked task is retried) or at run end, whichever first | `recovery` (`rerun_gate` / `add_dep_task` / `reconsult`), `converged`, `missing_packages_n` | `converged` (`LABEL-SOURCES.md` §#1) |

Each label row also carries `task_id` when known (OPEN-239 Task 1 keys).

## 5. Owner decisions — confirm before the task that needs each

| | Decision | Recommended | Needed before |
|---|---|---|---|
| D1 | When clarify is skipped in `--auto`: (a) the architect is told to record the base facts (`CLARIFY_SKIPPED_NOTE`, wording yours); (b) no facts at all | **(a).** The coder's facts block and the single-file decomposition guard (`loop/decomposition.py`, reads fact values) depend on facts | Task 2 |
| D2 | Allow G2 at all. In 37 runs that call never added a task, but it is the last check that the plan covered the request | **Yes, behind its switch** | Task 3 |
| D3 | Add `[decide] force_skip` as a measurement aid | **Yes.** Without it, no skip can be priced until OPEN-241 | Task 1 |
| D4 | Build G4 (skip the reviewer) | **Not until OPEN-216 lands;** then decide with the audit report in hand | Task 6 |
| D5 | Switch defaults after Task 7 | **Each stays `false` until its forced arm shows no quality loss and its zero-shot arm shows no wrong skip** | after Task 7 |

## Global Constraints

- With every new switch `false` and `force_skip` empty, a run makes exactly the calls it makes today, and every prompt is byte-identical.
- A gate never causes a call; unsure, unavailable, malformed or over-budget means today's path.
- G1 applies only when the run is non-interactive and the project is greenfield. The interactive gate `skip_clarify` is unchanged.
- No raw request, task or prompt text in any `decision` or `decision_label` record (`decide/log.py:4-5`, `:58-59`).
- Bookkeeping never ends a run: every recorder swallows its own failure (CLAUDE.md §8a).
- Both loops: every gate is wired in `loop/engine.py` *and* `loop/parallel.py`, or the parallel path is shown to share the function.
- ruff check and format clean; the pytest count never goes down.

## Review Focus

1. **An interactive run.** None of G1–G3 changes anything there except through its own switch. G1 never fires when `interactive` is true.
2. **A brownfield project.** G1 never fires, because clarify also surveys existing code there (`gates.py:60-62` states the same rule for the existing gate).
3. **A long request or a long task list.** `fits_budget` refuses, the gate returns False, the call happens, and the decision is not asked (no `decision` record).
4. **`force_skip` names an unknown id.** Config load fails with the nearest valid name, as every unknown key does (CLAUDE.md §6). A forced skip is always visible as a NOTICE and in `meta.json`.
5. **Cancel (Ctrl-C) mid-run.** The run-end label writer for `request_complete` still never raises. A cancelled run writes no `work_complete` or `architecture_changed` row, because the summary and review are skipped on cancel (`loop/engine.py:2567-2570`).

---

## Task 1: Switches, `force_skip`, the skip record, counters

**Files:**
- Modify:
  - `src/rudra/config/schema.py` (`DecideConfig`, `:288`; the `decide` defaults dict at `:455`), the config template, `tests/decide/test_config.py`
  - `src/rudra/state/archive.py` (env dict)
  - `src/rudra/context/usage.py` (four `run` counters)
- Create: `src/rudra/decide/skips.py` (`CALL_SKIPPED_KIND`, `def record_skip(*, gate: str, question_id: str, forced: bool, decision: Decision | None, trace: Any, usage: Any) -> None`, `def is_forced(cfg, question_id: str) -> bool`)
- Test: `tests/decide/test_skips.py`

- [ ] **Step 1: Write failing tests.**
  - `test_switches_default_off`
  - `test_force_skip_unknown_id_is_rejected_at_load`: the valid ids are `request_complete`, `work_complete`, `architecture_changed`, plus `review_worthwhile` if Task 6 is built.
  - `test_record_skip_writes_record_notice_and_counter`
  - `test_record_skip_never_raises`: a broken `trace` and `usage` still return None.
  - `test_meta_env_records_skip_switches`
- [ ] **Step 2: They fail. Step 3: Implement. Step 4: Pass; full suite.**
- [ ] **Step 5: Commit.** Message: `feat(decide): skip switches, force_skip and the skip record (OPEN-240)`.

## Task 2: G1 — skip clarify in `--auto`

**Files:**
- Modify:
  - `src/rudra/decide/catalog.py` (`REQUEST_COMPLETE`)
  - `src/rudra/decide/gates.py` (`skip_clarify_auto`, `REQUEST_COMPLETE_MIN = 0.75`)
  - `src/rudra/loop/engine.py::plan` (`:2322-2349`)
  - `src/rudra/agent/planner_agent.py::consult_planner` (`:1562-1563`, initial feedback)
  - `src/rudra/agent/planner_agent.py` (`CLARIFY_SKIPPED_NOTE`, wording per D1)
  - `src/rudra/agent/main_agent.py` (the `request_complete` label at run end, beside `_record_clarify_label`, `:282`)
- Test: `tests/decide/test_gate_clarify_auto.py`, `tests/decide/test_clarify_auto_wiring.py`, `tests/agent/test_initial_feedback.py`

**Interfaces:**
- Consumes: `record_skip`, `is_forced` (Task 1).
- Produces:
  - `skip_clarify_auto(engine, request: str, *, greenfield: bool, interactive: bool, enabled: bool, forced: bool = False) -> bool`
  - `CLARIFY_SKIPPED_NOTE: str`

- [ ] **Step 1: Write failing tests,** using the fake-engine pattern in `tests/decide/test_gate_clarify.py`:
  - `test_confident_complete_skips_in_auto`
  - `test_never_skips_when_interactive`
  - `test_never_skips_brownfield`
  - `test_switch_off_never_asks_laya`: the fake engine records zero calls.
  - `test_over_budget_request_is_not_asked`
  - `test_abstain_runs_clarify`
  - `test_forced_skips_without_asking_laya`
  - `test_architect_gets_the_note_only_when_auto_skipped`: drive `plan()` with a recording planner callback, following `tests/decide/test_clarify_wiring.py`.
  - `test_initial_message_unchanged_without_feedback`: byte equality with `_STAGE_MESSAGES[stage].format(request=...)`.
  - `test_request_complete_label_written_at_run_end` (features only, `pending=True`, no request text)
- [ ] **Step 2: They fail. Step 3: Implement. Step 4: Pass; full suite.**
- [ ] **Step 5: Commit.** Message: `feat(decide): laya may skip the clarify stage in --auto runs (OPEN-240)`.

## Task 3: G2 — skip the final "anything missing?" consult

**Files:**
- Modify:
  - `src/rudra/decide/catalog.py` (`WORK_COMPLETE`)
  - `src/rudra/decide/gates.py` (`skip_final_consult`)
  - `src/rudra/loop/engine.py` (`:2478`)
  - `src/rudra/loop/parallel.py` (`:534`)
- Test: `tests/decide/test_gate_work_complete.py`, `tests/loop/test_final_consult_gate.py`

**Interfaces:**
- Produces: `skip_final_consult(engine, request: str, done: Sequence[str], *, enabled: bool, forced: bool = False) -> bool`.

- [ ] **Step 1: Write failing tests.**
  - `test_confident_complete_skips_consult`
  - `test_abstain_consults`
  - `test_over_budget_consults`
  - `test_stale_failures_and_never_planned_are_never_skipped`
  - `test_parallel_loop_uses_the_same_gate`
  - `test_work_complete_label_counts_tasks_added`: a consult that adds 1 task writes `label False`, `tasks_added 1`.
- [ ] **Step 2: They fail. Step 3: Implement. Step 4: Pass; full suite.**
- [ ] **Step 5: Commit.** Message: `feat(decide): laya may skip the final coverage consult (OPEN-240)`.

## Task 4: G3 — skip the AGENTS.md summary when nothing structural changed

**Files:**
- Modify:
  - `src/rudra/decide/catalog.py` (`ARCHITECTURE_CHANGED`)
  - `src/rudra/decide/gates.py` (`skip_architecture_summary`)
  - `src/rudra/loop/engine.py::summarise_architecture` (`:1876`), using `context/agents_md.py::section_body` to read the existing Architecture Notes
- Test: `tests/decide/test_gate_architecture.py`, `tests/test_agents_md_updates.py` (extend)

**Interfaces:**
- Produces: `skip_architecture_summary(engine, done: Sequence[str], *, notes_exist: bool, enabled: bool, forced: bool = False) -> bool`.

- [ ] **Step 1: Write failing tests.**
  - `test_confident_unchanged_skips_the_model_call`: the `_model` seam (`engine.py`, `context._model`) records zero calls, and the Session Log entries are still on disk.
  - `test_first_run_always_summarises`
  - `test_confident_changed_summarises`
  - `test_architecture_label_uses_similarity` (a ratio below 0.9 gives `label True`, and the raw ratio is recorded)
  - `test_skip_writes_record_and_notice`
- [ ] **Step 2: They fail. Step 3: Implement. Step 4: Pass; full suite.**
- [ ] **Step 5: Commit.** Message: `feat(decide): laya may skip the AGENTS.md summary when nothing structural changed (OPEN-240)`.

## Task 5: Outcome labels for the two existing gates

**Files:**
- Modify:
  - `src/rudra/loop/engine.py::run_task` (`needs_tests` label at task end)
  - `src/rudra/loop/engine.py::recover_or_consult` (`:1550`), plus the run end (`failure_class` pending at block time, resolved later)
  - `src/rudra/loop/parallel.py` (same sites)
- Test: `tests/decide/test_label_rows.py`

- [ ] **Step 1: Write failing tests.**
  - `test_needs_tests_label_doc_only_task_is_false` (a task touching only `README.md`)
  - `test_needs_tests_label_code_task_is_true`
  - `test_needs_tests_label_carries_tester_ran_and_tests_in_gate`
  - `test_failure_class_pending_row_at_block`
  - `test_failure_class_resolved_row_when_unblocked_task_passes`
  - `test_no_label_row_contains_task_text`: scan every emitted row's values for the task description string.
- [ ] **Step 2: They fail. Step 3: Implement. Step 4: Pass; full suite.**
- [ ] **Step 5: Commit.** Message: `feat(decide): outcome labels for needs_tests and failure_class (OPEN-240)`.

## Task 6: G4 — skip the reviewer (only if D4 is yes; after OPEN-216 merges)

- [ ] **Step 1: Read the merged reviewer** (`loop/engine.py::review_once` and OPEN-216's audit report). Find where its finding count is available.
- [ ] **Step 2: Bring the owner a one-paragraph design** before writing code. It covers the question `review_worthwhile` (noul), its state (the touched files and task descriptions), the skip rule (confident *false* only), the label (findings count > 0), and the `[decide] skip_review` switch. Then follow the pattern of Tasks 2–4.

## Task 7: Live measurement on Vaayu

Three arms, each `--repeat 3`, on the baseline seed project, with `.rudra/config.toml` set the way a user would. Add a `RUDRA_BASELINE_DECIDE_SKIPS` knob to `scripts/measure_baseline.py`, copying `stable_prompt_head_arm`'s rules: unset reads the shipped defaults, and an unknown spelling raises. It sets the four switches and `force_skip`.

| Arm | Switches | `force_skip` | Answers |
|---|---|---|---|
| off | all false | none | today's baseline |
| zero-shot | all true | none | how often a zero-shot laya acts, and whether any act was wrong |
| forced | all true | all three ids | what each skip saves and what it costs in quality |

Read every run's full debug log, `usage.json`, `ledger.json` and `facts.json`:

- **Per gate:** `vaayu_call_skipped` count, and `decision` records with `value` and `confidence` for the three new questions.
- **Time:** planner seconds by stage (the stage-attribution method in §2), `roles.summariser.seconds`, `run.wall_seconds`.
- **Quality:**
  - G1: facts recorded (count and keys) against the off arm, task count, `attempts`, task outcomes, `files_touched_empty_on_done`.
  - G2: whether the deliverable covers the request, by reading the reviewer's output.
  - G3: Architecture Notes text, before and after.

Record the numbers in `TODO.md`'s OPEN-240 row, then ask the owner for D5.

## Not in scope

- Training laya, and choosing per-question thresholds from measured accuracy. That is OPEN-241, which consumes this project's labels.
- Trimming prompts: OPEN-239.
- The interactive clarify gate's threshold or question; unchanged.

## Closing the row

Delete OPEN-240 from `TODO.md` in the same commit as the last change, once Task 7's numbers are recorded and the owner has decided D5. Update the *Fix next* queue in the same edit.
