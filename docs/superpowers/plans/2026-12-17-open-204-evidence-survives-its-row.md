# OPEN-204 (+ OPEN-205) — make a measurement's raw evidence survive its own row

*Successor to `2026-12-17-open-194-close-out.md`, which this item was filed out of
(its review findings 1 and 2). Self-contained: a fresh session needs no part of
the conversation that produced it.*

## Preconditions — do these FIRST

- Read `CLAUDE.md` at the repo root **in full**, and obey the NO GUESSWORK rule:
  every `file:line` and every number **in this brief** is a CLAIM to re-verify,
  not a fact to inherit. They were verified on 2026-12-17 against `main` at
  `6746ca0`. Re-check them — this item exists *because* numbers stopped being
  checkable.
- Read `TODO.md`: the `## Fix next` block (it opens with a three-row table naming
  OPEN-204 / OPEN-205 / OPEN-208), the **OPEN-204** and **OPEN-205** rows, and
  the OPEN-194 close note's "REVIEW FINDINGS" list, where these two began life as
  findings 1 and 2. Also read CLAUDE.md **§8a in full** — this item is §8a applied
  to Rudra's own instruments.
  **`TODO.md` is gitignored — edit it ON DISK, do NOT commit it.**
- Confirm installed versions: `deepagents 0.7.4`, `langchain 1.3.14`. Confirm
  `laya-mlx` is importable, or `uv pip install laya-mlx` — with `[decide] enabled`
  true the run-entry gate stops a run before planning without it.
  **Plain `uv sync` strips it; use `uv sync --inexact` or `scripts/dev-sync.sh`.**
- Work on `main` in the **MAIN working tree — NOT a git worktree** (owner
  constraint). Branch before committing code.
- `main` was level with `origin/main` at `6746ca0` when this was written — but
  **re-read it rather than trusting that line.** The remote moved four times
  during the session that wrote this brief, by pushes the session did not make,
  so the ahead/behind count here is the least durable claim in the document.
  **Do not push unless asked. No pull request, no CI** — the repo accepts
  neither.

## Why this item exists

Three measured items have now lost their raw evidence, to the leaks below.
Every number those rows assert is, from here on, **the row's own claim with
nothing behind it** — and the OPEN-193-AB row already says exactly that
about itself. CLAUDE.md §8a: *"an instrument whose output is deleted is not an
instrument; it is a print statement."* That has become true of the instruments,
not just of console panels.

**The recurrence is the finding. Do not treat it as an annoyance.**

| lost | what is gone |
|---|---|
| OPEN-196 `pre-r6` ×3 | the baseline every later row compares against |
| OPEN-193-AB | `REPORT.md`, six `*.summary.json`, `ab_final.json` |
| OPEN-194 | `baseline-open194-{off,on}-20261215-*.json`, `baseline-open194t4-on-*.json` |

**What saved OPEN-194 was luck.** An unrelated item (OPEN-203) happened to leave
three run archives on disk, and its lost digest number was re-derived from them
at zero cost. The next item will not be lucky.

## The three leaks — verified 2026-12-17

**Leak 1: `scripts/out/` is gitignored (`.gitignore:229`) and nothing writes
outside it.** `measure_baseline.py:432` writes the summary there and that is the
only copy; `:401-407` copies the run archive to
`scripts/out/baseline-<label>-<ts>-run<N>-archive/`, also there. Only 17 paths
under `scripts/out/` are tracked (`git ls-files scripts/out/`), every one of them
**force-added by hand** by OPEN-193-AB (its harness) and OPEN-203 (its evidence
folder).

**→ The pattern that works already exists; it is just not automatic.**
`scripts/out/open203/evidence/` is the proven shape — a small, curated,
force-added folder per item. OPEN-204's job is to stop that being an act of
per-item discipline that two items out of three forgot.

**Leak 2: the out-of-project archive is ALSO going, and the cause is NOT
established.** `$XDG_STATE_HOME/rudra/runs/` holds 37 project dirs and **not one**
from 2026-12-11/15/16 — no `open194-*`, no `ab-v2-*`, no `pre-r6-*`. Only
`pilot-v2-A-m13-15c7e733` (2026-12-17) survives, which **proves the mechanism
itself works**.

Hypotheses, with their current state — **re-verify each, and do not inherit a
verdict:**
- **RULED OUT — a different XDG root in the subprocess.** `_run_once`
  (`measure_baseline.py:345-351`) calls `subprocess.run` with **no `env=`**, so
  the child inherits `XDG_STATE_HOME`/`HOME`; `archive_home`
  (`archive.py:104-116`) reads exactly those. Parent and child resolve the same
  directory.
- **RULED OUT — `prune_runs` deleting a sibling project.** `archive.py:163-205`
  iterates `project_dir.iterdir()` only and is scoped by construction; its bounds
  are `KEEP_RUNS = 20` (`:90`) and `MAX_PROJECT_BYTES = 2 GiB` (`:95`), both
  **per project slug**. Each baseline run gets its own slug
  (`project_slug`, `:134-144` — name + 8 hex of the resolved path), so it cannot
  reach another label's dir.
- **STILL OPEN** — deletion by something outside Rudra (manual cleanup; or an
  `XDG_STATE_HOME` that pointed somewhere ephemeral at the time, which cannot be
  reconstructed now).

**Leak 3: `docs/superpowers/` is gitignored too — including this brief.**
`.gitignore:227` is `docs/*`, and `:216-221` records the reason as an owner
decision: *"docs/ is NOT [tracked] … Specs and plans under `docs/superpowers/`
are working notes kept locally, not shipped artifacts … new ones are
local-only."* Only 11 paths under `docs/superpowers/` are tracked, each
force-added. The split is live and visible today: the OPEN-203 brief
(`2026-12-17-open-203-spurious-turn-one-summary.md`) was force-added in
`13a3a7a`, while **`2026-12-17-open-194-close-out.md` — the brief that drove the
entire review this item was filed out of — is local-only and exists on one
machine.**

**So this is the same failure one level up, and the scope is wider than
`scripts/out/`.** The document describing how measurements evaporate from an
ignored directory was itself written into an ignored directory. Whatever you
decide for leak 1, say explicitly whether plans and briefs are in scope or out,
and if out, say why the discipline is expected to hold for them when it did not
hold for `scripts/out/`. **Do NOT quietly change `.gitignore:227`** — it encodes
a dated owner decision; changing it is the owner's call, not this item's.

**The fix does NOT depend on settling this.** Do not block on forensics: a
durable second copy makes the question moot. Spend a bounded amount of time on
cause, record what you find or that you could not, and move on.

## What to do

**Scope: OPEN-204 is the deliverable. OPEN-205 is an explicitly-scoped second
half** — both are offline, cheap, and touch the same two files. Do them in one
branch with separate commits, or stop after OPEN-204 and say so. **Each closes
on its own row.**

### OPEN-204 — the evidence survives

1. **Decide where a durable copy goes, and justify it in one line.** The two
   defensible answers: (a) keep `scripts/out/` as the working directory and have
   the harness ALSO write a curated, tracked folder per label (the
   `scripts/out/open203/evidence/` shape, made automatic); or (b) write outside
   `scripts/out/` entirely, to a path that is not gitignored. Pick one. Whatever
   you pick, a summary must end up somewhere `git status` would show as untracked
   rather than silently ignored — **the failure was silence, not disk.**
2. **Keep it small.** A full archive copy per run is large and is what made the
   old copies easy to delete. The summary JSON plus `meta.json`, `usage.json`,
   `ledger.json` and the `model_call`/`notice` rows of the debug log is what every
   past row actually needed — that is precisely what
   `scripts/out/open203/evidence/live-postfix-run{1,2}/` contains, at **256 KB
   total for the whole item**.
3. **Do not change what a measurement measures.** This item adds persistence and
   nothing else. No new counters, no new config key unless the design needs one,
   and no change to `summarise`'s numbers.

### OPEN-205 — the arm is recorded

4. **Record the prompt-shape and window flags in `meta.json`.**
   `archive.py:271-293` already records `max_invocation_seconds` and
   `summary_max_tokens` with comments arguing a number *"is only readable against
   the limit that was in force"* — **that is this item's whole argument, already
   written in the file.** Missing on the identical argument:
   `stable_prompt_head` (default **True**, `config/schema.py:203`; changes the
   prompt's shape and therefore every cache and digest number) and
   `window_from_server` (default True; changes the window).
5. **Stop the harness defaulting an arm against the product default.**
   `measure_baseline.py:207-212` renders `stable_prompt_head = false` when
   `RUDRA_BASELINE_STABLE_PROMPT_HEAD` is unset, while Rudra ships it **on** — so
   a future baseline run that forgets the env var silently measures the
   non-default product and nothing in its output says which arm ran.
6. **Carry the arm into the summary.** `build_report`'s `extra=` already exists
   (`measure_baseline.py:304`, used at `:408-417`) and is the one-line seam;
   `summarise` (`:147-182`) folds only run/roles/batching/models/ledger today.
   **The OPEN-194 A/B's independent variable lived only in a filename.**

### Both

7. **TDD, per the repo's habit.** Write the failing test first and watch it fail
   for the right reason. For a guard or a recording path, also prove the test is
   load-bearing by reverting the change and confirming RED — OPEN-203 and
   OPEN-206/207 both did this and both recorded it.
8. **File before you fix** (§2 rule 2) anything you discover along the way that is
   not these two rows. Add it as a row with `file:line` evidence; do not fix it
   inside this item.

## Acceptance

- Gates green, run **exactly** this way:
  - `.venv/bin/ruff check src/ tests/` → must print `All checks passed!`
  - `.venv/bin/ruff format --check src/ tests/`
  - `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest -q`

  **Never `uv run pytest`, never plain `.venv/bin/python -m pytest`** — the first
  uninstalls the laya sidecar, the second fails
  `test_the_two_halves_agree_about_which_python_is_rudras` without the venv on
  PATH.

  Baseline to beat: **4389 passed / 2 skipped / 0 failed**, measured on `main`
  at `58bd249` and unchanged at `6746ca0` (docs-only). Must not regress.
- **No live run is required and none should be started.** Both rows are offline:
  the archive mechanism is provable against `tmp_path` (the existing archive tests
  already do this via `archive_home`'s `explicit` argument, `archive.py:104-110`),
  and the `meta.json` block is a pure dict. **Do not start VPN/Tailscale, do not
  spend on Vaayu, and do not propose a measured run to verify a recording change.**
- A **self-check that would have caught the original failure**: after the change,
  state how a fresh session six weeks from now reads which arm produced a given
  summary, and which file tells them. If the answer is "the filename", it is not
  done.
- `TODO.md` reconciled ON DISK: the rows deleted on close with a note in the
  style of the OPEN-203 / OPEN-206-207 blockquotes, recording what was fixed,
  what the cause investigation concluded (including "could not establish", if
  that is the honest answer), and the `Fix next` table updated — OPEN-208 remains
  and **needs a live run**, so it is not a drop-in replacement for `Next:`.

## Constraints

- `TODO.md` is gitignored — edit it ON DISK, do NOT commit it.
- Never write a real API key anywhere. Never copy this repo's `.env` into a test
  project; leave `.env` exactly as it is (CLAUDE.md §9).
- **Never put a secret in a diagnostic.** This item makes diagnostics MORE
  durable and more likely to be pasted into a public GitHub issue, so re-read
  what you are persisting: `meta.json` deliberately records the models a run used
  and **never `config.toml`**, which may hold an `api_key`. A new field must not
  break that.
- **Bookkeeping may never end a run** (§8a). Every writer in `archive.py`
  swallows its own failure; anything you add must too.
- **NO pull request, NO CI.** Commit/merge only; do not push unless asked.
- Do **NOT** widen scope into OPEN-195 (BLOCKED), OPEN-197 (HELD) or OPEN-208
  (needs a live run).
