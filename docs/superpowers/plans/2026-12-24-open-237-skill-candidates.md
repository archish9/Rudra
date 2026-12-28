# OPEN-237 — laya's skill pre-selection never runs: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the skill-hint path read its candidate skill names the way the skill index does, so laya's `skills_topk` decision actually runs in a real run.

**Architecture:** One function changes. `_skill_candidate_names` stops reading the host disk and asks the run's backend instead, using the same deepagents function that `SkillsMiddleware` uses to build the index. So the names laya ranks are, by construction, the names the model is shown. An empty result for a run that has skill sources writes one diagnostic record, because the silence is what hid this bug for a month.

**Tech Stack:** Python 3.12, deepagents `0.7.4` (pinned exactly, `pyproject.toml:30`), pytest, laya-mlx `0.8.1` (installed out-of-band).

**Spec:** There is no separate design doc. This file is self-contained: the bug, its evidence, and the fix decisions are below. Ledger row: `TODO.md` → **OPEN-237**.

> **Update 2026-12-27:** OPEN-216 (`open-216-ponytail`) and OPEN-215 merged into `main` in `07489d6`, after OPEN-216's live A/B was recorded (`878914e`); both branches are deleted. Branch from `main` as §Branch says; its warnings about `open-216-ponytail` (the unrun A/B, two changes in one measured run) no longer apply, and `subagents/build.py` now carries OPEN-216's edits. Line numbers and measurements below were taken before that merge: re-check each one on `main`.

---

## 1. The bug

### What should happen

Before each coder or tester dispatch, `subagents/runner.py:662` calls `resolve_prompt_hints(spec, context, prompt)`. For a spec with `wants_skills=True` (the coder and the tester, `subagents/registry.py`), that calls `_resolve_skill_hint`, which:

1. lists the candidate skill names (`_skill_candidate_names`),
2. asks laya to rank them (`decide/gates.py::skill_topk`, which logs one `"kind": "decision", "question_id": "skills_topk"` record every time it calls laya — `gates.py:332` and `:348`),
3. returns a hint. `subagents/build.py::_skills_hint_block` renders it as a `## MOST RELEVANT SKILLS` block on the turn message.

On abstain, `skill_topk` still returns the always-on floor (`SKILL_FLOOR`, `gates.py:288-293`: `using-superpowers`, `test-driven-development`, `systematic-debugging`, `verification-before-completion`). That was the owner's decision of 2026-11-23 (`docs/superpowers/plans/2026-11-19-laya-decision-integration/07a-mcp-skill-preselect-amendment.md:110-115`).

### What happens

Step 1 always returns `[]`, so steps 2 and 3 never run.

Line numbers below are on **`main` at `211bb95`**. On `open-216-ponytail` they are one line later.

- `subagents/build.py:116-134` `_skill_candidate_names(sources)` does `Path(src).iterdir()` for each source (`:129`) and catches `OSError` (`:132`).
- In a run, `context.skills_sources` holds **backend routes**, not host paths. `skills/sources.py:45-52` `SkillSource.index_path` returns `f"{self.route}active/"` for the bundled corpus, so `"/skills/active/"`. `agent/main_agent.py:1128` sets `skills_sources = tuple(source.index_path for source in sources) or None`, and `:1309` hands it to the `SubagentContext`.
- `/skills` does not exist on the host. `iterdir()` raises `FileNotFoundError` (an `OSError`), the `except` swallows it, and the function returns `[]`. `_resolve_skill_hint` then returns `()` at `build.py:190` without calling laya.
- The engine does reach the subagents (`main_agent.py:1384`, `replace(subagent_context, decide=decide_engine)`), so nothing else is broken.

### Evidence (all re-run 2026-12-24)

- **Reproduced:**
  ```
  $ .venv/bin/python -I -c "from rudra.subagents.build import _skill_candidate_names; print(_skill_candidate_names(('/skills/active/',)))"
  []
  ```
- **Archive:** 32 runs under `~/.local/state/rudra/runs/` logged laya decisions with `backend: mlx`. Across them: 56 each of `needs_tests`, `complexity`, `domain` (the triage gate), and **0** `skills_topk`.
- **Newest archived run** (`ab-v2-B-m13-run2-ebeb2222/4b64666e055b`): triage decisions at lines 26-28 of its debug log; no `skills_topk`; no coder or tester `prompt` record contains `MOST RELEVANT SKILLS`.
- **Why the tests are green:** `tests/decide/test_preselect_wiring.py:124-128` `_SkillCtx` sets `skills_sources = (str(source),)`, a real temp directory. No test feeds the production value.
- **Never live-proven:** OPEN-179's live record says the skill half "is not separately shown here" (`07-LIVE-VERIFICATION.md:77-82`).

### What the index really does (the contract the fix copies)

`deepagents/middleware/skills.py` (installed 0.7.4):

- `abefore_agent` (`:973-1009`) builds the index. For each source **in order**, `_alist_skills_with_errors(backend, source_path)` (`:655`) lists the source through the backend (`backend.als`), downloads each `SKILL.md`, and parses its frontmatter. Then `all_skills[skill["name"]] = skill`: a later source overrides an earlier one **by name**, and the name keeps its first position.
- The name is the **frontmatter** `name`, not the directory name. A mismatch is warned about and **still loaded** (`:420-428`). A `SKILL.md` without valid frontmatter is skipped.
- Checked on this machine with the real backend:
  ```
  _alist_skills(build_backend(cfg, tmp, sources), "/skills/active/")
  -> ['brainstorming', 'executing-plans', 'receiving-code-review', 'requesting-code-review',
      'systematic-debugging', 'test-driven-development', 'using-superpowers',
      'verification-before-completion', 'writing-plans']
  ```
  That is the same 9 names `cfg.skills.enabled` holds, and the same 9 the coder's index lists.

Rudra already imports private names from this module: `skills/validate.py:19` (`_parse_skill_metadata`, `_validate_skill_name`). `tests/test_skills_backend_contract.py:20` pins `_list_skills` as a contract. The fix follows that precedent.

## 2. What the fix changes for a user

Read this before shipping. It is a behaviour change, not only a repair.

- **Every coder and tester dispatch gains a `## MOST RELEVANT SKILLS` block** whenever laya is installed and `[decide]` is on, which is the default. The `skills_topk` act gate is 0.75 (`decide/engine.py:66`), and zero-shot laya rates skills at 0.09-0.13 (`07a:95`), so laya will almost always abstain. On abstain the block names the four floor skills.
  - **Measured 2026-12-28 (OPEN-238), and it does not hold for the archived states.** Rudra's own `skill_topk`, zero-shot (no calibration on this machine), over the 9 `DEFAULT_ENABLED` skills, run on the dispatch prompt of every archived coder and tester invocation, **acted on 85 of 127**: coder first dispatches 48 of 88, coder retries 6 of 8, tester 31 of 31. So on those dispatches the block lists laya's top 3 plus the floor, not the floor alone. Picks: `test-driven-development` 74, `writing-plans` 44, `executing-plans` 9. The 0.09-0.13 above was measured over 14 skills. Script and output: `docs/superpowers/specs/2026-12-28-open-238-laya-clips-input/scripts/skill_gate_end_to_end.py`, `out/skill_gate_end_to_end.txt`.
  - **Every coder retry's state is clipped by laya** (8 of 8 in the archive, up to 2,077 of 2,514 tokens dropped). laya keeps the start (the task) and drops the blocker's tail. Since OPEN-238 each `skills_topk` decision record says so: `state_tokens`, `state_tokens_dropped`, `truncated`. Whether the gate should act on a clipped state is OPEN-257 (owner).
- With `[agent] stable_prompt_head = true` (the default, `config/schema.py:222`), the block rides the **turn message**, not the cacheable system head (`build.py::_turn_message_for`). The prefix-cache head is unchanged.
- **One laya forward pass per coder and tester dispatch** is added. It is offloaded with `asyncio.to_thread` and is tens of milliseconds (`Documentation/16-laya.md`).
- **Risk to watch live:** `using-superpowers` is in the floor. Its rendered description says its content is already in the prompt. A block telling the model to "read their SKILL.md first" may cost `read_file` calls the model would not otherwise make. Task 3 counts them. It does not gate on them.
- `[decide] backend = "off"` or `enabled = false`: the engine is unavailable, `resolve_prompt_hints` returns early (`build.py:148-154`), and the prompt is unchanged. Already pinned by `test_resolve_returns_empty_when_engine_unavailable`.

## 3. Where to work

- **Branch from `main`:** `git checkout main && git checkout -b open-237-skill-candidates`. Do **not** build this on `open-216-ponytail`. That branch's Task 9 live A/B has not run yet (it waits for Vaayu), and this fix adds a block to every coder and tester dispatch. Landing it there would put two changes in one measured run (`TODO.md` rule 6).
- `docs/*` is gitignored (`.gitignore:227`). This plan is force-added (`git add -f`), as the other plan files are.
- OPEN-216 also edits `subagents/build.py`, but only its imports and `_static_prompt_for`. It does not touch lines 116-198, so the two branches merge without conflict there.

## Global Constraints

- Gates, run by hand (no hook, no CI): `.venv/bin/ruff check src/ tests/` prints `All checks passed!`; `.venv/bin/ruff format --check src/ tests/` passes; `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest -q` never goes down.
- **Never** `uv run pytest` and **never** a plain `uv sync`: both uninstall laya. Use `uv sync --inexact` or `scripts/dev-sync.sh`.
- Pytest baseline before any change: re-run it first and write the number down. For reference, `main` at `211bb95` measured `1 failed, 4489 passed, 2 skipped` (2026-12-23, `TODO.md` OPEN-219). `open-216-ponytail` at `b1b13fd` measured `1 failed, 4610 passed, 2 skipped` (2026-12-24). The one failure is OPEN-219, `tests/test_docs_permission_examples.py::test_with_a_venv_the_documented_rules_allow_the_tests_and_the_type_check`, and it is pre-existing.
- deepagents stays `==0.7.4`. No new dependency.
- Branch on capability or input shape, never `sys.platform` (CLAUDE.md §1.8).
- A diagnostic goes through the `rudra.*` logger tree with `extra={"event": {...}}`, a `kind` named as a module constant, and never a secret (CLAUDE.md §8a).
- Bookkeeping may never end a dispatch: every new path degrades to "no hint" and never raises (`resolve_prompt_hints` docstring, `build.py:137-146`).
- Live runs go against **Vaayu only**. If Vaayu is down, wait; never substitute another provider.
- `TODO.md` is updated in the same commit as the code that closes the row (CLAUDE.md §2.6).

## Review Focus

1. **A user or project skill that shadows a bundled one.** Expected: the name appears once, in the bundled skill's position, as in the index. Pinned in Task 1 (`test_a_later_source_overrides_an_earlier_one_by_name`).
2. **A skill whose frontmatter name differs from its folder.** Expected: the candidate is the frontmatter name, because that is what the index shows. The old folder-name code got this wrong even on a real disk. Pinned in Task 1 (`test_the_candidate_is_the_frontmatter_name_not_the_folder`).
3. **A source that cannot be listed** (route not mounted, cache deleted mid-run). Expected: that source is skipped, the others still count, and nothing raises. Pinned in Task 1 (`test_a_source_that_cannot_be_listed_is_skipped`).
4. **A run with skill sources whose candidate list comes back empty.** Expected: one `skill_candidates_empty` record naming the sources and their errors, so a future regression is visible in `debug-<id>.jsonl`. Pinned in Task 1 (`test_no_candidates_for_real_sources_is_recorded`).
5. **The floor block itself changing agent behaviour** (extra reads of `using-superpowers`). No unit test can settle this. Task 3 counts it live and reports it.

---

### Task 1: Read candidate names off the backend

**Files:**
- Modify: `src/rudra/subagents/build.py:116-134` (`_skill_candidate_names`), plus a module logger and a kind constant near the top.
- Test: `tests/decide/test_skill_candidates.py` (new).

**Interfaces:**
- Produces:
  - `async def _skill_candidate_names(backend: Any, sources: Sequence[str] | None) -> list[str]` in `rudra/subagents/build.py`. Now **async**, and takes the backend first.
  - `SKILL_CANDIDATES_EMPTY = "skill_candidates_empty"`, a module constant in `rudra/subagents/build.py`.
  - The record: logger `logging.getLogger("rudra.subagents.build")`, level `WARNING`, `extra={"event": {"kind": SKILL_CANDIDATES_EMPTY, "sources": list[str], "errors": list[str], "has_backend": bool}}`.

- [ ] **Step 1: Write the failing tests** in `tests/decide/test_skill_candidates.py`.

  Fixtures, built the way production builds them:
  - `cache_root`: `ensure_cache(BUNDLES, DEFAULT_ENABLED, cache_home=tmp_path_factory.mktemp("cache-home")).root`, the same as `tests/test_skills_wiring.py:24-27`.
  - A production backend: write an empty `<project>/.rudra/config.toml`, call `cfg = get_config(project)`, then `sources = (SkillSource("bundled", "/skills/", cache_root),)`, `backend = build_backend(cfg, project, sources)`, `skills_sources = tuple(s.index_path for s in sources)`. That last expression is the one `main_agent.py:1128` uses.
  - Hand-made sources: a `CompositeBackend` shaped like `tests/test_skills_backend_contract.py:33-42`, with `FilesystemBackend(root_dir=..., virtual_mode=True)` routes. Write `SKILL.md` files with `---\nname: <n>\ndescription: <d>\n---\n\n# <n>\n`.

  Tests (run each with `asyncio.run(...)`):

  ```python
  def test_candidates_come_from_the_route_a_real_run_uses(...):
      names = asyncio.run(_skill_candidate_names(backend, skills_sources))
      assert skills_sources == ("/skills/active/",)
      assert sorted(names) == sorted(DEFAULT_ENABLED)

  def test_candidates_equal_the_index_skills_middleware_builds(...):
      # Lesson 4: "the same names the model sees" needs a test, not a comment.
      index: dict[str, None] = {}
      for src in skills_sources:
          for m in _list_skills(backend, src):   # deepagents.middleware.skills
              index[m["name"]] = None
      assert asyncio.run(_skill_candidate_names(backend, skills_sources)) == list(index)

  def test_a_later_source_overrides_an_earlier_one_by_name(...):
      # /skills/ -> A with active/foo ; /skills/user/ -> B with foo and bar
      names = asyncio.run(_skill_candidate_names(backend, ("/skills/active/", "/skills/user/")))
      assert names == ["foo", "bar"]

  def test_the_candidate_is_the_frontmatter_name_not_the_folder(...):
      # folder baz/, frontmatter name: qux
      names = asyncio.run(_skill_candidate_names(backend, ("/skills/active/",)))
      assert "qux" in names and "baz" not in names

  def test_a_source_that_cannot_be_listed_is_skipped(...):
      names = asyncio.run(_skill_candidate_names(backend, ("/not-mounted/", "/skills/active/")))
      assert sorted(names) == sorted(DEFAULT_ENABLED)

  def test_no_backend_yields_no_candidates():
      assert asyncio.run(_skill_candidate_names(None, ("/skills/active/",))) == []

  def test_no_sources_yields_no_candidates_and_no_record(caplog):
      assert asyncio.run(_skill_candidate_names(backend, None)) == []
      assert asyncio.run(_skill_candidate_names(backend, ())) == []
      assert not [r for r in caplog.records if getattr(r, "event", {}).get("kind") == SKILL_CANDIDATES_EMPTY]

  def test_no_candidates_for_real_sources_is_recorded(caplog):
      caplog.set_level(logging.WARNING, logger="rudra.subagents.build")
      assert asyncio.run(_skill_candidate_names(backend, ("/not-mounted/",))) == []
      (rec,) = [r for r in caplog.records if getattr(r, "event", {}).get("kind") == SKILL_CANDIDATES_EMPTY]
      assert rec.event["sources"] == ["/not-mounted/"]
      assert rec.event["has_backend"] is True
  ```

  For `/not-mounted/`, the `CompositeBackend` sends an unrouted path to its default backend, which lists an empty or missing directory under the project. That should yield either an `LsResult` error or no entries. Either way the source contributes nothing. If listing raises instead, the implementation's `try` covers it. The tests assert the outcome, not the mechanism.

- [ ] **Step 2: Run the tests and confirm they fail**

  Run: `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest tests/decide/test_skill_candidates.py -q`
  Expected: FAIL. The current function is synchronous with one parameter, so the calls raise `TypeError`, and `SKILL_CANDIDATES_EMPTY` does not exist (`ImportError`).

- [ ] **Step 3: Implement `_skill_candidate_names(backend, sources)`**

  For each source in order, `await _alist_skills_with_errors(backend, src)` (import it from `deepagents.middleware.skills`, next to the precedent at `skills/validate.py:19`). Put every `skill["name"]` into a `dict[str, None]`, exactly as `abefore_agent` builds `all_skills`, and return `list(...)`. Do not sort: the order must equal the index's order, and the parity test compares lists.
  - `backend is None` or empty sources: no listing.
  - A source whose call raises: catch `Exception`, keep `f"{src}: {type(exc).__name__}"` as its error, continue.
  - A returned source error string: keep it.
  - If `sources` was non-empty and the result is empty, emit the `SKILL_CANDIDATES_EMPTY` record once, with `has_backend=backend is not None`. The record itself must never raise; wrap it as `decide/log.py:28-46` does.
  - Rewrite the docstring to state the new contract: same backend, same lister, same override rule as `SkillsMiddleware.abefore_agent`, frontmatter names.

- [ ] **Step 4: Run the tests and confirm they pass**

  Run: `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest tests/decide/test_skill_candidates.py -q`
  Expected: all pass.

- [ ] **Step 5: Commit** (Task 2 makes the caller compile against the new signature; commit them together if the suite is red in between. Do not commit a red tree.)

### Task 2: Wire the new resolver into dispatch

**Files:**
- Modify: `src/rudra/subagents/build.py:188-197` (`_resolve_skill_hint`).
- Modify: `tests/decide/test_preselect_wiring.py:124-168` (`_SkillCtx` and the three tests using it).
- Test: `tests/decide/test_preselect_wiring.py` (one new test).

**Interfaces:**
- Consumes: `_skill_candidate_names(backend, sources)` and `SKILL_CANDIDATES_EMPTY` from Task 1.
- Produces: no new names. `resolve_prompt_hints(spec, context, task_text) -> PromptHints` keeps its signature. It now reads `context.backend` (via `getattr(..., None)`) as well as `context.skills_sources`.

- [ ] **Step 1: Write the failing end-to-end test** in `tests/decide/test_preselect_wiring.py`. Add a `cache_root` fixture there, copied from `tests/test_skills_wiring.py:24-27`, and build `backend` / `skills_sources` as Task 1's production fixture does.

  ```python
  def test_resolve_asks_laya_on_the_route_a_real_run_uses(tmp_path, cache_root):
      # production backend + skills_sources exactly as main_agent.py:1128 builds them
      abstain = Decision(question_id="skills_topk", kind="choice", value=None,
                         probabilities=None, prediction_set=None, abstain=True,
                         route="review", confidence=0.1, backend="mlx")
      eng = _FakeEngine(available=True, answers={"skills_topk": abstain})
      ctx = _SkillCtx(eng, backend, skills_sources)   # skills_sources == ("/skills/active/",)
      hints = asyncio.run(resolve_prompt_hints(REGISTRY["coder"], ctx, "add a parser"))
      assert eng.calls == 1
      assert hints.skills == tuple(n for n in SKILL_FLOOR if n in DEFAULT_ENABLED)
  ```

  Expected on today's code: `eng.calls == 0`, because the candidate list is empty. That is the bug, reproduced in a test.

- [ ] **Step 2: Update `_SkillCtx`** to `__init__(self, engine, backend, sources)`, setting `self.backend`, `self.skills_sources = tuple(sources)`, `self.decide`, `self.mcp = None`. In `test_resolve_populates_skills_from_sources`, `..._when_engine_unavailable` and `..._for_blank_task`, write the skills under `tmp_path / "skills"`, pass `FilesystemBackend(root_dir=str(tmp_path), virtual_mode=True)`, and pass sources `("/skills/",)`: a **virtual** path, as in production. Keep their assertions. `test_resolve_never_raises_on_a_broken_context` stays as written: `_Ctx2` has no `backend`, so the resolver gets `None` and returns `[]`.

- [ ] **Step 3: Run the tests and confirm the new one fails**

  Run: `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest tests/decide/test_preselect_wiring.py -q`
  Expected: `test_resolve_asks_laya_on_the_route_a_real_run_uses` FAILS on `eng.calls == 1`, and so does the rewritten `test_resolve_populates_skills_from_sources`.

- [ ] **Step 4: Change `_resolve_skill_hint`** to `candidates = await _skill_candidate_names(getattr(context, "backend", None), getattr(context, "skills_sources", None))`. Nothing else in it changes.

- [ ] **Step 5: Run the file, then all three gates**

  Run: `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest tests/decide/ -q` → all pass.
  Then `.venv/bin/ruff check src/ tests/` → `All checks passed!`; `.venv/bin/ruff format --check src/ tests/` → clean; full suite → the baseline's passed count plus the new tests, and still only the OPEN-219 failure. If any other test fails, read it before changing it. A test that built a context with an available engine and asserted a hint-free prompt is now asserting the bug.

- [ ] **Step 6: Commit**

  ```bash
  git add src/rudra/subagents/build.py tests/decide/test_skill_candidates.py tests/decide/test_preselect_wiring.py
  git add -f docs/superpowers/plans/2026-12-24-open-237-skill-candidates.md
  git commit -m "fix(decide): list skill candidates through the backend (OPEN-237)"
  ```

### Task 3: Live verification on Vaayu, then close the row

Nothing is done on unit tests alone (`TODO.md` rule 4).

**Files:**
- Create: `scripts/evidence/open237-<timestamp>/` (written by the harness).
- Modify: `TODO.md` (delete the OPEN-237 row and its queue line).

- [ ] **Step 1: Check that Vaayu answers.** In a project configured for Vaayu (for example `~/rudra-ab/probe`, whose `.rudra/config.toml` uses `provider = "vaayu"`, `base_url = "https://a.taila2bfc0.ts.net/v1"`, `model = "vaayu"`), run `<repo>/.venv/bin/rudra models test`. If it fails, stop and wait. Do not use another provider.

- [ ] **Step 2: One run from the fix branch**

  ```bash
  RUDRA_BASELINE_BASE_URL="https://a.taila2bfc0.ts.net/v1" \
    .venv/bin/python scripts/measure_baseline.py --label open237 --repeat 1 \
    --rudra-bin "$PWD/.venv/bin/rudra"
  ```
  The harness defaults `base_url` to `http://localhost:8000/v1` (`scripts/measure_baseline.py`, `RUDRA_BASELINE_BASE_URL`), hence the variable. Leave `RUDRA_BASELINE_STABLE_PROMPT_HEAD` unset: the harness then renders the shipped default (OPEN-205).

- [ ] **Step 3: Read the FULL debug log, not the evidence slice.** The slice in `scripts/evidence/` keeps only `model_call`, `notice` and `prompt` rows (`scripts/README-baseline.md`), so decision records are only in `scripts/out/baseline-open237-<ts>-run0-archive/debug-*.jsonl`. Pass if all of these hold:
  - `grep -c '"question_id": "skills_topk"'` equals the number of `"kind": "subagent_done"` records whose `"role"` is `coder` or `tester`.
  - The first `"kind": "prompt"` record of each coder and tester invocation has `## MOST RELEVANT SKILLS` in its `tail_text`.
  - `grep -c skill_candidates_empty` is `0`.
- [ ] **Step 4: Record, don't gate:** the number of `tool_call` records for `read_file` whose path starts with `/skills/`, by role. That is Review Focus item 5. Write it into the commit message.

- [ ] **Step 5: Close the row.** Delete the OPEN-237 row and its line under "Filed, not yet ordered" in `TODO.md`. Commit with the evidence directory and the three numbers from Step 3:

  ```bash
  git add TODO.md scripts/evidence/open237-*
  git commit -m "docs(todo): close OPEN-237 with live evidence"
  ```

## Not in scope

- **OPEN-257**: no laya gate checks that its input fits laya's budget, and a clipped state is acted on as if read whole. That is a separate row, waiting on the owner. (OPEN-238, now closed, made the clip visible: every `decision` record carries laya's own `state_tokens`, `state_tokens_dropped` and `truncated`.)
- **Changing which skill, tool or MCP definitions the prompt carries.** A separate design is in progress; this plan only makes the existing hint path work. That design needs a correct candidate list too, so this fix comes first either way.
- The stale docstring at `subagents/build.py::_turn_message_for`, which says `stable_prompt_head` is off "(default)". The shipped default is `True` (`config/schema.py:222`). Leave it unless a task touches it.
