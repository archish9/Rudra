# 4. CLI Reference

Everything `rudra` accepts. It's a short list — that's deliberate.

- [Running a task](#running-a-task)
- [Interactive mode](#interactive-mode)
- [`rudra models test`](#rudra-models-test)
- [`rudra init`](#rudra-init)
- [`rudra config`](#rudra-config)
- [`rudra doctor`](#rudra-doctor)
- [`rudra verify`](#rudra-verify)
- [Global flags](#global-flags)
- [Exit codes](#exit-codes)
- [`rudra skills`](#rudra-skills)
- [`rudra mcp`](#rudra-mcp)
- [`rudra memory`](#rudra-memory)
- [`rudra decide`](#rudra-decide)
- [`rudra log`](#rudra-log)
- [`rudra audit`](#rudra-audit)
- [Commands that no longer exist](#commands-that-no-longer-exist)

---

## Running a task

```bash
rudra "<what you want>"
```

No subcommand, no mode to pick. Describe the outcome. Rudra settles what it needs to know, decides how to build it, shows you the plan, and writes the files once you approve.

```bash
rudra "write a Python CLI that reverses a string"
rudra "create a Rust command-line tool that formats JSON, using clap and serde_json"
rudra "build an Express API with a /health endpoint and a Jest test"
```

Quotes are optional but recommended — without them the shell may eat characters:

```bash
rudra write a hello world script     # works
rudra "write a hello world script"   # safer
```

**Say what you want, not which files to create.** Rudra plans in units of *work* — "write a CSV parser that handles quoted commas" is a task; "parser.py" is not — and it decides the layout itself, recording why. Naming a file is still useful when you actually care which one it is:

```bash
rudra "write wordcount.py: an argparse CLI counting lines, words, characters"
```

**Answer its questions.** When something matters and cannot be inferred, Rudra asks — in one batch, up to `[agent] max_questions` for the whole run — and remembers the answers in `.rudra/facts.json` for next time.

Rudra supports Python, Rust, Node, React/Next.js, and Angular projects, and works in both empty folders and existing repositories.

---

## Interactive mode

```bash
rudra
```

Starts a session with no task. Type requests as you go.

```
rudra> write a CSV parser in parser.py
✓ Done

rudra> /tree
parser.py

rudra> /exit
```

| Command | Does |
|---|---|
| `/help` or `/commands` | List available commands |
| `/tools` | List the tools each agent can call (name, agents, one-line gloss) |
| `/skills` | List the skills, whether each is enabled, and where it is applied |
| `/mcp` | List configured MCP servers and the meta-tools that reach them |
| `/tree` | Print the project file tree |
| `/continue` or `/resume` | Work the tasks the last run left pending — the REPL's [`--continue`](#--continue) |
| `/exit` or `/quit` | Leave |

`/tools`, `/skills` and `/mcp` are **discovery**: they list what Rudra can do.
You do not invoke an agent's tool by typing it — the model calls tools while
working. `/tools` and `/skills` read the live registries, so they reflect your
actual build; see [Tools](11-tools.md) and [Skills](12-skills.md).

`exit` and `quit` work without the slash, and so do `continue` and `resume` —
the whole line, so `continue the auth work` is still a request. Pressing `Esc`
three times also quits.

**A new request over unfinished work asks first.** When the last run left
tasks `pending` and you type a new request, the REPL asks before planning
anything:

```
2 unfinished tasks from build a JSON parser
Continue them, or replace them with this request?
  ❯ Continue (c) work the unfinished tasks; this request does not run
    Replace (r) plan this request; the unfinished tasks are set aside
    Cancel (x) do neither
```

`Esc`, Ctrl-C and a closed input are **cancel**, never replace. Replacing keeps
a copy of the old tasks in `.rudra/run/ledger.previous.json`. The question is
not asked in plan mode (`--plan`), which leaves every plan pending by design,
or when stdin is not a terminal — there the request is planned and the old
tasks are set aside with a warning, as a single-shot run does.

### Typing in the REPL

| Key / syntax | Does |
|---|---|
| `↑` / `↓` | Walk your history for this project. Kept in `.rudra/run/repl_history` |
| `Tab` after `/` | Complete a command |
| `Tab` after `@` | Complete a project file path |
| `@path/to/file.py` | Refer to a file. Expands to the plain path before the request is sent, and is left alone when no such file exists — so `bob@example.com` stays an email address |
| trailing `\` | Continue on the next line |
| `Ctrl-C` | Stop the current task. The session stays open |

History is per project, because a Rust project's prompts are not a Python project's.

Each request is handled as its own task, and each builds a fresh agent — so nothing accumulates between turns and there is no `/compact` to run. Deep multi-turn memory across requests is still being built — see [Project Status](08-project-status.md).

---

## Stopping a run

Press **Ctrl-C once**. Rudra stops at the end of the current task rather than
mid-write:

- the task being worked goes back to `pending` in `.rudra/run/ledger.json`
- the ledger is saved, and the token and timing report still prints
- the reviewer and the AGENTS.md summary are skipped — both are model calls, and you are not waiting through two more inferences to be told you succeeded in stopping
- single-shot exits `130`; the REPL returns to its prompt

Then pick up where it stopped:

```bash
rudra --continue
```

**Press Ctrl-C twice** (within two seconds) to leave immediately, without
waiting for the current task. Use it if the first press does not seem to
take — a cancel that itself hangs should not need a second terminal.

> **Before v0.2.1 this lost work.** Ctrl-C killed the process wherever it
> was, leaving the interrupted task marked `in_progress` — and `--continue`
> skips `in_progress` on purpose, so that one task was never retried and
> nothing said so.

---

## `rudra models test`

Checks that every configured model is reachable and can call tools.

```bash
rudra models test
rudra models test --role planner
```

| Flag | Does |
|---|---|
| `--role ROLE` | Test one role only. Default tests `planner` and `coder` |

Output:

```
                              Model check
┏━━━━━━━━━┳━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━┳━━━━━━━┳━━━━━━━━━┳━━━━━━━━┓
┃ Role    ┃ Provider ┃ Model     ┃ Construct ┃ Reach ┃ Tools ┃ Latency ┃ Ctx    ┃
┡━━━━━━━━━╇━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━╇━━━━━━━╇━━━━━━━━━╇━━━━━━━━┩
│ planner │ ollama   │ qwen3:32b │ ok        │ ok    │ ok    │ 2.4s    │ 131072 │
│ coder   │ ollama   │ qwen3:32b │ ok        │ ok    │ ok    │ 2.6s    │ 131072 │
└─────────┴──────────┴───────────┴───────────┴───────┴───────┴─────────┴────────┘
Latency is one tool-call round trip. A run makes hundreds. Multiply.
```

| Stage | Proves | Network? |
|---|---|---|
| **Construct** | Config is valid, provider known, key variable present, package installed | No |
| **Reach** | The model answers | Yes |
| **Tools** | The model emits a real tool call | Yes |
| **Latency** | How long that tool call took, in seconds — `-` when the probe never got that far | Already made |
| **Ctx** | The context window in effect | No |

**Latency** times the **Tools** call, not the **Reach** one: it is the shape
of call an agent actually makes, and being the second call it is not paying
connection setup. Both calls were already being made, so the number is free.
A failed stage reports `-` rather than an elapsed time — how long a
connection took to refuse is the error's number, not the model's.

Two probe calls is not a benchmark. What it ranks is endpoints; what turns
that into a run's wall clock is the call count, which the end-of-run
`Tokens:` panel reports as `s/call` per role. See [Configuration → Which
role to change first](02-configuration.md#which-role-to-change-first).

The stages are reported separately because they fail independently. A green **Reach** with a failed **Tools** means your connection is perfect and the model simply can't drive Rudra — a distinction a single pass/fail would hide.

When something fails, the cell shows the error in place:

```
│ planner │ openai_com │ nvidia/... │ ok │ Error code: 429 - Rate limit    │ skipped │ 131072 │
│         │ patible    │            │    │ exceeded: free-models-per-day.  │         │        │
```

Read that as: configuration is correct, the quota is spent. Later stages are skipped once one fails.

---

## `rudra init`

Writes a commented `.rudra/config.toml` and creates the `.rudra/` directory
layout.

```bash
rudra init                  # project config
rudra init --global         # ~/.config/rudra/config.toml instead
rudra init --force          # overwrite an existing file
```

Refuses to overwrite without `--force`, so it is safe to re-run.

---

## `rudra config`

Read-only inspection of the effective configuration.

```bash
rudra config list                       # every value, with the layer that set it
rudra config list --role planner        # one model role
rudra config get model.planner.model    # one value
```

`list` prints a `Source` column — `builtin`, `user`, `project`, `env`, or
`cli`. When a setting isn't taking effect, that column tells you which layer
overrode it.

There is no `config set`; edit `.rudra/config.toml` in your editor. The
reasoning is in [Configuration](02-configuration.md).

---

## `rudra doctor`

Checks the whole setup and prints one table. It changes nothing.

```bash
rudra doctor              # includes a live model check
rudra doctor --offline    # skip the network, check everything else
rudra doctor -d PATH      # check another project
```

| Row | What it tells you |
|---|---|
| `project`, `config (user)`, `config (project)`, `.env` | Which folder is checked and which config files were found |
| `.rudra layout` | Whether `rudra init` has been run here |
| `.mcp.json`, `mcp: <name>` | Whether the file parses, and whether each server's command is on `PATH`. Servers are **not started** — `rudra mcp test` does that |
| `stale checkpoints.db` | Only shown when an old, unused file is left over. Safe to delete |
| `memory` | How many memories this project holds, or `fail — unreadable` when the store cannot be opened |
| `memory model` | Whether the ~80 MB embedding model has been downloaded |
| `mempalace config` | Only shown when you have `~/.mempalace/config.json`: it is deliberately ignored |
| `memory export` | Whether a markdown copy exists in `.rudra/memory/export/` |
| `ripgrep` | Whether `rg` is on `PATH`. Without it, searches fall back to a slower Python search |
| `deepagents` | Installed versus pinned version |
| `permissions` | The mode (`ask`, `auto`, `plan`), how many allow and deny rules you have, and whether any built-in deny rule is switched off with `floor_disable` |
| `context window` | Whether every role sets `context_tokens`. A missing one changes when tool results are moved out of context, when summarization triggers, and how much memory is recalled |
| `shell` | Whether the `execute` tool exists, and whether `--auto` may run commands |
| `laya` | Whether the decision model is installed for your platform. See [laya](16-laya.md) |
| `model (<roles>)` | One row per distinct endpoint: reachable, and able to call tools. Skipped with `--offline` |

Skills are not checked here. Use [`rudra skills validate`](#rudra-skills).

It exits **1** when any row reads `fail` or `error`, so it works in a setup
script. `warn` and `-` are not failures, and neither is a missing `.rudra/`
layout, which is what an uninitialised project looks like.

---

## `rudra verify`

Runs the deterministic verification gate over the project — syntax, lint,
typecheck, tests, and a stub scan. No model is involved.

```bash
rudra verify                        # the files git reports as changed
rudra verify --all                  # every source file in the project
rudra verify --changed src/a.py     # name files explicitly (repeatable)
rudra verify --json                 # machine-readable
```

| Flag | Means |
|---|---|
| `-d`, `--project-dir PATH` | Project to verify. Defaults to the current directory |
| `--all` | Scan every source file, not just what git reports as changed |
| `--changed PATH` | Scope the stub scan to these files. Repeatable |
| `--json` | Machine-readable output instead of the table |

`--all` and `--changed` are mutually exclusive.

| Exit code | Means |
|---|---|
| `0` | Passed. The verdict still names any stage that produced no judgement |
| `1` | A blocking stage failed — syntax, typecheck, test, or stubs |
| `2` | Something needs you: a denied command, a missing tool, or an internal error |

Lint never fails a task. It is reported in full and ignored by the verdict.

Stages that run commands go through the permission gate as `execute`, so under
`--auto` without `--allow-shell` — and under `mode = "ask"` with no terminal —
they are denied and the run exits `2`.

See [Verification](10-verification.md) for the stages, the outcomes, and the
per-stack install matrix.

---

## Global flags

| Flag | Short | Does |
|---|---|---|
| `--project-dir PATH` | `-d` | Work in that directory instead of the current one |
| `--verbose` / `--no-verbose` | `-V` | Raise or lower the run trace. See [What the trace shows](#what-the-trace-shows) |
| `--stream` / `--no-stream` | | Stream the model's prose token by token, and send `stream: true` on the wire. `--stream` also implies `--verbose` for that run; `--no-stream` turns streaming off for one run |
| `--debug` / `--no-debug` | | The complete run log at `.rudra/run/logs/debug-<id>.jsonl`. **On by default** — `--no-debug` skips it for one run, `[agent] debug_log = false` for good |
| `--version` | `-v` | Print the version and exit |
| `--auto` / `--yolo` | | Approve every file operation without prompting |
| `--allow-shell` | | Let `--auto` run commands too. Off by default |
| `--allow-mcp` | | Let `--auto` call MCP tools too. Off by default |
| `--plan` | | Show the plan — the facts Rudra established and the tasks it declared — then stop. Writes nothing, runs nothing |
| `--continue` / `--resume` | | Work the remaining tasks from the last run instead of planning afresh |
| `--help` | | Show help |

### What the trace shows

Every agent prints what it is doing while it does it — the planner, the
coder, the tester and the reviewer alike. One line per tool call, per
result, per error:

```
[coder] → [4] CALL write_file  {'file_path': 'parser.py'}
[coder] ✓ [5] write_file: Wrote parser.py
[coder:task:1] ✗ [9] ERROR from execute:
Error: pytest exited 1
```

The tag names the agent. A tag like `[coder:task:1]` means the line came
from inside a subagent that agent delegated to.

Three levels, and the flag picks one:

| You type | Level | You see |
|---|---|---|
| `--no-verbose` | quiet | Errors only |
| *nothing* | normal | Tool calls, results and errors, truncated |
| `--verbose` | verbose | The above, plus the model's prose and untruncated payloads |

Nothing typed consults `[agent] verbose` in your config, which ships
`false`. Setting it `true` makes `--verbose` the default for that project.

> **Before v0.2.1 the coder, tester and reviewer printed nothing at all.**
> A run showed planning, then went quiet for however long the work took.
> If you remember that, this is what changed.

### Reading a past run

Every run writes a transcript to `.rudra/run/transcripts/<run-id>.jsonl`,
whether or not you asked for one. Replay it:

```bash
rudra log                    # which runs are recorded?
rudra log --last             # replay the most recent
rudra log --run 450541f6cf10 # replay one by id
rudra log --last --role coder   # only what the coder did
```

The replay goes through the same renderer the live run used, so it shows
what you saw — including the lines that scrolled past. The newest 20 runs
are kept; older ones are pruned automatically.

Payloads over 2000 characters are truncated in the record with a `… +N chars`
marker. The transcript is for reading afterwards, not for feeding back to a
model: `rudra --continue` works from the ledger and never replays a
conversation.

### Reporting a bug

The log is already there — every run writes one, with no flag:

```bash
ls -t .rudra/run/logs/debug-*.jsonl | head -1
```

One JSON object per line, covering the trace, Rudra's internal log records,
and any traceback. It is the **complete** record: every event regardless of
what `--verbose` was set to, payloads uncapped. That is what separates it
from the transcript, which is filtered to the trace level and capped at
2000 characters per payload.

One file per run, newest 20 kept. `--no-debug` skips it for a single run;
`[agent] debug_log = false` turns it off permanently. Read it before
posting it — it contains file paths and whatever your model wrote.

A copy is kept outside the project, because everything above is deleted
with it: at the end of each run `debug-<id>.jsonl`, `usage.json`,
`ledger.json`, `facts.json`, `verify.log`, `permissions.jsonl`, `tests.log`
and the transcript are archived to
`~/.local/state/rudra/runs/<project>/<run-id>/` — `$XDG_STATE_HOME/rudra/runs/`
where that is set — beside a `meta.json` naming the project path, the run
id, the platform and Python it ran on, the permission mode, and the
provider, model, `base_url` and output cap of each role. The same `meta.json` is written
into `.rudra/run/logs/` when the run starts, so the folder you would attach
to a bug report says what produced it. The API key is never recorded and
`config.toml` is never copied. Retention is per project:
the newest 20 runs, and never more than 2 GiB of them, whole runs dropped
rather than files truncated. `[agent] run_archive = false` turns it off.

```bash
rudra "add error handling" -d ~/projects/api
rudra "refactor the parser" --verbose
```

`--project-dir` decides which `.env` **and** which `.rudra/config.toml` are read, so a project's configuration follows the project rather than your shell's location.

> **`--auto` skips the approval prompts; `--allow-shell` is separate on purpose.** File operations are confined to your project whatever the model asks; a shell command is not. In an unattended run nobody reads the command first, so commands stay off until you say otherwise. See [Permissions](09-permissions.md#running-unattended).
>
> **This also means `--auto` alone runs no tests.** Rudra's `run_tests` is a shell command underneath and is gated the same way, so an unattended run without `--allow-shell` writes code it cannot check. Pair the flags when you want it to verify its own work.

> **`--allow-mcp` is the same idea for MCP servers.** An MCP server is a separate program Rudra does not confine, so unattended runs refuse MCP calls until you opt in — with the flag, or `[mcp] mcp_in_auto = true`. Naming one tool in `[permissions] allow` (`call_mcp_tool:kala__system_status`) is also consent, for that tool only. See [MCP](14-mcp.md#5-controlling-what-a-server-may-do).

> **The default mode needs a terminal.** `mode = "ask"` prompts before each write, so piped or redirected stdin exits `2` immediately rather than hanging. Use `--auto` for scripts.

### `--continue`

```bash
rudra --continue
```

Picks up where the last run in this directory stopped. It reads
`.rudra/run/ledger.json`, skips planning entirely, and hands the remaining
tasks straight to the coder — no clarifying questions, no re-architecting, no
replay of the previous conversation.

```
Resuming: 4 done · 3 pending · 0 blocked
```

**You don't need to retype the request.** The ledger records what it was
planned for, and `--continue` on its own reuses it.

**What resumes and what doesn't:**

| Task state | On `--continue` |
|---|---|
| `pending` | Worked. This is the point of the flag |
| `in_progress` | Not resumed — the process died mid-task, and the coder's partial work is already on disk for the next attempt to see |
| `blocked` | Not retried. It failed the same way twice, or used its whole fix budget, so repeating it as it was spends tokens to reach the same place. To give a task that was still converging more attempts, raise `[agent] max_fix_attempts` and run the request again — see *A task says `3 attempts exhausted`* in [06-troubleshooting.md](06-troubleshooting.md) |
| `done` · `dropped` | Finished. Left alone |

Attempt counts carry across — the ledger keeps what each task has already
cost — but `[agent] max_fix_attempts` is a budget **per run**, so a resumed
task gets a full one again. It has to: a run that stopped mid-task usually
stopped on something outside the task, and the resume exists because you have
since fixed it. Before this, a task the run stopped on its last attempt came
back with nothing left, so `--continue` marked it blocked without running the
coder at all.

**It refuses rather than guessing.** Four cases, each exiting `2` with a
sentence:

```
Cannot continue: no previous run to continue — .rudra/run/ledger.json does not exist.

Cannot continue: that is a different request from the one this plan was built for.
  planned for: build a small JSON config loader with tests
  you asked:   build a YAML parser instead
  Run it without --continue to plan afresh, or drop the prompt to continue the original.

Cannot continue: nothing pending — 7 of 7 task(s) finished. There is nothing left to continue.

Cannot continue: nothing pending — 3 done, 2 blocked. A blocked task failed the
same way twice, so continuing would repeat it; change the request instead.
```

Every one of those lands *before* Rudra builds an agent or reads your API key,
so a mistaken `--continue` costs nothing.

`--resume` is an alias. There is only one thing to resume, so there is only one
behaviour behind both spellings.

**In the REPL, type `continue`** (or `/continue`). It is the same resume with
the same refusals, and a refusal returns you to the prompt. Before v0.2.1 the
REPL had no resume: `continue` was planned as a new request, and the pending
tasks it was meant to resume were set aside.

> **What is resumed is the task list, not the conversation.** Rudra deliberately
> does not replay the previous transcript: a stable per-project thread would
> make every run inherit every earlier run's history and steadily crowd out the
> context window. What an interruption actually costs you is finished work, and
> the ledger is the record of that.

> **`--dry-run` was removed in v0.2.1.** It had never previewed anything — it exited before the planner ran and reported success, so a script using it believed it had inspected something. Passing it now fails with exit 2 and points here. Use `--plan`, which really does run the planner, show the facts and tasks it settled on, and write nothing.

---

## Exit codes

| Code | Means |
|---|---|
| `0` | Success |
| `1` | Something failed |
| `130` | You pressed Ctrl-C. `128 + SIGINT`, the shell convention — a wrapper script can tell "the user stopped it" from "it failed" without reading the output |
| `2` | `mode = "ask"` was set but stdin is not a terminal — nothing ran. Also a `--continue` that cannot proceed. For `rudra verify`, also a denied command, a missing tool, or an internal error |

If a model call fails and cannot be retried, Rudra exits `1` even though earlier files were written successfully. Nothing is lost: tasks marked `done` in `.rudra/run/ledger.json` genuinely passed the gate, and **`rudra --continue` works the rest**.

`rudra models test` and `rudra doctor` exit `1` when a check fails, which makes them usable in a setup script.

---

## `rudra skills`

Inspect and validate the skill library. See [Skills](12-skills.md) for what
skills are and how to write one.

```bash
rudra skills list          # every skill, its source, whether it is in the prompt
rudra skills validate      # would these skills actually load?
rudra skills validate PATH # check one directory
rudra skills rebuild       # re-render the bundled cache, drop stale copies
```

`validate` exits **1** if any skill would fail to load, naming each one. That
matters because the loader skips a malformed skill *silently* — without this
command, a typo means a skill that never loads and never explains itself.

`list` marks a skill `invalid` rather than claiming it is in the prompt, and
marks `shadowed by project` when a project skill overrides a bundled one.

---

## `rudra mcp`

Attach outside tool servers. See [MCP](14-mcp.md) for what they are and how to use one.

```bash
rudra mcp add kala -- npx -y -p kala-mcp@0.3.0 kala-mcp   # a local program
rudra mcp add api --url https://mcp.example.com/mcp       # a hosted one
rudra mcp list                                            # what's configured
rudra mcp test                                            # start each one, list its tools
rudra mcp remove kala
```

Everything after `--` in `add` is the command that starts the server. The name you give
(`kala`) becomes the prefix on that server's tools: `kala__verify`.

`add` and `remove` edit `.mcp.json` in your project root — the same schema Claude Code
uses, so an existing config pastes in unchanged. Edit it by hand if you prefer.

`test` actually starts each server and asks what it offers:

```
│ kala   │ ok     │ 8 tools: system_status, verify, explain, …  │
│ ghost  │ fail   │ FileNotFoundError: 'ghost-server'           │
```

It exits **1** if any server fails, so it works in a setup script. `rudra doctor` reports
the same servers without starting them — it only checks that each command exists on
`PATH`.

---

## `rudra memory`

What this project has learned, across runs. **[Memory](15-memory.md)** is the full
guide: what gets stored, how it reaches the model, and what happens when it breaks.

```bash
rudra memory list                      # everything, newest first
rudra memory list --room decisions     # one room
rudra memory list --added-by agent     # only what a model chose to record
rudra memory search "package manager"  # by meaning, not by keyword
rudra memory export                    # markdown copy into .rudra/memory/export/
rudra memory import .rudra/memory/export
rudra memory forget --added-by agent   # prune. irreversible
```

`list` and `search` both show who recorded each memory:

```
┃ Room      ┃ By    ┃ Recorded   ┃ Memory                                     ┃
│ tasks     │ rudra │ 2026-08-19 │ Completed: implement the farewell function │
│ decisions │ rudra │ 2026-08-19 │ farewell_tests_location = test_greet.py …  │
```

**`rudra` means Rudra recorded it** from a task that actually finished, with the file
list taken from git. **`agent` means a model decided it was worth keeping.** They are
different kinds of claim, which is why `forget` can target one and not the other.

`forget` requires a target — bare `rudra memory forget` is an error, not a synonym for
`--all`. It prints what it will delete, then asks. With no terminal attached it exits
**2** rather than prompting into the void; pass `--yes` for scripts.

`export` writes one markdown file per room, readable and diffable:

```markdown
<!-- rudra-memory added_by=rudra filed_at=2026-08-19T21:43:38 -->
Completed: implement the farewell function in greet.py. Files: greet.py, test_greet.py.
```

`import` reads that tree back exactly — same rooms, same authors. Importing twice is
safe; memories are content-addressed, so a repeat is an update rather than a duplicate.

---

## `rudra decide`

Calibration for laya, the small decision model. **[laya](16-laya.md)** is the full
guide: what it decides, why calibration matters, and the PyTorch requirement.

```bash
rudra decide status           # which backend is active, which decisions are calibrated
rudra decide fit              # learn calibration from your archived runs
rudra decide fit --runs PATH  # fit from a different archive root
```

`fit` reads the run archive (`$XDG_STATE_HOME/rudra/runs/` — every project on this
machine) and writes `calibration.json` to `$XDG_STATE_HOME/rudra/calibration/`.
Calibration is **per machine**, never per project, and never committed. Fitting needs
PyTorch; loading the result does not.

A decision with too few labelled rows stays **zero-shot**, and `fit` writes nothing at all
when no decision could be calibrated — it never invents a number. Its output table gives the
row count and verdict for each decision.

With `[decide] auto_fit = true` (the default), the same fit runs at the end of a run once
at least 5 new runs have been archived since the last one, provided PyTorch is installed.
On Apple Silicon's MLX build that means running `fit` by hand once — see
[laya](16-laya.md).

When laya is not installed or `backend = "off"`, both commands say so and do nothing.

---

## `rudra log`

Replay a past run's trace, rendered exactly as it was shown live.

```bash
rudra log                     # list this project's recorded runs
rudra log --last              # replay the most recent one
rudra log --run <id>          # replay one run
rudra log --last --role coder # only one agent's lines (planner, coder, tester, reviewer)
```

It reads `.rudra/run/transcripts/`, which keeps the newest 20 runs. Payloads were capped at
2000 characters when they were written. The complete record is
`.rudra/run/logs/debug-<id>.jsonl`.

It exits **1** when the project has no transcripts or the `--run` id is unknown, and lists
the known runs in that case.

---

## `rudra audit`

Show what the permission gate blocked, what you rejected, and what it allowed.

```bash
rudra audit                   # the last run in this project
rudra audit --run <id>        # one run (the id rudra log lists)
rudra audit --all             # every recorded decision, grouped by run
```

It reads `.rudra/run/logs/permissions.jsonl`. Each blocked or rejected call is listed with
its time, tool and argument, and a blocked call also shows the rule that fired: "blocked by
your rule" for one of yours, "blocked by built-in rule" for the floor. When an `execute:`
allow rule of yours missed a blocked or rejected command only as written, two lines under it
name the rule (`allow rule not matched:`) and say `write the rule this way if this is the
command you meant:`, followed by the command as Rudra logged it. Approvals and allowed
calls are counted per tool. Decisions from `rudra verify`, and from Rudra versions that did
not yet record a run id, are not part of any run and appear only under `--all`. A line that
cannot be read is skipped and counted. It creates nothing and needs no model.

It exits **0** when it printed a report or there was nothing to report, and **1** when the
`--run` id is unknown (it lists the ten newest runs) or the log cannot be read.

---

## Commands that no longer exist

Earlier versions documented `build`, `chat`, `fix`, `edit`, `review`, `suggest`, `resume`, and `watch`. **None of them exist.** Use a plain prompt instead:

| You wanted | Do this |
|---|---|
| `rudra build "..."` | `rudra "..."` |
| `rudra chat` | `rudra` |
| `rudra fix "..."` | `rudra "fix: ..."` |
| `rudra edit file.py "..."` | `rudra "in file.py, ..."` |
| `rudra review` | Not available yet — see [Project Status](08-project-status.md) |
| `rudra suggest "..."` | Not available yet |
| `rudra resume` | Not available yet |
| `rudra watch` | Removed |

The single-prompt interface is the design: describe the outcome, let Rudra decide the approach.

---

**Next:** [How It Works](05-how-it-works.md) · [Troubleshooting](06-troubleshooting.md)
