# 7. Development

For working on Rudra itself.

- [Setting up](#setting-up)
- [Running tests](#running-tests)
- [Linting and formatting](#linting-and-formatting)
- [Project layout](#project-layout)
- [Testing against a real model](#testing-against-a-real-model)
- [House rules](#house-rules)
- [Adding a provider](#adding-a-provider)
- [The gate before you push](#the-gate-before-you-push)

---

## Setting up

```bash
git clone https://github.com/archish9/Rudra.git
cd Rudra
uv sync
```

`uv sync` creates `.venv` and installs everything in `uv.lock`, including the dev
tools. Then activate it, or prefix commands with `.venv/bin/`:

```bash
source .venv/bin/activate
```

**Then install `laya`, or `rudra` will not run.** It is a required sidecar that is
deliberately **not** in `uv.lock` (`laya-mlx` pins NumPy below 2 and `laya`
pulls PyTorch, neither of which belongs in everyone's install), so `uv sync` does
not bring it and `RudraAgent.run()` stops the run before planning without it
(`agent/main_agent.py` → `require_laya`):

```bash
uv pip install laya-mlx        # Apple Silicon
uv pip install laya            # Linux, Windows, Intel Mac
```

**And every later plain `uv sync` uninstalls it again** — it is not in the lock, so
a sync treats it as extraneous and you will see `- laya-mlx==…` in the output.
Resync with `uv sync --inexact`, or `scripts/dev-sync.sh`, which also reinstalls
laya if it has gone missing. [laya](16-laya.md) has the full story, and
[Getting started](01-getting-started.md#keeping-laya-installed-across-updates)
covers it per install method.

Rudra targets **Python 3.12+**. **There is no CI** — see
[The gate before you push](#the-gate-before-you-push); for 3.13 see
[Testing on Python 3.13](#testing-on-python-313).

Install is editable, so source edits take effect immediately. Reinstall only after changing dependencies or entry points in `pyproject.toml`.

---

## Running tests

```bash
PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest -q
```

```
4994 passed, 3 skipped
```

Two of the skips are live tests, which need a real model — see [below](#testing-against-a-real-model).
The third is `tests/decide/test_laya_torch_contract.py`, which needs the torch build of laya
(`laya`). The count was taken on Apple Silicon with `laya-mlx` and its model installed. Without
them, `tests/decide/test_truncation_record.py::test_real_laya_reports_what_it_dropped` skips too;
with the torch build, the contract test runs.

**The `PATH=` prefix is load-bearing for a whole-suite run.** A bare
`.venv/bin/pytest -q` fails
`tests/test_stacks.py::test_the_two_halves_agree_about_which_python_is_rudras`,
which checks that `stacks/detect.py` (which picks the interpreter) and
`permissions/env.py` (which builds the environment it runs in) agree, both via
`compat/own_interpreter.py`. Its second assertion needs `.venv/bin` on `PATH` to
have something to strip. It is an environment artifact, not a regression. Do not
reach for `uv run pytest` instead: that reconciles against `uv.lock` and
uninstalls laya (see [Setting up](#setting-up)).

Useful variations — the first two select a subset that does not include that
test, so they need no prefix; `-x` runs the whole suite and does:

```bash
.venv/bin/pytest tests/test_llm_factory.py -v      # one file, verbose
.venv/bin/pytest -k "provider" -v                  # by name
PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest -x   # stop at first failure
```

Coverage:

```bash
uvx coverage run -m pytest -q
uvx coverage report --include="src/*"
```

Coverage is reported but not enforced. The orchestration loop in `agent/main_agent.py` is deliberately under-tested because it's slated for replacement — tests written against it now would be written only to be deleted.

---

## Linting and formatting

[Ruff](https://docs.astral.sh/ruff/) handles both.

```bash
.venv/bin/ruff check src/ tests/           # lint
.venv/bin/ruff check --fix src/ tests/     # lint and autofix
.venv/bin/ruff format src/ tests/          # format
.venv/bin/ruff format --check src/ tests/  # check without changing
```

Both must be clean before anything commits. **There is no CI and none is
planned** — pull requests are not accepted (see `CONTRIBUTING.md`), so a
`pull_request` gate would guard nothing.

### Run the gates before you push

**Nothing runs them for you.** There is no CI, and there is no `pre-push` hook:
one existed and was deleted deliberately in `db453b6` (2026-10-14). Its own
header said it was there to mirror `.github/workflows/ci.yml`, which was deleted
too, so the hook was mirroring a file that no longer existed. **You run these
three by hand, and nothing checks you if you don't:**

```bash
.venv/bin/ruff check src/ tests/           # must print "All checks passed!"
.venv/bin/ruff format --check src/ tests/
PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest -q
```

Say the trade out loud, because it is yours to make: a push is checked by
**nothing**. There is no second line of defence, and every green result this
project has recorded was a human typing those three commands.

**Why the `PATH=` prefix, and why not `uv run`.** Both spellings are load-bearing
and neither is decoration:

- `uv run pytest` reconciles the environment against `uv.lock` first, and
  **`laya` is deliberately not in the lock** (it is a required sidecar installed
  out of band — see `CLAUDE.md` §3 and §9), so `uv run` and plain `uv sync`
  **uninstall it** and leave `rudra` stopping at its run-entry gate.
- A bare `.venv/bin/pytest -q` or `.venv/bin/python -m pytest` fails
  `tests/test_stacks.py::test_the_two_halves_agree_about_which_python_is_rudras`,
  which checks that `stacks/detect.py` (which picks the interpreter) and
  `permissions/env.py` (which builds the environment it runs in) agree, both
  via `compat/own_interpreter.py`. Its second assertion needs `.venv/bin` on
  `PATH` to have something to strip. It is an environment artifact, not a
  regression.

The lesson `uv run` was originally there for is still true: a `.venv` built up
incrementally drifts from the lockfile, and a drifted `.venv` reports failures
that have nothing to do with the code you changed — which is how two real defects
reached `main` while the local suite was red for unrelated reasons. Resync before
debugging a failure that looks unrelated to your change, but resync the way that
keeps the sidecar:

```bash
uv sync --inexact      # or: scripts/dev-sync.sh
```

---

## Project layout

```
src/rudra/
├── cli.py            Typer entry point: main callback, `models`, `config`, `init`, `doctor`
├── config/           Layered configuration
│   ├── schema.py     Dataclasses, DEFAULTS, reserved sections — imports nothing from Rudra
│   ├── layers.py     The five readers; each returns a dict, none knows precedence
│   ├── loader.py     deep_merge + provenance + validate + Config
│   └── template.py   The commented scaffold `rudra init` writes
├── llm/              Model construction — the only place providers are known
│   ├── factory.py    build_model(role) → BaseChatModel
│   ├── providers.py  Per-provider kwarg policy table
│   ├── probe.py      Live checks behind `rudra models test`
│   └── errors.py     Configuration errors, all raised before any network call
├── permissions/      The gate: what agents may do without asking
│   ├── rules.py      PermissionEngine.decide() — pure, the only policy reader
│   ├── floor.py      The three built-in deny rules
│   ├── middleware.py Short-circuits denied calls before the backend sees them
│   ├── interrupts.py Turns "ask" into a deepagents interrupt
│   ├── approval.py   The terminal prompt and the resume loop
│   ├── diff.py       What you see before approving a write
│   ├── audit.py      run/logs/permissions.jsonl
│   ├── grants.py     "always" grants, in memory for the run only
│   └── env.py        The environment commands run with, minus secrets
├── agent/
│   ├── main_agent.py Run setup: backend, gate, the three planner stages, and
│   │                 the plan-approval gate between planning and working
│   └── planner_agent.py  The three staged agents (clarify · architect ·
│                     breakdown), one tool set each via _tools_for_stage
├── facts/            What this project's agents established, and why
│   ├── store.py      Fact{value, why, source} + FactStore. Imports nothing
│   │                 from Rudra; keys are enumerated nowhere in code
│   └── render.py     facts_block() — the same facts into every agent prompt
├── loop/             The agentic loop
│   ├── ledger.py     Task · TaskStatus · Ledger. Pure data plus load/save
│   ├── tools.py      add_tasks · drop_task · read_ledger — typed, agent-facing
│   ├── bounds.py     failure_signature() — no-progress detection
│   ├── plan_view.py  render_plan() and the approve/revise/cancel prompt
│   └── engine.py     plan() · work() · run_loop() · run_task(). The only
│                     module that writes DONE, and only on a passing gate
├── verify/           The deterministic gate: syntax · lint · typecheck ·
│                     tests · stubs. Six outcomes, not two
├── subagents/        coder · tester · reviewer · general-purpose.
│                     build.py is the ONLY assembly path, so every subagent
│                     carries the permission gate
├── middleware/       Behaviour patches applied to agents
├── shell/
│   └── runner.py     run_gated() — the ONLY subprocess call site in Rudra
├── git/
│   └── core.py       Python git API: status, diff, log, branches, auto-branch
├── testing/
│   ├── runner.py     run_tests() → TestResult, the fix loop's input
│   └── parse.py      Per-runner count parsing from real summary lines
├── tools/            EVERY tool the model can call, and nothing else
│   ├── interaction_tools.py  ask_user, record_fact
│   ├── git_tools.py          git_diff — thin wrapper over git/core.py
│   └── testing_tools.py      run_tests — thin wrapper over testing/runner.py
├── skills/           Vendored methodology corpora, indexed by the coder and
│   │                 tester. No planner stage indexes one, deliberately
│   ├── registry.py   BUNDLES · DEFAULT_ENABLED — the one list of what ships
│   ├── bundle.py     Bundle + load_bundle(), one BUNDLE.toml at a time
│   ├── transform.py  render(bundles, enabled, dest) — pure; library/ + active/
│   ├── manifest.py   sha256 manifests. Verifying one IS the freeze rule
│   ├── rudra_tools.py  Rudra's entry in superpowers' platform-adaptation scheme
│   ├── notice.py     Generates the repo-root NOTICE from the registry
│   └── bundles/superpowers/  6.3.0, byte-identical, MIT. Never edit — a test
│                     hashes all 52 files and fails if anyone does
├── stacks/           Language/framework detection
├── filesystem/       Project tree walking
├── context/          Context budgeting and the per-run token tally
├── memory/           Long-term memory (MemPalace) — the only module that
│                     imports it, and lazily
├── mcp/              MCP client and `.mcp.json`, in Claude Code's schema
├── trace/            One event vocabulary, three consumers: the console, the
│                     always-on run log, the transcript
├── telemetry/        The run, sent to a user's own Langfuse project when they
│                     configure keys. One trace per run; off until they do
├── cli_repl.py       The REPL's input layer: history, multiline, completion
├── compat/           deepagents version guards and monkeypatches
└── state/            paths.py (the .rudra/ layout), the session id, and
                      archive.py — the one thing that writes outside the project
```

**Four architectural rules worth knowing:**

*No module outside `rudra/llm/` may import a provider package.* `tests/test_no_direct_provider_imports.py` parses every module with `ast` and fails if one does. Ask for a model with `build_model(role)` instead.

*Configuration precedence lives in exactly one function*, `config/loader.py::deep_merge`, and every value records which layer set it. This shape exists because the two worst config bugs this project shipped were both "which source won?" questions that a per-field `x or y or default` chain structurally cannot answer. Don't reintroduce per-field resolution.

*One place starts a subprocess*, `shell/runner.py::run_gated`. Git and the test runner both go through it, and it asks the permission engine as `execute` with the real command string — which is why `deny = ["execute:git push*"]` covers every git command that changes something without naming it — `rev-parse`, `status`, `log` and `diff` only read, and run with `read_only=True`, ungated — and why the audit log records `…/.venv/bin/python -m pytest`, at its full path, rather than an opaque tool name. A second call site would be a second gate check, and the half that drifts is the security-relevant one.

*Never build a `.rudra/...` path by hand.* Ask `state/paths.py`. `rudra_paths()` is pure; `ensure_layout()` is the only function that creates anything. No agent-facing prompt names a `.rudra/` path at all any more: the ledger and the fact store are reached only through tools, so a path that moves cannot leave a prompt pointing at nothing. `tests/test_rudra_dir_migration.py` asserts that absence.

---

## Testing against a real model

Live tests are skipped by default so CI needs no secrets. Two conditions must both hold: `RUDRA_LIVE_TESTS=1`, and the configured key variable actually set.

```bash
RUDRA_LIVE_TESTS=1 .venv/bin/pytest -m live -q
```

They read your real `.env`, so they test the configuration in front of you. Everything else in the suite is hermetic — config tests clear every `RUDRA_*`/`OLLAMA_*` variable and point `XDG_CONFIG_HOME` at a temp directory, so neither a developer's `.env` nor their personal `~/.config/rudra/config.toml` can change a result. Keep it that way; a test that passes in CI and fails locally is worse than no test.

For a full end-to-end check, run the real thing in a scratch directory:

```bash
cd "$(mktemp -d)"
/path/to/Rudra/.venv/bin/rudra init
$EDITOR .rudra/config.toml          # point it at a reachable model
/path/to/Rudra/.venv/bin/rudra "write hello.py that prints hello world"
python hello.py
```

To prove the config file itself is doing the work rather than an inherited environment variable, run it under `env -i`:

```bash
env -i HOME="$HOME" PATH="$PATH" /path/to/Rudra/.venv/bin/rudra models test
```

With no `RUDRA_*` or `OLLAMA_*` set at all, anything that still works came from `config.toml`. That is exactly how the layered-config work was accepted, and it catches a class of false pass that copying a `.env` into the scratch directory hides.

---

## House rules

Two conventions this project takes seriously.

### Log a bug before fixing it

Add it to `TODO.md` as `PENDING`, with `file:line` evidence, **before** writing the fix. Then fix it. Then mark it `DONE` with the output that proves it.

The point is that the reasoning survives. A fix with no recorded symptom is impossible to re-evaluate later.

### Cite evidence

Any claim about the codebase should point at `file.py:line`. Any claim that something works should show the command and its output. "Tests pass" is not evidence; the pytest summary line is.

`TODO.md` is the live ledger — what's done, what's pending, and why. Read it before starting work.

---

## Adding a provider

The provider table is data, so this is usually one entry in `PROVIDERS` in `src/rudra/llm/providers.py`:

```python
"myprovider": ProviderEntry(
    name="myprovider",
    lc_prefix="langchain_provider_name",
    max_output_kwarg="max_tokens",
    needs_api_key=True,
    supports_timeout=True,
),
```

Fields:

| Field | Meaning |
|---|---|
| `lc_prefix` | LangChain's provider name, used as the `provider:model` prefix |
| `max_output_kwarg` | What this provider calls its output-token cap |
| `context_kwarg` | Server-side context-window argument, if it has one |
| `needs_api_key` | Whether to resolve `api_key_env` |
| `supports_timeout` | `False` if the provider silently ignores `timeout` |
| `extra_kwargs` | Always-on arguments |

Then add tests to `tests/test_llm_providers.py` asserting which kwargs appear **and which don't**. Absence matters as much as presence: a provider that silently discards an argument produces a misconfiguration nothing else catches. That's exactly why `supports_timeout` exists — Ollama accepts `timeout=` and throws it away.

Add the package to `pyproject.toml` dependencies if LangChain needs one.

---

## The gate before you push

**There is no gate.** There is no CI, and there is no `pre-push` hook — nothing
checks a commit but you. Run these three by hand, every time:

```bash
.venv/bin/ruff check src/ tests/
.venv/bin/ruff format --check src/ tests/
PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest -q
```

Neither spelling is arbitrary: `uv run` and plain `uv sync` **uninstall the
`laya` sidecar**, which is required but deliberately outside `uv.lock`, and a
bare `.venv/bin/pytest` fails
`test_the_two_halves_agree_about_which_python_is_rudras` without `.venv/bin` on
`PATH`. See *Run the gates before you push* above for both in full.

**Say the trade out loud, because it is yours to make:** every push is checked by
**nothing**, and so was every push since 2026-10-14. Two things used to stand
here and neither does now. A GitHub Actions workflow was narrowed to pull
requests only; when the project stopped accepting pull requests it could never
fire again, and a workflow that cannot fire tells a reader the repo is checked
when nothing checks it, so it was deleted rather than left as decoration
(`TODO.md` S16.5). A `.githooks/pre-push` hook then ran the three commands above
on every push, and it was deleted in `db453b6` — its header said it existed to
mirror the workflow that had already gone, and the `uv run` it was built around
is now the thing that strips the sidecar. **This section went on claiming that
hook shipped for two months after it was deleted** (OPEN-210); if you want the
gate back, write it against `uv sync --inexact` or a `PATH`-prefixed
`.venv/bin`, not `uv run`.

One thing the workflow used to be credited with is still covered without it:

- **A stray `.env`** — `tests/conftest.py` strips every `RUDRA_*` and `OLLAMA_*`
  variable before each test and refuses to load the repository's own `.env`. That
  fixture exists because a `.env` containing `OLLAMA_NUM_PREDICT=-1` once produced
  ten failures that had nothing to do with the code (`TODO.md` A3.8).

### Testing on Python 3.13

You do not need CI for this, and never did:

```bash
uv run --python 3.13 pytest -q
```

`uv` fetches the interpreter if you do not have it and runs the whole suite on it.
**This is the one place `uv run` is the right tool**, because it is the only way to
get an interpreter you do not have. It costs you laya: `uv run` reconciles against
`uv.lock` first and the sidecar is not in it, so reinstall afterwards with
`scripts/dev-sync.sh` (or `uv pip install laya-mlx`) before running `rudra` again.
Nothing in the suite needs laya, so the run itself is unaffected.

### Two facts worth keeping

`uv sync` installs the package itself before tests run, and
`tests/test_package_version.py` depends on that: it compares `rudra.__version__`
against installed distribution metadata, and an uninstalled source tree reports
`0.0.0+unknown` and fails. (`uv sync --inexact` installs it just the same and
keeps laya, which is why that is the resync spelling throughout this page.)

Live tests never run automatically — no `RUDRA_LIVE_TESTS`, no keys, no network.

---

**Next:** [Project Status](08-project-status.md) · [How It Works](05-how-it-works.md)
