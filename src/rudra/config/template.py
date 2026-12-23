"""The commented scaffold `rudra init` writes.

Kept as a literal rather than generated from DEFAULTS: the comments are the
point, and no TOML writer in the standard library preserves them. That is
also why `rudra config set` does not exist — see TODO.md S6.1.
"""

CONFIG_TEMPLATE = """\
# Rudra configuration.
#
# Load order, later overriding earlier:
#   1. built-in defaults
#   2. ~/.config/rudra/config.toml
#   3. this file
#   4. RUDRA_* environment variables (and .env)
#   5. command-line flags
#
# `rudra config list` shows every effective value and which layer set it.

[model.default]
# ollama | openai_compatible | anthropic | openai | google
provider    = "ollama"
base_url    = "http://localhost:11434"
model       = "qwen3:32b"
temperature = 0.3

# Your API key, if this provider needs one. Two ways, and api_key wins
# where both are set.
#
#   api_key     = "your-key-here"      the key itself
#   api_key_env = "OPENROUTER_API_KEY" the NAME of an environment variable
#                                      holding it
#
# Put api_key in ~/.config/rudra/config.toml, not here. That file is in
# your home directory and in no repository; THIS file is meant to be
# committed, so a key written here gets committed with it. Rudra warns at
# run start if it finds one. Either way the value is never printed: `rudra
# config list` masks it and no error message contains it.
# api_key_env = "RUDRA_API_KEY"

# Your model's real context window. Without it, history compaction never
# triggers for local models. If your server advertises its own ceiling, Rudra
# warns at run start when this exceeds 75% of it. See
# Documentation/02-configuration.md.
# context_tokens = 32768

# Per-role overrides. Anything omitted is inherited from [model.default].
[model.planner]
model = "qwen3:32b"

[model.coder]
model = "qwen3-coder:32b"

[agent]
# Show assistant prose and untruncated tool payloads in the run trace.
# false still shows every tool call, result and error -- `--verbose` on
# the command line turns this on for one run, `--no-verbose` drops to
# errors only.
verbose = false

# Stream the model's prose token by token into the trace, and send
# `stream: true` on the wire. ON by default -- a non-streamed reply is one JSON
# body, so it cannot carry a server's keepalive heartbeat and the whole wall
# time is wire-silent. `--no-stream` turns it off for one run. Left commented
# out on purpose: a value written here pins this project to it, and the
# default is what lets a server's own `streaming` advert decide.
# stream_tokens = true

# How many times the fix loop retries one task before giving up. It
# usually stops sooner: two attempts that fail identically count as no
# progress and stop immediately.
max_fix_attempts = 3

# How many clarifying questions the planner may ask across one run.
# Set to 0 to never ask; unattended runs (--auto) never ask regardless.
max_questions = 5

# How long one subagent invocation may run before Rudra stops it. There are
# two runaway bounds and this is the one denominated in the thing you notice:
# a coder that spends 20 minutes on one task is stopped whatever it is doing.
# The other counts tool calls and is not configurable. Raise this on a slow
# provider; 0 turns it off and leaves the call ceiling in place.
max_invocation_seconds = 1200

# Write the complete record of every run to
# .rudra/run/logs/debug-<id>.jsonl — every trace event whatever `verbose`
# shows, with payloads uncapped, plus every log record and traceback. This
# is the file to attach to a bug report. One file per run, newest 20 kept,
# and .rudra/run/ is gitignored. `--no-debug` skips it for a single run.
debug_log = true

# Record the outgoing prompt in that debug log: the system prompt's digest on
# every model call, and its full text only on the call where the digest
# changed. This is what makes the prompt Rudra actually sent recoverable, and
# head instability countable. On by default; `--no-prompt-log` skips it for a
# single run.
# prompt_log = true

# When a run ends, copy its evidence — usage.json, the ledger, the debug
# log and the transcript — into $XDG_STATE_HOME/rudra/runs/<project>/<run>/
# (~/.local/state/rudra/runs/... by default). Everything above is written
# inside this project, so deleting the project deletes the record of what
# Rudra did in it; this keeps a copy somewhere that outlives it. Newest 20
# runs per project, and never more than 2 GiB of them.
run_archive = true

# Send Rudra's per-role output caps on the vaayu / openai_compatible
# providers, so the server can size its admission reservation and no reply
# decodes unbounded. On by default and measured against those two engines
# only — no other provider is affected, and a `[model.<role>] max_output_tokens`
# you set yourself always wins. `--no-output-caps` turns Rudra's own caps off
# for a single run (an A/B); set this to false to turn them off for good.
# output_caps = true

# Cap the compaction summary's output length. deepagents summarises old turns
# when context fills; that summary is unbounded upstream and decoded ~885 s of
# one measured run. 250 tokens is enough because the recent conversation tail
# is kept verbatim and only the old turns are replaced. Set to 0 to disable the
# cap. (Interim: a later release replaces the generated summary with a local
# state block and retires this key.)
# summary_max_tokens = 250

# Stream the two model calls Rudra makes outside every agent graph -- the
# AGENTS.md summariser (run end) and the role probes (`rudra models test` /
# `doctor`) -- explicitly. In-graph calls already stream by inheriting the
# graph's streaming handler; these do not, so without this a long one is
# wire-silent for its whole duration and looks exactly like a hang. On by
# default; set to false to revert to the blocking call for a single run.
# stream_out_of_graph = true

# Derive each role's context window from the SAFE window its server advertises,
# rather than the raw context_tokens key above. When on, the clamp target is the
# server's own advertised safe window if it publishes one, else a safe fraction
# of its max; an undeclared window takes that target, and a value above it is
# clamped down (and the clamp is announced) -- so compaction fires below the
# server's real limit instead of a long request taking an HTTP 400. On by
# default: a server that advertises nothing derives nothing, which is identical
# to reading the raw key, so this is safe to leave on. Set to false to always
# read the raw context_tokens key regardless of what the server advertises.
# window_from_server = true

# Move the mutable prompt blocks (facts, the project file listing, recalled
# memories, the MCP catalog) out of each agent's system prompt and onto its
# turn message, so the static head stays byte-identical across dispatches and a
# server's prefix cache can reuse it. On by default: a live A/B kept it (the
# coder's prompt head went from one-per-dispatch to one-per-run and its cached
# input rose, with no change to code quality). Set to false to put the whole
# prompt back in the system message (byte-for-byte the old behaviour).
# stable_prompt_head = true

# How lean the agents write, and how deeply the end-of-run review checks.
# "ultra" (default): the coder writes the smallest change that fully does the
# task and never cuts validation, error handling, security or accessibility; the
# reviewer audits what the run changed; and the planner questions the request
# when it can ask you. "full" is the same without the questioning. "off" is
# Rudra's prompts from before this setting existed.
# ponytail = "ultra"

[permissions]
# ask | auto | plan
#
#   ask   prompt before each write, edit, delete, or command
#   auto  approve everything (same as --auto / --yolo)
#   plan  write no project files and run no commands
mode  = "ask"

# Rules are "tool" or "tool:pattern", using real tool names:
#   read_file  ls  glob  grep  write_file  edit_file  delete  execute  task
# A pattern starting with / matches the absolute path; otherwise it matches
# the project-relative path. For execute, it matches the command string.
# deny beats allow.
allow = []
deny  = []

# Rudra itself never commits. The agent can still reach git through the shell,
# so uncomment this if you would rather it could not:
# deny = ["execute:git commit*", "execute:git push*", "execute:git reset --hard*"]
#
# What a deny pattern like that catches. It is matched against every command
# in a chain, and against canonicalised spellings of each -- so a respelling
# does not get past it. All of these are caught:
#   git push ...              git  push ...            (extra whitespace)
#   /usr/bin/git push ...     git.exe push ...         (path, .exe)
#   sh -c 'git push ...'      env FOO=1 git push       (wrapper, env(1))
#   GIT_DIR=.git git push     echo hi && git push      (assignment, chaining)
#   git -C . push ...         git --no-pager push      (flag before subcmd)
#   git --git-dir=.git push   git -C . --no-pager push (either, or both)
# Flags are dropped for DENY rules only. An allow rule keeps every flag on
# purpose: dropping them would make an allow = ["execute:git status"] match
# `git -C /other/repo status`, which is a different repository -- so that
# spelling still asks rather than being authorised.
# A patternless deny = ["execute"] blocks the shell outright, and
# [tools] shell = false removes the tool.

# Built-in rules denied in every mode, including --auto. Name one here to
# switch it off; the run prints which are disabled, and calls they would
# have blocked are still written to the audit log.
#   git-dir               write or delete under .git/
#   rudra-state           write or delete under .rudra/ (this file lives there)
#   catastrophic-command  rm -rf /, mkfs, dd of=/dev/*
# ("outside-root" is not listed and is rejected here: writes are confined to
#  the project by the backend, not by this rule, so there is nothing to
#  disable. Shell commands are not confined by it either.)
floor_disable = []

[tools]
# false removes the execute tool entirely: no tests, no linters, no git.
shell = true

# Whether --auto may run commands. Off by default: in unattended mode nobody
# reads the command before it runs, and a shell command can write anywhere
# you can — Rudra's confinement covers the file-writing tools, not the shell.
# Turn it on if you want unattended test runs, knowing that.
shell_in_auto = false

# Create a `rudra/<slug>` branch before a run, named after your task, so the
# agent's work is not on your branch. Only fires inside a git repository, from
# a clean tree, with a branch checked out — otherwise it says why and carries
# on where you are. It never fails a run.
auto_branch = false

# Whether --auto may run a dependency upgrade the project's memory records as
# having failed before. Off: such a task is blocked rather than repeated.
# `--allow-known-bad` turns it on for one run.
proceed_known_bad = false

# How long a test command may run before Rudra kills it, in seconds. Angular's
# Karma builder hangs forever when no browser is installed, and inside a fix
# loop a hang stalls the loop instead of failing a round.
test_timeout = 600

[compat]
# Workarounds kept for small models. Both off by default.
task_anchor   = false
sandbox_paths = false

# [skills]
# Which of the bundled superpowers skills enter an agent's prompt index.
# Leave the section out for the shipped set; `enabled = []` turns skills off
# for every agent. A name that is not a vendored skill is an error, not a
# silent skip. See Documentation/12-skills.md.
# enabled = ["brainstorming", "test-driven-development", "systematic-debugging"]

[mcp]
enabled     = true       # false disables MCP entirely
mcp_in_auto = false      # may an unattended run call MCP tools? (--allow-mcp)
timeout     = 60         # seconds per MCP call
# allow / deny are server__tool glob patterns; deny beats allow.
# allow = ["kala__*"]
# deny  = ["*__system_bootstrap"]
# Ids a read-only subagent (the reviewer) may see. Visibility only —
# the permission engine still decides every call.
# readonly = ["kala__verify", "kala__system_status"]
# disabled_servers = []  # names from .mcp.json to leave unloaded

# Servers themselves live in .mcp.json, in Claude Code's schema, so an
# existing config can be pasted in unchanged. `rudra mcp add` writes it.

[memory]
# Long-term memory: what this project decided, finished, was blocked by, and
# prefers. Local, no API key, and read back into every agent's prompt.
# `chroma` is the default and the tested one; the rest are MemPalace backends
# passed straight through. One key only — memory cannot be switched off, and
# the palace always lives at .rudra/memory/palace/. See
# Documentation/15-memory.md.
backend = "chroma"       # chroma | sqlite | milvus | qdrant | pgvector

[telemetry]
# Send this project's runs to YOUR Langfuse project, so a run can be handed
# over as a link instead of a folder. Off until keys are set: with no key
# pair Rudra builds no client and makes no call.
#
# The header above is live and the keys below are not, deliberately: an empty
# table changes nothing, and it is what makes the feature visible to somebody
# scanning this file. Uncomment the two keys to switch tracing on.
#
# Prompts, tool arguments and model output are redacted on the way out by the
# same rule the local logs follow — credential-shaped values never leave the
# machine. Everything else in them does, so point `host` at a self-hosted
# instance if that matters.
#
# Put the SECRET key in ~/.config/rudra/config.toml or name an environment
# variable: this file is documented as safe to commit.
# public_key     = "pk-lf-..."
# secret_key_env = "LANGFUSE_SECRET_KEY"
# host           = "https://cloud.langfuse.com"   # or your own instance
# environment    = "production"                    # tags every trace
# sample_rate    = 1.0                             # 0.0-1.0
# timeout        = 10                              # seconds per export
# enabled        = false                           # off for this project only
"""

__all__ = ["CONFIG_TEMPLATE"]
