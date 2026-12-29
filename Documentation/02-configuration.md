# Configuration

Rudra reads configuration from five places. Later ones override earlier ones:

| # | Layer | Where |
|---|---|---|
| 1 | Built-in defaults | shipped in the package |
| 2 | User config | `~/.config/rudra/config.toml` (or `$XDG_CONFIG_HOME/rudra/config.toml`) |
| 3 | Project config | `<project>/.rudra/config.toml` |
| 4 | Environment | `RUDRA_*` variables, including anything in the project's `.env` |
| 5 | Command-line flags | `--verbose`, `--auto`, … |

You never have to remember that table, because Rudra will tell you:

```bash
rudra config list
```

Every value comes back with the layer that set it. When a setting isn't doing
what you expect, that column is the answer.

## Getting started

```bash
rudra init          # writes a commented .rudra/config.toml
```

Edit the file, then check it:

```bash
rudra models test   # is the model reachable, and can it call tools?
rudra doctor        # everything else
```

`rudra init --global` writes the user-level file instead. `--force` overwrites
an existing one.

## The file

```toml
[model.default]
# ollama | openai_compatible | anthropic | openai | google
provider    = "ollama"
base_url    = "http://localhost:11434"
model       = "qwen3:32b"
temperature = 0.3

# The NAME of an environment variable holding your key — never the key itself.
# api_key_env = "OPENROUTER_API_KEY"

# Your model's real context window. Rudra uses it for two things: it
# summarises the conversation at 85% of it, and offloads any single tool
# result bigger than 10% of it. Without it both fall back to defaults built
# for very large hosted models, so on a 32k model summarisation never fires
# at all and one pytest transcript can eat a third of the window. Ollama
# also silently truncates at 4096 without it.
# `rudra doctor` tells you which roles are missing it.
# See Documentation/13-context-and-memory.md.
# context_tokens = 32768

[model.planner]
model = "qwen3:32b"

[model.coder]
model = "qwen3-coder:32b"

[agent]
verbose = false
max_fix_attempts = 3
max_questions = 5

[permissions]
mode  = "ask"    # ask | auto | plan
allow = []
deny  = []

[compat]
task_anchor   = false
sandbox_paths = false
```

### Roles inherit

Anything a role omits comes from `[model.default]`. So this:

```toml
[model.default]
provider = "openai_compatible"
base_url = "https://openrouter.ai/api/v1"
api_key_env = "OPENROUTER_API_KEY"
temperature = 0.3

[model.coder]
model = "qwen/qwen3-coder-32b"
```

gives the coder its own model and the shared provider, URL, key, and
temperature — no repetition.

### The five roles

| Role | Used by |
|---|---|
| `default` | Anything without its own section — and the `general-purpose` subagent |
| `planner` | Analyses the task and decides which files to write |
| `coder` | Writes one complete source file at a time |
| `tester` | Writes tests, runs the suite, reports failures |
| `reviewer` | Reads the diff and reports problems. Never edits |

`tester` and `reviewer` arrived with the subagents of the same names — see
[How It Works](05-how-it-works.md). Every one of them inherits
`[model.default]`, so a single-model setup configures `[model.default]` and
nothing else.

Giving the reviewer a stronger model is the common split:

```toml
[model.default]
provider = "ollama"
base_url = "http://localhost:11434"
model    = "qwen3:32b"

[model.reviewer]
model = "qwen3:72b"      # inherits provider and base_url from default
```

Role names are still not a closed list — an unknown one falls back to
`[model.default]` rather than erroring.

### The advertised context window

A Vaayu or OpenAI-wire server advertises its own context window on
`GET /v1/models`, which Rudra reads once at startup from the same probe it already
makes — no extra request. It reads two numbers: the hard ceiling (`max_seq_len`)
and, when the server publishes one, its own computed **safe window**
(`safe_prefix_chain.tokens`) — the size it considers safe to serve right now.

By default (`[agent] window_from_server = true`) Rudra derives each role's window
from that safe window instead of the raw `context_tokens` key: an undeclared
window takes the safe window, and a `context_tokens` larger than it is **clamped
down** to it, so compaction fires below the server's real limit instead of a long
request sailing past it into an HTTP 400. The clamp target is the server's own
advertised safe window when it publishes one; for a server that advertises only a
`max_seq_len` the target is **75% of** it (an interim factor — the largest window
whose pooled cache still fits a typical server's budget). A server that advertises
nothing at all derives nothing, so the raw `context_tokens` key is used
unchanged — the default-on switch is byte-identical to the old behaviour for every
non-advertising endpoint.

When a role's `context_tokens` exceeds its endpoint's safe window, Rudra prints a
one-line warning at run start naming the roles, your value and the safe number,
and says the window is being clamped. It is a **warning, not a refusal**. Set
`window_from_server = false` to always read the raw `context_tokens` key regardless
of what the server advertises (no clamp — a long request can then 400, and the
remedy is to lower `context_tokens` yourself).

The numbers come from the server, not from Rudra. The advertised ceiling, the safe
window, and which response fields they were read from are recorded in
`.rudra/run/logs/meta.json` under `batching.<url>.max_seq_len` / `ceiling_source`
and `safe_window` / `safe_window_source`. A `null` source on a server that
answered means Rudra read the response but recognised no such field in it.

`rudra models test` probes **distinct endpoints**, not roles. Five roles
pointing at one model is one row, listing all five; the split above is two.

### Which role to change first

A run's duration is **model calls × per-call latency**. In one measured
33-minute run, 208 calls at 8.95s each were **91% of the wall clock** —
Rudra's own code accounted for about 28 seconds of it. So the two things
worth tuning are how many calls a run makes and how long each one takes,
and only the second is a line in this file.

**The coder makes the majority of the calls** — 114 of those 208. It
retries per task and reads before it writes, while the planner runs a
handful of times per run and the reviewer runs once. That makes
`[model.coder]` the highest-leverage line here, and it does not have to
name the same model as `[model.planner]`: the planner decides the shape of
everything and runs rarely; the coder runs constantly and writes one file
at a time.

Measure before choosing. `rudra models test` prints a **Latency** column —
one tool-call round trip against each configured endpoint, which is the
shape of call an agent actually makes. Multiply it by the call counts in
`.rudra/run/logs/usage.json`, which the end-of-run panel also reports as
`s/call` per role.

The floor on any "use a smaller coder" conclusion is Rudra's 32B minimum
target model. Below it, the workarounds in `[compat]` exist because smaller
models failed in ways that cost more calls than the faster model saved —
which is the same arithmetic in the other direction.

Rudra reports latency and never a price. Token counts are frequently not
reported at all by local backends, prices are provider-specific and change,
and a failed call still costs you the wait — so latency is the one number
every backend has.

### API keys

Two settings, and `api_key` wins where both are set:

```toml
[model.default]
api_key     = "your-key-here"        # the key itself
api_key_env = "OPENROUTER_API_KEY"   # or: the NAME of a variable holding it
```

**Put `api_key` in `~/.config/rudra/config.toml`, not in your project's
`.rudra/config.toml`.** The global file lives in your home directory and is
in no repository — the same place `~/.aws/credentials` and `~/.npmrc` keep
theirs. The project file is [documented as safe to
commit](../README.md#what-rudra-leaves-in-your-project), so a key written
there gets committed with it. Rudra warns at run start when it finds one,
rather than refusing — it is your repository and it may well be private.

Set it once in the global file and every project on the machine uses it.
That is the difference between `api_key` and `.env`: `.env` is read from the
**project root only**, so it is the right home for a secret that differs
per project and the wrong one for an LLM key that doesn't.

Use `api_key_env` instead when the key must not be in any file — it names a
variable, and you export it from your shell or a `.env`.

Either way the value is never displayed: `rudra config list` prints
`<set — value hidden>`, no error message contains it, and `ModelConfig`
declares the field `repr=False` so it cannot reach a log line or a traceback.

## Environment variables

Every setting has an environment equivalent, and environment beats both config
files:

| Variable | Sets |
|---|---|
| `RUDRA_MODEL` | `model.default.model` |
| `RUDRA_PROVIDER` | `model.default.provider` |
| `RUDRA_BASE_URL` | `model.default.base_url` |
| `RUDRA_API_KEY` | `model.default.api_key` |
| `RUDRA_API_KEY_ENV` | `model.default.api_key_env` |
| `RUDRA_TEMPERATURE` | `model.default.temperature` |
| `RUDRA_CONTEXT_TOKENS` | `model.default.context_tokens` |
| `RUDRA_MAX_OUTPUT_TOKENS` | `model.default.max_output_tokens` |
| `RUDRA_TIMEOUT` | `model.default.timeout` |
| `RUDRA_VERBOSE` | `agent.verbose` |
| `RUDRA_PERMISSIONS_MODE` | `permissions.mode` |

Prefix with a role for a per-role override: `RUDRA_PLANNER_MODEL`,
`RUDRA_CODER_BASE_URL`. A role you declared in TOML works too —
`[model.reviewer]` makes `RUDRA_REVIEWER_MODEL` live.

### Which `.env` gets read

The one in the project directory. If you pass `--project-dir /path/to/proj`,
Rudra reads `/path/to/proj/.env` and `/path/to/proj/.rudra/config.toml` — not
whatever happens to sit in the directory you ran the command from.

A real environment variable always beats `.env`.

## Reading configuration back

```bash
rudra config list                        # everything, with sources
rudra config list --role planner         # just one role
rudra config get model.planner.model     # one value and where it came from
```

There is **no `rudra config set`**. The standard library can read TOML but not
write it, and every available writer either destroys the comments `rudra init`
puts in the file or adds a dependency for something your editor already does
well. Edit the file directly.

## Errors

A broken config fails immediately and tells you where:

```
Configuration error: /path/.rudra/config.toml: invalid TOML — Expected ']' (at line 2, column 1)
Configuration error: Unknown key 'tempreature' in [model.default] (/path/.rudra/config.toml). Did you mean 'temperature'?
Configuration error: Unknown provider 'banana' in [model.default]. Valid providers: anthropic, google, ollama, openai, openai_compatible.
```

Unknown keys are errors rather than warnings on purpose: the usual cause is a
typo, and quietly ignoring one means your setting never applies and nothing
says so.

Sections that aren't supported yet say when they will be, naming the step that
implements them. There are none left — `[tools]`, `[skills]`, `[mcp]` and
`[memory]` are all real — but the mechanism stays for the next one.

## The memory section

```toml
[memory]
backend = "chroma"    # chroma | sqlite | milvus | qdrant | pgvector
```

One key, and the two you might expect are deliberately absent.

There is no `enabled`. Long-term memory is not optional — see **[Memory](15-memory.md)**
for what it stores, how it comes back, and how to purge it.

There is no knob for how much of the context window recalled memories may use.
It is 2%, a constant, because nobody has measured what it should be — and an
unmeasured knob is worse than a constant somebody can change with evidence.
`rudra doctor` and `.rudra/run/logs/usage.json` both report what it actually
costs, which is what a future default would be argued from.

The palace's location is not configurable either: it is always
`<project>/.rudra/memory/palace/`, because that layout is what makes committing
`.rudra/` safe.

The setting that affects memory most is not in this section at all: it is
`[model.<role>] context_tokens`. A role that declares none gets no recalled memories
in its prompt — see [Memory](15-memory.md#6-how-a-memory-comes-back-recall).

## The telemetry section

Sends this project's runs to **your** Langfuse project, so a run can be handed
to somebody as a link instead of a folder.

| Key | Means |
|---|---|
| `public_key` / `secret_key` | Langfuse credentials. Either one may instead be named by `public_key_env` / `secret_key_env` |
| `host` | Langfuse Cloud, or your own instance |
| `enabled` | `false` turns it off for this project even when keys are set elsewhere |
| `environment` | A tag on every trace — `production`, `staging`, whatever you sort by |
| `sample_rate` | 0.0–1.0. `1.0` traces every run |
| `timeout` | Seconds per export before it gives up |

```toml
[telemetry]
public_key     = "pk-lf-..."
secret_key_env = "LANGFUSE_SECRET_KEY"
host           = "https://cloud.langfuse.com"   # or your own instance
```

**The keys are the switch.** With no key pair Rudra builds no client, installs
no handler and makes no call, so an install that never configures this pays
nothing for it. `enabled` exists for the other case: a key pair in
`~/.config/rudra/config.toml` and one project that must not be traced.

**Put the secret key in the user-global config**, not the project one. This
project's `.rudra/config.toml` is documented as safe to commit, and Rudra says
so once per run if it finds a credential there.

### What is traced

One Langfuse trace per run, carrying three things a maintainer reads together:

- every model call, tool call and subagent subtree, with tokens and latency;
- what **Rudra** did on its own account — a guard that halted an invocation, a
  plan it refused, an edit it repaired. No LangChain event covers these, and
  they are usually the answer;
- the run's verdict and its `usage.json` numbers, posted when it ends.

The trace id is the run id, so a Langfuse trace, `.rudra/run/logs/meta.json`
and `debug-<run-id>.jsonl` all name the same run.

### What leaves the machine

Prompts, tool arguments, file paths and model output — that is what a trace is.
Credential-shaped values are redacted first, by the same rule the local logs
follow: `API_KEY=…`, `Bearer …`, and known vendor key prefixes are replaced
before anything is sent.

That is pattern matching, not a guarantee. Your project's source code is in
those payloads. If that matters, point `host` at a Langfuse instance you run.

Tracing never fails a run: an unreachable host, a rejected key or a missing SDK
each turn it off with one line and the run continues. The SDK's own retry
chatter is kept off your terminal and written to `debug-<run-id>.jsonl`, which
is where to look if a project stays empty.

## The skills section

| Key | Means |
|---|---|
| `enabled` | Which bundled skills enter an agent's prompt index |

```toml
[skills]
enabled = ["brainstorming", "test-driven-development", "systematic-debugging"]
```

Leave the section out for the shipped set of nine. Name a subset to narrow it —
including any of the five that ship disabled, since all fourteen are vendored.
Set `enabled = []` to switch skills off for every agent.

An unknown name is an error, not a warning. The skill loader silently skips a
skill it cannot find, so accepting a typo would mean a skill that never loads
and never explains why.

See [Skills](12-skills.md) for what each one does and which agents get them.

## The MCP section

Controls outside tool servers. The servers themselves live in a separate
`.mcp.json` — see [MCP](14-mcp.md).

| Key | Means |
|---|---|
| `enabled` | `false` switches MCP off entirely. Default `true` |
| `mcp_in_auto` | May an unattended run call MCP tools? Default `false` |
| `timeout` | Seconds to wait for one MCP call. Default 60 |
| `allow` | `server__tool` patterns an agent may see and use. Empty means all |
| `deny` | Patterns it may not. Beats `allow` |
| `readonly` | Which tools the reviewer subagent may see |
| `disabled_servers` | Names from `.mcp.json` to leave unloaded |

```toml
[mcp]
mcp_in_auto = false
timeout     = 120
deny        = ["*__system_bootstrap"]
readonly    = ["kala__verify", "kala__system_status"]
```

**Why servers are in a different file.** `.mcp.json` uses Claude Code's schema
so an existing config pastes in unchanged; putting Rudra-specific settings in
it would break that. Policy here, servers there.

**`[mcp] allow` is not a permission.** It decides what an agent can *see and
name*. Whether a call may run is decided by `[permissions]`, always, on top of
this.

## The agent section

| Key | Means |
|---|---|
| `verbose` | Add the model's prose and untruncated payloads to the run trace. Default `false` |
| `stream_tokens` | Stream that prose token by token as it arrives, and send `stream: true` on the wire. Default `true` — see below |
| `max_fix_attempts` | How many times the fix loop retries one task before giving up, per run. Default 3 |
| `max_questions` | How many clarifying questions the planner may ask across one whole run. Default 5; `0` never asks |
| `run_archive` | Copy each run's evidence out of the project when it ends. Default `true` — see below |
| `output_caps` | Send Rudra's per-role output caps on the `vaayu` / `openai_compatible` providers. Default `true` — see below |
| `summary_max_tokens` | Cap the compaction summary's output length. Default 250; `0` disables the cap — see below |
| `window_from_server` | Derive each role's context window from the server's advertised safe window, clamping `context_tokens` down to it. Default `true` — see [the advertised context window](#the-advertised-context-window) |
| `ponytail` | How lean the agents write and how deeply the end-of-run review checks: `ultra` (default), `full` or `off`. At `ultra` the coder writes the smallest change that fully does the task and never cuts validation, error handling, security or accessibility, the reviewer audits what the run changed, and the planner questions the request when it can ask you. `full` is the same without the questioning; `off` is Rudra's prompts from before this setting |

`run_archive` exists because everything Rudra records about a run —
`usage.json`, the ledger, the transcript and `debug-<id>.jsonl` — is written
under `.rudra/run/`, and deleting the project deletes all of it. With it on,
each run's copy lands in `~/.local/state/rudra/runs/<project>/<run-id>/`
(`$XDG_STATE_HOME/rudra/runs/` where that is set), keyed by the project's
path so two projects of the same name stay apart, and pruned to the newest
20 runs and 2 GiB per project. `meta.json` beside them names the project,
the run and each role's provider, model and `base_url`; the API key is never
recorded and `config.toml` is never copied. Set it `false` and nothing is
written outside the project.

`verbose = false` does **not** mean a silent run. Every tool call, result and
error is printed either way — verbose adds the prose and stops truncating.
`--verbose` and `--no-verbose` override this per run, and `--no-verbose` drops
to errors only. The levels are in the
[CLI reference](04-cli-reference.md#what-the-trace-shows).

> **This default changed in v0.2.1**, from `true` to `false`. Until then the
> key had no effect at all — nothing read it — so nobody was getting the
> verbose output it promised. Rather than switch every existing project to
> untruncated output the day it started working, the default now matches what
> people have actually been seeing. Set it `true` if you want the full stream.

`stream_tokens` is **on by default**, and the reason is the wire and not the
trace: a non-streaming reply is one JSON body, so it cannot carry a heartbeat,
and a server's keepalive is inert on that traffic however long the answer takes.
A measured engine boot served 65 of 71 requests non-streamed, the worst of them
805.5 s of a wholly silent socket — which is what "the backend keeps dying"
usually turns out to be. `--no-stream` turns it off for one run and
`[agent] stream_tokens = false` for good; `--stream` also implies `--verbose`.

> **This default changed from `false` to `true`** on 2026-12-21. Its decode cost
> against a 32B model is **accepted rather than measured** — no run has priced
> it — and it was accepted against the cost of the other arm above. Three things
> are worth knowing before you leave it on. A model whose native tool call
> carries no wrapper marker can leak that call into its message content when
> streamed ([Providers](03-providers.md#vaayu)) — run such a role
> `--no-stream`. An endpoint that rejects `stream_options.include_usage` fails
> every streamed call with a `400` (below). And the debug log grows: streamed
> prose is recorded one line at a time rather than one entry per message.

> **A server can decide this for you, if you have not.** When `stream_tokens` is
> left unset at every layer and the endpoint advertises a `streaming` block (a
> `recommended` bool and its `keepalive_s` cadence, which Vaayu publishes on
> `/v1/models` and `/health`), that recommendation decides, per role, for the
> endpoint that role reaches. Anything you set yourself — in this file, in the
> environment, or with `--stream` / `--no-stream` — wins over the advert. The
> value the server offered is recorded in `meta.json` under
> `batching.<url>.stream_recommended`. It changes what the trace shows **and what goes on the wire**: a
streamed run sends `stream: true`, and with it on the model's prose is recorded
in the debug log and transcript one line at a time, as it was written, rather
than one entry per message.

> **This page used to say streaming "changes only what the trace shows, never
> what the agent does".** That was wrong, and it mattered: a non-streaming reply
> is one JSON body, so it cannot carry a heartbeat, and a server's keepalive is
> inert on that traffic however long the reply takes.

> **In a Rudra built before 2026-09-17, `--stream` also stopped every run guard
> from seeing the agent** (OPEN-124): the trace showed nothing past the start, and
> the repeat, failure and call-count limits could not fire. Update before using it.

On an `openai_compatible` or `openai` endpoint a streamed call also asks the
endpoint for its token usage (`stream_options.include_usage`), which is how
`usage.json` keeps its token counts. Since streaming became the default, a
run sends that option unless you turn streaming off, so an endpoint that rejects
it fails every call with a `400` naming it — run `--no-stream`, or set
`[agent] stream_tokens = false` for that endpoint, and report it as an issue.

> **In a Rudra built before 2026-09-21, `--stream` recorded no token counts** on
> those endpoints (OPEN-137): `usage.json` and every `model_call` record read
> `null`, and the `slow model call` line could not say how many tokens it waited for.

`[model.<role>] timeout` (default 300) bounds a streamed call too: with `--stream`
on, a call that produces nothing for that many seconds — before its first token
or mid-answer — ends with `StreamChunkTimeoutError` and is retried like any
other timeout. `LANGCHAIN_OPENAI_STREAM_CHUNK_TIMEOUT_S` has no effect on Rudra.
If a slow local model needs longer to start answering, raise `timeout`.

> **In a Rudra built before 2026-09-21, `--stream` bounded every call on these
> endpoints at 120 s** (OPEN-139), whatever `timeout` said.

`max_fix_attempts` is an upper bound, not a target. The loop usually stops
sooner: two attempts that fail *identically* count as no progress and stop
immediately, because a third would produce the same result. Raising it helps
only when attempts are genuinely converging — an exhausted task's note says
whether its last attempt was, and *A task says `3 attempts exhausted`* in
[06-troubleshooting.md](06-troubleshooting.md) says how to read it.

It is also a budget **per run**, not per task for ever: `rudra --continue`
gives a resumed task a fresh one, while the ledger keeps the count of what
that task has already cost. A run that stops mid-task has usually stopped on
something the task cannot fix — a denied command, a missing tool — and the
resume is the user having fixed it.

`max_questions` is the whole run's budget, counted in questions rather than in
calls, so batching several related questions into one prompt costs what it
should. When the budget runs out the planner is told to infer the rest. An
unattended run (`--auto`, or any run without a terminal) never asks at all —
the tool is not registered there, so nothing can hang waiting for an answer
nobody is there to give.

It must be a whole number of 1 or more. Zero would block every task without
the coder running once, which reads as a broken model rather than a config
mistake, so it is rejected at load time.

### Output caps

`output_caps` sends a per-role `max_tokens` on every request to a self-hosted
OpenAI-wire endpoint, so the server can size its admission reservation to
something real and no reply can decode unbounded. It is on by default and
applies to **two providers only**:

| role | `vaayu` | `openai_compatible` |
|---|---|---|
| `planner` | 32,768 | 1,500 |
| `coder` | 16,384 | 2,000 |
| `tester` | 1,500 | 1,500 |
| `reviewer` | 4,000 | 4,000 |
| `default` | 4,000 | 4,000 |

These numbers were **measured against the Vaayu engine** and ride on the
`vaayu` and `openai_compatible` provider entries alone. The reviewer's was 800
until its end-of-run review grew to up to 20 findings of four parts each
(`[agent] ponytail`), which 800 cut off after three or four. An Anthropic, OpenAI,
Google or Ollama role **inherits none of them** — a value tuned for one engine
must not become every provider's ceiling. (Ollama keeps its own
`num_predict` default, which is the provider's, not Rudra's.)

A `max_output_tokens` you set yourself **always wins**: write
`[model.coder] max_output_tokens = 8000` and that is what the coder sends,
caps or no caps. To turn Rudra's own caps off entirely — for a measured A/B,
say — pass `--no-output-caps` for one run, or set `output_caps = false` for
good; either way a `max_output_tokens` you wrote is still honoured.

If a reply is ever cut short, that is visible, not silent:
`usage.json` → `roles.<role>.truncations` counts them, and each truncated call
carries `"truncated": true` in its `debug-<id>.jsonl` `model_call` record. **A
non-zero count means raise that role's cap, not distrust the model** — the cap
is one Rudra set.

### Summary length

When the conversation fills the window, deepagents summarises the older turns
and keeps the recent tail verbatim. That summary call is unbounded upstream and
was, on one measured run, the single most expensive thing in the run — output
length costs more than anything else on a self-hosted engine. `summary_max_tokens`
caps it, default **250**. The recent tail is kept whole, so only the old turns
are replaced by the shorter summary.

Set it to `0` to remove the cap (the summary then decodes to whatever length the
model stops at — the behaviour before this key existed). The cap is applied the
same way the output caps above are, so on a self-hosted provider it reaches the
wire correctly, and it overrides a role's own output cap for the summary call
only. This is an interim setting: a later release assembles the post-compaction
context from Rudra's own local state instead of generating a summary, and retires
the key.

## Permissions

`[permissions]` and `[tools]` control what Rudra may do without asking. The
short version:

```toml
[permissions]
mode  = "ask"                      # ask | auto | plan
allow = ["execute:pytest*"]        # never prompt for these
deny  = ["write_file:.env"]        # never allow these

[tools]
shell         = true               # false removes the execute tool entirely
shell_in_auto = false              # may --auto run commands?
auto_branch   = false              # create a rudra/<slug> branch before a run?
test_timeout  = 600                # seconds before a test run is killed
```

`auto_branch` puts the agent's work on its own branch. It is off by default
because it changes your repository before the model has done anything, and
it only fires when that is safe: inside a git repository, with a branch
checked out, from a clean working tree. Otherwise it prints why and carries
on where you are — it never fails a run. Rudra's own `.rudra/` directory
does not count as uncommitted work.

`test_timeout` bounds a test run. The number is a real setting rather than a
constant because suites differ by orders of magnitude, and because a runner
that hangs — Angular's Karma with no browser installed, for instance —
would otherwise stall a run indefinitely rather than failing it.

`ask` is the default: every write, edit, delete and command stops for
approval and shows a diff first. `auto` approves everything. `plan` writes
the plan and touches nothing else.

Full treatment — rule syntax, the deny floor, session grants, the audit log,
and what `--auto` does and doesn't protect — is in
**[Permissions](09-permissions.md)**. Read it before an unattended run.

## Compatibility flags

`[compat]` holds two workarounds built for small models, both **off** by
default. The supported minimum is a 32B model, which does not need them.

- `task_anchor` — re-injects the task into the system prompt on every model
  call. Can help on very long runs; costs tokens on every call.
- `sandbox_paths` — strips prefixes like `/workspace/` and `/tmp/` from paths
  the model emits. Off by default because those are also perfectly ordinary
  directories, and stripping them rewrites paths you meant.

Markdown-fence stripping and `filename` → `file_path` correction are always
on. They are not compatibility shims — without them, models that wrap file
contents in code fences write broken files.

## The `.rudra/` directory

Note that `.mcp.json` sits in your **project root**, not in `.rudra/` — that is
where every MCP client looks for it, so a config written for one tool works in
another.

```
.rudra/
  .gitignore      written by Rudra, covers only this directory
  config.toml     ← durable, safe to commit
  AGENTS.md       ← durable
  facts.json      ← durable
  memory/export/  ← durable
  memory/palace/    volatile, ignored
  run/              volatile, ignored
    ledger.json, checkpoints.db
    logs/           permissions.jsonl — every gated decision
    artifacts/      oversized tool output, offloaded out of your project
```

Everything under `run/` is regenerated on every run. The durable files are
worth keeping, so committing `.rudra/` is safe by default — Rudra writes
`.rudra/.gitignore` to make it so, and never touches your project's own
`.gitignore`. Whether you commit it is your call.
