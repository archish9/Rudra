# OPEN-241 — train laya on Rudra's run history, outside Rudra

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fine-tune laya on labelled examples built from Rudra's run archive, so that it is confident where it is right and Rudra's gates act. Ship the result to Rudra as a local laya-mlx checkpoint, with per-question act thresholds chosen from measured accuracy.

**Architecture:**

- **Inside Rudra (one small branch):**
  - a dataset exporter, which must use Rudra's exact question wording
  - a `[decide] thresholds` table
  - the laya model's identity in `meta.json`
- **Outside Rudra (a separate training workspace):**
  - the archive snapshot
  - extra data: corpus runs, teacher labels, hand-written rows
  - upstream laya's PyTorch fine-tune on Apple Silicon (MPS)
  - evaluation, and conversion to laya-mlx
- **The handover:** Rudra loads the result through the existing `[decide] mlx_repo` setting.

**Tech stack:**

- **Upstream laya** (PyTorch) for training: `laya.train.finetune`, `TrainConfig`, the RLCD loss.
- **laya-mlx 0.8.1** for inference.
- **Data:** the Rudra archive, plus the HF dataset `LocalLLaMA/typed-decisions`.

**Spec:** this document, design and plan together, at the owner's direction (2026-12-24: "for train laya it must say how to create dataset from run archive and how to fine-tune/train laya").

---

## 0. Read this first

- **Training happens outside Rudra.** The owner decided this on 2026-12-24: "i have to move out side of rudra".
  - **Never install torch or upstream `laya` into Rudra's `.venv`.** Rudra pins core torch-free (`tests/decide/test_no_torch_in_core.py`). `laya-mlx` pins `numpy<2`, and `laya[onnx]` pulls torch (CLAUDE.md §3 `decide/`).
  - Use the separate workspace in Task 2.
- **Rudra-side work** (Tasks 3 and 9) is one branch from `main`: `open-241-laya-dataset-and-thresholds`.
- **What can start now, and what waits.**
  - Tasks 1, 2, 3 (for the questions that already have labels) and 5 can start at once.
  - The questions OPEN-239 and OPEN-240 add join the dataset only after those projects land their label records:
    - OPEN-239 Task 1: `task_id` and `invocation` keys; `skills_read` and `mcp_called`.
    - OPEN-240 Tasks 2–5: `decision_label` rows.
- **Upstream facts in §3 were read on 2026-12-24 from the upstream repository and docs** by a fetch of the pages listed there. Several are marked **inferred** or **unverified**. Task 2 confirms them by reading upstream's source at the pinned version, before any data is written in that shape.
- **Line numbers** are on Rudra `main` @ `211bb95`. Re-check each one before use.
- **Live runs are Vaayu only.** If Vaayu is down, wait.
- **Rudra tests:** `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest -q`. Never `uv run pytest`; never a bare `uv sync`.

## 1. What we are doing, and why

**laya almost never acts today.** Across the 37 archived Vaayu runs:

| Question | Decisions | Abstained | Acted |
|---|---|---|---|
| `complexity` | 56 | 54 | 0 |
| `needs_tests` | 56 | 23 | 0 (every confident answer said "tests needed") |
| `domain` | 56 | 7 | 49, though nothing in Rudra reads the answer (`loop/engine.py` uses only `skip_tests` and `extra_attempts`) |
| `failure_class`, `needs_clarification`, `mcp_tool`, `skills_topk` | never asked | | |

Zero-shot confidence on the pick questions is far below the act bar: 0.09–0.13 for skills, ~0.025 for MCP (`docs/superpowers/plans/2026-11-19-laya-decision-integration/07a-mcp-skill-preselect-amendment.md:91-95`).

Every gate in OPEN-239 and OPEN-240 removes Vaayu work only when laya acts. A laya that abstains leaves all the Vaayu time on the table. A laya that acts wrongly removes work that was needed. Training is how to get confident *and* right.

**Calibration is not training.** `rudra decide fit` (`decide/fit.py`) fits temperatures and abstention thresholds (`:268-270`). Temperature scaling changes how sure laya says it is, never which option it ranks first. It covers only `complexity` and `domain` (`:44`), and it cannot run on this Mac because it needs torch (`:341-347`; no calibration folder exists).

Fine-tuning changes the weights, and so what laya picks. laya-mlx cannot train: its README says "CUDA, ONNX, PyTorch backend controls, the vegaml engine and training are out of scope. RLCD training and fine-tuning stay upstream." So training is done with upstream PyTorch laya, and laya-mlx loads the result.

## 2. The data we have, honestly

The archive is `$XDG_STATE_HOME/rudra/runs/<project>/<run>/` (`~/.local/state/rudra/runs/` here). Each run holds `ledger.json`, `facts.json`, `meta.json`, `usage.json`, `debug-<id>.jsonl` and `transcript.jsonl`.

**It deletes old runs:** it keeps the newest 20 runs per project and at most 2 GiB per project (`state/archive.py:90`, `:95`, `prune_runs` `:163-199`). The 2026-11-19 audit counted 63 runs and 288 tasks (`LABEL-SOURCES.md`). On 2026-12-24 the archive held **37 runs and 59 tasks**. Data is being lost; Task 1 stops that.

**Today's contents** (counted 2026-12-24):

- 37 runs, all on Vaayu, all `--auto`
- 59 tasks: 58 done, 1 pending, 0 blocked; 58 done on the first attempt
- 61 coder and 23 tester invocations (`subagent_done`)
- 34 `decision_label` rows, all `needs_clarification`

The upstream typed-decisions notebook fine-tunes on "1,200 training cases (6,000 typed decisions)". **The archive alone is about 1–2% of that.** More data is Task 4, and it is the real work of this project.

**Per-question sources.**

| Question (Rudra catalog) | Asked at | State laya sees | Gold label from | Rows today |
|---|---|---|---|---|
| `complexity` (score, 3 levels) | `run_task` triage (`loop/engine.py:1169`) | `{"task": task.description}` | `decide/fit.py::_complexity_level` (status, attempts, seconds) | 58 finished tasks |
| `domain` (choice over stack profiles + `other`) | same | same | `decide/fit.py::_domain_label` (the first stack-ish fact) | tasks in runs with a stack fact |
| `needs_tests` (noul) | same | same | OPEN-240 Task 5 label rows; before that, a proxy: not every touched file is docs | 0 label rows; 47 tasks have `files_touched` |
| `failure_class` (choice, 4) | `recover_or_consult` (`loop/engine.py:1550`) | `{"gate_output": <masked blocker>}` | OPEN-240 Task 5 (`converged`); for `missing_dependency`, also `loop/dependencies.py::missing_packages` deterministically | 0 (no blocked task) |
| `needs_clarification` (noul) | `plan()` (interactive only) | the request | `decision_label` rows (the `asked` proxy, `decide/gates.py::clarify_label_row`) | 34, all from `--auto` runs |
| `mcp_tool` (choice) | dispatch (`subagents/runner.py:662`) | `{"task": <dispatch prompt>}` | `subagent_done.mcp_called` (OPEN-239 Task 1) | 1 invocation used MCP |
| `skills_topk` (choice) | dispatch | same | `subagent_done.skills_read` (OPEN-239 Task 1) | 0 positives (no coder/tester read a skill) |
| `needs_tool:<name>` (noul per tool; OPEN-239) | dispatch | same | the `subagent_done.tools` histogram: true if the tool was called | 84 invocations |
| `request_complete`, `work_complete`, `architecture_changed` (noul; OPEN-240) | `plan()`, the final consult, the summary | see OPEN-240 §3 | OPEN-240 label rows; `request_complete` needs teacher labels (Task 4) | 0 |

**Joining state to label.** Old runs have no shared key between the `prompt` record (which holds the state text) and `subagent_done` (which holds the label). The exporter pairs them by order within a run:

- Pair the first `prompt` record of an invocation with the next `subagent_done` of the same role.
- Refuse a pair when two invocations of one role overlap (the parallel loop).
- Runs from after OPEN-239 Task 1 join on `invocation` exactly.

**Class balance.** Several questions have only one class in the archive:

- `work_complete`: the final consult never added a task.
- `needs_tests`: every confident answer was "needed".
- `skills_topk`: no reads.

A model trained on one class learns to always say it. That would make a skip gate fire on every run. Task 4's hand-written and teacher rows exist to supply the missing class.

## 3. The upstream recipe (read 2026-12-24; Task 2 confirms)

Sources:

- https://github.com/NandhaKishorM/laya (README)
- `notebooks/laya_finetune_typed_decisions_mps.py`
- `notebooks/laya_finetune_typed_decisions_2xT4_kaggle.ipynb`
- `docs/finetune_browser_agent.md`
- the v0.5.2 release page
- laya-mlx's `docs/USAGE.md` and `docs/UPSTREAM.md` (https://github.com/mizorewww/laya-mlx)

**Training on Apple Silicon.**

- The README offers "a standalone training script for Apple Silicon MacBooks (PyTorch MPS with CPU fallback)".
- It also says: "For Apple Silicon (e.g. 16 GB MacBook), fine-tuning runs locally with unified memory".
- README command: `python notebooks/laya_finetune_typed_decisions_mps.py --micro-batch 1 --grad-accum 32`.
- **Script arguments, with defaults:**
  - positional `model_dir` and `output_dir`, or `--model-dir` and `--output-dir`
  - `--items` `./train_items.pt`
  - `--model-id` `convaiinnovations/laya`
  - `--epochs` 4, `--micro-batch` 2, `--grad-accum` 16
  - `--calib-max` 400
  - `--device auto|mps|cpu`
  - `--force-preprocess`, `--no-checkpointing`
- Default directories: `./laya_base` and `./laya_finetuned_typed_decisions`.

**The API the script calls.** `from laya.train import TrainConfig, finetune`, then `finetune(data=str(rows_path), model_dir=..., output_dir=..., config=config, device=...)`.

- Its `TrainConfig` sets: `epochs`, `micro_batch`, `grad_accum`, `calib_max`, `calib_seed=20260922`, `seed=42`, `max_len=1024`, `head_max_len=256`, `gradient_checkpointing`, `amp=False`.
- `python -m laya.train` is not documented.

**Data format.** One JSON object per line: `{"state": ..., "questions": ..., "gold": ...}`.

- The script reads the HF dataset `LocalLLaMA/typed-decisions` (config `"all"`). It json-decodes the `state`, `questions` and `gold` columns and writes them to `<items>.rows.jsonl`.
- `questions` uses the inference schema Rudra's catalog already uses: `type`, `instructions`, `criteria`.
- **`gold` is not documented. Inferred** from the notebook's evaluation code:
  - choice: `{"label": <option>}`, optionally `"probabilities"`
  - noul: `{"label": "true"|"false"}`
  - score: `{"label": <int level>}`, or `"score"`
- **Task 2 must confirm this against `laya/train.py`.**

**Objective.** "RLCD policy gradient over noisy logits + full soft cross-entropy guidance (`laya.train.rlcd_loss`)". Both scripts always use it; no supervised-only switch is shown.

- All parameters train. In the notebook, encoder LR is `2.5e-5` and head LR is `1.0e-4`. No freezing or LoRA is documented.
- **Starting point:** the released `convaiinnovations/laya` (fine-tuning, not from scratch).

**Calibration is part of the run.** A held-out calibration split (`calib_max=400`, `calib_frac=0.1`) fits one temperature per question type. The script then drops `temperature_by_options` from the exported config, because "otherwise those old bucket values take precedence at inference and silently mask the new fit". At load, temperatures are clamped to `[0.5, 5.0]`.

**Output.** `rl_agent_config.json` in the output directory, plus `checkpoint_latest/`. The input directory holds `model.safetensors`, `encoder/`, `tokenizer/` and `rl_agent_config.json`. **Whether the output uses the same file names is unverified** (Task 2).

**Time.** The sources conflict:

- README: "roughly 4-5 hours for 4 epochs over ~30k questions" on 2×T4.
- Notebook: "~4 to 6 minutes total".
- `docs/finetune_browser_agent.md`: "~2 h for 421M" for 4 epochs on one 16 GB RTX 4070 Ti SUPER.

Nothing is documented for this Mac; Task 6 records it.

**laya-mlx side.**

- Load: `laya.load("./models/laya", dtype="float32", batch_size=32)`. Rudra calls `laya_mlx.load(repo)` (`decide/backends.py:92-96`), and `load` takes `model_id_or_path` (`laya_mlx/agent.py:433-434`).
- Convert: `laya-mlx convert --model convaiinnovations/laya --dtype float16 --output models/laya-mlx-fp16`. Conversion "renames parameters and casts dtype only; it does not quantize or retrain", and "never overwrites an existing directory". Its code is `laya_mlx/convert.py:14-50`: it loads an upstream checkpoint through `Agent` and writes MLX names.
- **Whether a locally fine-tuned directory loads or converts is not documented** (Task 8 checks).
- laya-mlx reads `max_len` and `head_max_len` from the checkpoint's `rl_agent_config.json` (`laya_mlx/agent.py:230-233`). So a checkpoint trained at 1024/256 would give Rudra's questions more room, which is OPEN-238's problem.

**The base checkpoint** is the cached snapshot `ed6524f5ce8961e6b8dbd25004fa9b8ac8e80ec5` under `~/.cache/huggingface/hub/models--convaiinnovations--laya/`. Its `rl_agent_config.json`:

- encoder `answerdotai/ModernBERT-large`, `head_layers` 2
- `max_len` 512, `head_max_len` 192, `max_prefixes` 6
- `temperature` `[1.637, 1.251, 1.983]` plus six `temperature_by_options` buckets
- `training`: 7,313 updates, 1 epoch, 1.96 h, `fine_tuned_from_checkpoint: true`

**Versions conflict.** laya-mlx 0.8.1's package metadata says it follows upstream **v0.5.2**. laya-mlx's `docs/UPSTREAM.md` on `main` says **v0.6.0**, commit `a3f64e75e727179cb1ea330ccc73d1ce7325c174`. Task 2 settles which upstream version to train with.

**License.** The README says "Apache 2.0". The weights' license was not read; check the HF model card before sharing a fine-tune.

## 4. Approaches considered

| | Approach | Trade-off |
|---|---|---|
| A | Calibration only (temperatures on archive labels) | Cheap, but changes confidence, not choices; it cannot make laya right where it is wrong |
| **B (this plan)** | Full fine-tune with upstream's recipe from the released checkpoint, on Rudra rows mixed with upstream typed-decisions rows | Changes what laya picks; keeps its general skill through the mix; costs data work and a few hours of training |
| C | Train a new model from scratch | Not documented upstream; far more data than exists; rejected |

## 5. Owner decisions — confirm before the task that needs each

| | Decision | Recommended | Before |
|---|---|---|---|
| D1 | Where the training workspace and the data store live | `~/Documents/ai-ml/God's-Stack/laya-train/` (beside Rudra and Vaayu), with data under `laya-train/data/`. **Owner, 2026-12-30: as recommended.** | Task 1 |
| D2 | How much Vaayu time to spend making data (corpus runs and teacher labels) | Start with ~20 corpus runs (~15 h at the archive's median 44 min) and ≤ 1,000 teacher labels (~5–8 h); look at the first eval before more | Task 4 |
| D3 | Rudra rows : upstream typed-decisions rows in the training mix | 1:1 by count to start; Task 7 compares one alternative | Task 6 |
| D4 | Sequence length for the first fine-tune | 512/192 (as the current checkpoint) first; 1024/256 as a second experiment | Task 6 |
| D5 | The bar a checkpoint must clear before Rudra uses it | On the held-out split, for every question whose gate *removes* work: accuracy ≥ 0.90 among the cases Rudra would act on, and no unsafe wrong act. No question worse than the base. General skill (upstream test split) down ≤ 2 points | Task 7 |
| D6 | May Vaayu label examples (teacher labels), and for which questions | Yes, for questions with no outcome label (`request_complete`, and the rare classes of `work_complete` and `needs_tests`). Never as the only test labels for a question | Task 4 |

## Global Constraints

- No torch and no upstream `laya` in Rudra's `.venv`. Training runs in the workspace's own venv.
- The dataset uses Rudra's exact question text: the exporter imports `rudra.decide.catalog` rather than copying strings.
- Split by **run**, never by row, so no run feeds both train and test. Hand and teacher rows never form a question's only test labels.
- No secret in any dataset file. States come from task descriptions, requests, dispatch prompts and gate output; the exporter drops any row whose state matches `api_key` or the key patterns `trace/redact.py` uses.
- Every dataset file and checkpoint gets a manifest: source run ids, row counts per question and label source, the exporter's git commit, and the base checkpoint revision.
- Live runs: Vaayu only.
- Rudra-side code: ruff clean, pytest count never goes down, CLAUDE.md §8a for any new record.

## Review Focus

1. **One-class questions.** A question whose training rows are all one class is reported, and excluded from training until it has both classes, rather than trained into an always-yes.
2. **Over-budget states.** A row whose question head plus state would be clipped by laya (512 tokens at 512/192) is flagged with its dropped-token count. It is never silently trained on or evaluated on.
3. **Leakage across the split.** Two tasks from the same run never land on both sides; corpus runs of the same seed request stay on one side.
4. **A checkpoint that loads but answers differently in laya-mlx.** The parity check (Task 8) catches it before Rudra points at it.
5. **A stale calibration.** Rudra must not apply an old `rudra decide fit` calibration to the new checkpoint. `decide/engine.py::load_matching_calibration` (`:34-63`) ignores a calibration whose `model_id` differs; Task 8 confirms the new `mlx_repo` path makes it differ.

---

## Task 1: Stop losing data — snapshot the archive

> **Done 2026-12-30.** First snapshot: 83 runs, 218 tasks, in `laya-train/data/runs/` (`SNAPSHOTS.md`). Step 4 is CLAUDE.md §2 rule 8: the copy is repeated after every Rudra + Vaayu run. No launchd job.

- [ ] **Step 1: Create the data store** per D1.
- [ ] **Step 2: Copy without ever deleting:**
  `rsync -a ~/.local/state/rudra/runs/ "<laya-train>/data/runs/"`.
  - No `--delete`. Runs the archive later prunes stay in the store.
  - Each run directory is self-contained, so re-running only adds new runs.
- [ ] **Step 3: Write `<laya-train>/data/runs/SNAPSHOTS.md`.** One line per snapshot: date, run count (`ls -d */*/ | wc -l`), and task count.
- [ ] **Step 4: Make it routine.** Re-run Step 2 after every batch of Rudra runs, and at least before Task 3 each time.
  - A launchd job is optional. Ask the owner before installing anything that runs on its own.

## Task 2: The training workspace, the version pin, and the facts §3 left open

- [ ] **Step 1: Settle the upstream version.** Read laya-mlx **0.8.1**'s own record of its upstream: the `UPSTREAM.md` at tag `v0.8.1` of https://github.com/mizorewww/laya-mlx, or the sdist. Pin that upstream tag.
- [ ] **Step 2: Create the workspace.**
  `python3.12 -m venv .venv && .venv/bin/pip install "laya==<pin>" torch transformers datasets safetensors huggingface_hub`.
  - Then clone `https://github.com/NandhaKishorM/laya` at the pinned tag into `upstream/`.
  - Record `pip freeze` in `ENV.md`.
- [ ] **Step 3: Read upstream's source at the pin** (`laya/train.py`, `laya/common.py`, `laya/calibrate.py`, and the MPS script). Write into `<laya-train>/RECIPE.md`, with file:line for each:
  - (a) the exact `gold` shape for choice, score and noul
  - (b) whether `finetune(data=...)` takes a JSONL path of `{state, questions, gold}` rows, and whether `state` may be a dict
  - (c) every `TrainConfig` field and its default
  - (d) the files `finetune` writes to `output_dir`
  - (e) how the calibration split is drawn from `data`
  - (f) whether `temperature_by_options` is removed from the output
  - (g) what `max_prefixes` limits
- [ ] **Step 4: If any of (a)–(g) contradicts §3,** update §3 of this document in the same session, and say so in the hand-back.
- [ ] **Step 5: Download the base checkpoint at the pinned revision.**
  `huggingface_hub.snapshot_download("convaiinnovations/laya", revision="ed6524f5ce8961e6b8dbd25004fa9b8ac8e80ec5", local_dir="laya_base")`.

## Task 3: The dataset exporter (Rudra side)

**Files:**
- Create: `scripts/export_laya_dataset.py`
- Test: `tests/scripts/test_export_laya_dataset.py`
- Modify: `decide/fit.py` only to expose `_complexity_level` and `_domain_label` under public names, if the exporter imports them. Keep `fit.py`'s own behaviour unchanged.

**Interfaces:**
- **Command:** `.venv/bin/python scripts/export_laya_dataset.py --runs <laya-train>/data/runs --out <laya-train>/data/export/<date>/ [--questions all|<id,...>] [--test-fraction 0.2] [--seed 20261224]`
- **Writes:**
  - `train.jsonl`, `test.jsonl`
  - `manifest.json`: run ids per split, rows per question per label source, the one-class report, the over-budget report, the exporter's git commit
  - `dropped.jsonl`: rows refused, with reasons
- **Row shape:** `{"state": ..., "questions": {qid: <catalog question>}, "gold": {qid: <Task 2 shape>}, "meta": {"run": ..., "task_id": ..., "label_source": "archive"|"proxy"|"label_row"|"teacher"|"hand", "state_tokens_dropped": int}}`.
  - Drop `meta` before training if upstream rejects unknown keys (Task 2, (b)).

- [ ] **Step 1: Confirm where the dispatch prompt sits.** Check that the first `prompt` record of a coder invocation ends its `tail_text` with the dispatch prompt exactly as `run_subagent` received it (`subagents/runner.py:662`).
  - With `[agent] stable_prompt_head` on, the turn message carries the mutable blocks *before* the prompt (`subagents/build.py::_turn_message_for`, `:520`).
  - Write the extraction rule down in the script's docstring.
- [ ] **Step 2: Write failing tests on a fixture archive** (two small runs under `tests/fixtures/`, built in the test from dicts):
  - `test_complexity_and_domain_rows_match_fit_build_dataset`: same states and labels as `decide/fit.py::build_dataset`.
  - `test_split_is_by_run`
  - `test_tool_need_rows_from_tools_histogram`: a `subagent_done` with `tools: {"write_file": 2}` gives `needs_tool:write_file` gold true and `needs_tool:grep` false.
  - `test_order_pairing_refuses_overlapping_invocations`
  - `test_invocation_key_join_preferred_when_present`
  - `test_label_rows_become_rows`: a `decision_label` row for `work_complete` with `label: true`.
  - `test_pending_label_rows_are_skipped_not_guessed`
  - `test_one_class_question_reported_and_excluded`
  - `test_over_budget_state_flagged_with_dropped_tokens`: uses laya-mlx's own count. `laya_mlx/common.py::build_sequence(..., return_truncation_stats=True)` reports `state_tokens_dropped` (`:195`, `:240-248`). Skip the test with a clear reason when laya-mlx is not importable.
  - `test_rows_never_contain_api_key_patterns`
  - `test_questions_text_is_the_catalog_text`: identity with `rudra.decide.catalog`.
- [ ] **Step 3: They fail. Step 4: Implement. Step 5: Pass; the full Rudra suite does not go down; ruff clean.**
- [ ] **Step 6: Run it on the Task 1 store.** Copy `manifest.json`'s per-question counts into `TODO.md`'s OPEN-241 row.
- [ ] **Step 7: Commit on the Rudra branch.** `feat(decide): export the run archive as laya training rows (OPEN-241)`.

## Task 4: Make enough data

Each source writes JSONL in Task 3's row shape, with `meta.label_source` set, under `<laya-train>/data/extra/`.

- [ ] **Step 1: Corpus runs on Vaayu** (D2 budget).
  - Write `<laya-train>/seeds.md`: a list of requests chosen to cover what the archive lacks:
    - existing codebases that need `grep` and `edit_file`
    - fix-after-failure tasks (a seed with a deliberately broken dependency gives `failure_class` rows)
    - doc-only and config-only tasks (`needs_tests` false)
    - multi-module work (`architecture_changed` true)
    - one project with an `.mcp.json` (`mcp_tool`)
    - several stacks from `stacks/registry.py::PROFILES` (`domain`)
  - Run each through Rudra with `--auto --allow-shell`, in a project configured the way a user would (`rudra init`, `.rudra/config.toml`; never this repo's `.env`).
  - Then re-run Task 1 Step 2.
- [ ] **Step 2: Teacher labels** (only per D6).
  - For each unlabelled state, ask Vaayu the *same* question text Rudra's catalog has, through its OpenAI-compatible endpoint. Request a strict JSON answer: `{"label": ..., "reason": "<one sentence>"}`.
  - Record the teacher prompt version and Vaayu's model id in each row's `meta`.
  - Upstream ships a teacher, per the v0.5.2 release note "learn: laya.Escalator and laya.vllm_teacher, a teacher for what the learner is unsure of". Read its source before deciding to use it; this plan does not depend on it.
- [ ] **Step 3: Hand-written rows** for the missing classes (§2, class balance), in `extra/hand.jsonl`. At least 30 per missing class per question to start. `VegaAgent.min_rows` is "35" for upstream's fit path; that is the only row-count figure upstream documents.
- [ ] **Step 4: The upstream mix.** Export `LocalLLaMA/typed-decisions` train rows into the same shape (the MPS script's own reader shows how), in the ratio D3 picks.
- [ ] **Step 5: Report.** Rows per question per class per source, in `manifest.json` and in `TODO.md`'s OPEN-241 row.

## Task 5: Measure the base model first

- [ ] **Step 1: Write `<laya-train>/eval_rudra.py`,** run with **Rudra's** `.venv/bin/python`, so laya-mlx is exactly what production runs.
  - For each test row, call `laya_mlx.decide(agent, row["state"], questions=row["questions"], return_details=True, min_confidence=<the threshold Rudra uses for that question>)`. That is the call `decide/backends.py:67-73` makes. Thresholds come from `decide/engine.py:66` and `:84`.
  - Compute per question:
    - **accuracy:** choice and noul argmax, score level
    - **ECE**
    - **coverage:** the share of rows where Rudra would act (route `auto`, not abstaining)
    - **selective accuracy:** accuracy on those rows
    - **unsafe wrong acts:** acted in the work-removing direction and was wrong. For example skip-tests when tests were needed, or `request_complete` true when facts were needed.
- [ ] **Step 2: Run it** on `convaiinnovations/laya` over the Task 3 test split. Save `eval/base-<date>.json`; these are the numbers to beat.
- [ ] **Step 3: Also run** upstream's `LocalLLaMA/typed-decisions` test split (400 cases, 2,000 decisions per the notebook) for the general-skill baseline.

## Task 6: Fine-tune

- [ ] **Step 1: Write `<laya-train>/train_rudra.py`.** It calls `laya.train.finetune(data="data/export/<date>/train.jsonl" (plus the extra files, concatenated), model_dir="laya_base", output_dir="out/<run-name>", config=TrainConfig(...), device="mps")`.
  - `TrainConfig`: `epochs=4`, `micro_batch=1`, `grad_accum=32` (the README's 16 GB setting), `calib_max=400`, `max_len`/`head_max_len` per D4, `gradient_checkpointing=True`, `amp=False`.
  - Use Task 2's field list; don't rely on the defaults quoted here.
- [ ] **Step 2: Run it,** and record wall time, peak memory (`/usr/bin/time -l`) and the final loss in `out/<run-name>/TRAIN.md`.
  - If MPS runs out of memory, follow the script's own options in order: `--device cpu`, then a smaller `micro_batch`.
- [ ] **Step 3: Check the output config.** `out/<run-name>/rl_agent_config.json` carries freshly fitted `temperature` values and no inherited `temperature_by_options` (§3).
- [ ] **Step 4: Write `out/<run-name>/MANIFEST.json`:** dataset manifest hash, `TrainConfig`, upstream pin, base revision.

## Task 7: Evaluate the fine-tune

- [ ] **Step 1: Run `eval_rudra.py` on the fine-tuned checkpoint** (through laya-mlx, after Task 8 Step 1) on the same test split, and on the upstream test split.
- [ ] **Step 2: Write `eval/<run-name>.json`** and a side-by-side table against `eval/base-<date>.json` in `out/<run-name>/EVAL.md`.
- [ ] **Step 3: Apply D5's bar.** If it fails, change one thing at a time and go back to Task 6:
  - more data from Task 4
  - the mix ratio (D3)
  - epochs
  - then the 1024/256 length (D4)

  Keep every run's `EVAL.md`.

## Task 8: Load it in laya-mlx, prove parity, point Rudra at it

- [ ] **Step 1: Try loading.** `.venv/bin/python -c "import laya_mlx; laya_mlx.load('<abs path>/out/<run-name>')"`, run from Rudra's venv.
  - If it fails: `laya-mlx convert --model <abs path>/out/<run-name> --dtype float16 --output <abs path>/mlx/<run-name>`. The output directory must not exist.
- [ ] **Step 2: Parity check.** On 50 test rows, compare upstream PyTorch (`laya.Agent(<out dir>)`, in the workspace venv) with laya-mlx. Proposed bar: the same top answer on every row, and probabilities within 0.02.
- [ ] **Step 3: Point Rudra at it.** Put `[decide] mlx_repo = "<abs path to the loadable dir>"` in `~/.config/rudra/config.toml`, the user layer; never a project's committed config. `rudra config list` shows the value and its layer.
- [ ] **Step 4: Confirm no stale calibration applies.** Start a Rudra run and check the debug log for `calibration ignored (stale)` or the absence of a calibration load (`decide/engine.py:34-63`).

## Task 9: Rudra side — thresholds from measured accuracy, model identity in `meta.json`

**Files** (Rudra branch from Task 3):
- Modify:
  - `src/rudra/config/schema.py` (`DecideConfig.thresholds: Mapping[str, float]`, default empty; keys are question ids or a prefix ending in `:`, such as `needs_tool:`)
  - `src/rudra/decide/engine.py` (`:84`, `:138`: the configured table overrides `QUESTION_THRESHOLDS`, exact id before prefix)
  - `src/rudra/state/archive.py` (env: `decide_model` = the resolved `mlx_repo` string, and `decide_model_config_sha256` = the first 12 hex of the SHA-256 of that model's `rl_agent_config.json` when it is a local directory)
  - `Documentation/16-laya.md` (a new section: using a fine-tuned checkpoint, and where thresholds come from)
- Test: `tests/decide/test_engine.py` (extend), `tests/decide/test_config.py` (extend), the archive env test

- [ ] **Step 1: Write failing tests.**
  - `test_configured_threshold_overrides_default`
  - `test_prefix_threshold_applies_to_every_needs_tool_question`
  - `test_exact_id_beats_prefix`
  - `test_threshold_outside_0_1_is_rejected_at_load`
  - `test_meta_env_records_decide_model_and_config_hash`
  - `test_hub_repo_id_records_no_hash`
- [ ] **Step 2: They fail. Step 3: Implement. Step 4: Pass; full suite; ruff clean.**
- [ ] **Step 5: Choose thresholds.** From `eval/<run-name>.json`, pick per question the lowest threshold whose selective accuracy meets D5's bar. Write them as the user-layer `[decide] thresholds` table, and keep the table in `out/<run-name>/THRESHOLDS.toml` beside the checkpoint.
  - For OPEN-239's `needs_tool:` questions, use OPEN-239 §4.5's cost rule (P(needed) × fetch-turn cost against schema cost per call) with the probabilities this eval shows are calibrated.
- [ ] **Step 6: Commit.** `feat(decide): per-question thresholds from config; laya model identity in meta.json (OPEN-241)`.

## Task 10: Live A/B on Vaayu

- **Arms:**
  - base: `mlx_repo` unset
  - fine-tuned: `mlx_repo` set, plus Task 9's thresholds
- **Run with:** OPEN-239's and OPEN-240's switches on, `--repeat 3`, the baseline seed plus two Task 4 seeds the model never trained on.
- **Read every run's full debug log, `usage.json`, `ledger.json` and `facts.json`.**
- **Per question:**
  - `decision` records: act rate and confidence
  - for each act, whether it was right, judged from the outcome: did a skipped tester's task pass the gate later; did a skipped clarify's coder lack a fact the off arm recorded
- **Per run:** `run.wall_seconds`, the planner/coder/tester/summariser seconds, task outcomes and `files_touched_empty_on_done`.
- **Check `meta.json`:** `env.decide_model` differs between the arms.
- **Record the numbers in `TODO.md`'s OPEN-241 row.** The owner decides whether the fine-tune becomes this machine's default.

## Task 11: Keep it improving

- [ ] **Write `<laya-train>/RETRAIN.md`:**
  - When to retrain: after every 20 new runs in the store (proposed), or when a gate's live wrong-act count is non-zero.
  - The steps: Task 1 Step 2 → Task 3 Step 6 → Task 6 → Task 7 → Task 8 → Task 9 Step 5.
  - Rollback: keep every `out/<run-name>/`, and point `mlx_repo` back.

## Not in scope

- Changing what a gate does; that is OPEN-239 and OPEN-240. This project only makes laya's answers better and sets thresholds.
- ONNX. `laya[onnx]` is unverified on this machine (`decide/backends.py` TODO S3).
- Shipping a fine-tuned checkpoint with Rudra. Calibration and checkpoints are per-machine state (CLAUDE.md §3 `decide/`). Publishing one would need the weights' license checked and the owner's decision.

## Closing the row

OPEN-241 closes when a fine-tuned checkpoint has passed D5's bar, Task 10 is recorded, and the owner has decided about the default. Task 11's loop continues after the row is deleted. Delete the row in the same commit as the last Rudra-side change, and update the *Fix next* queue in the same edit.
