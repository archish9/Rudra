"""Configuration data: the dataclasses, the builtin defaults, the valid values.

This module imports nothing from Rudra except the provider registry, so it
can be read and tested without any agent machinery.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any

# tester and reviewer joined in Step 9b (C6.2-C6.4). Unset roles inherit
# [model.default] through the post-merge inheritance in config/loader.py --
# no per-role exceptions, because precedence lives in exactly one function
# (CLAUDE.md §7) and "roles inherit default, except two" is the per-field
# resolution A5.1 and A5.2 were about.
BUILTIN_ROLES = ("default", "planner", "coder", "tester", "reviewer")

# Declared literally rather than derived from `rudra.llm.providers.PROVIDERS`,
# because importing it here would be circular: rudra.llm's __init__ imports
# factory, which imports rudra.config. The two are kept in agreement by
# tests/test_config_schema.py::test_every_provider_the_factory_supports_is_valid_here,
# which fails the moment a provider is added to one and not the other.
VALID_PROVIDERS = frozenset(
    {"ollama", "openai_compatible", "openai", "anthropic", "google", "vaayu"}
)
VALID_MODES = ("ask", "auto", "plan")
# How lean Rudra's agents write and how deeply the reviewer audits (OPEN-216).
# Declared here, not imported from rudra.ponytail, for VALID_PROVIDERS' reason:
# this module imports nothing from the rest of Rudra.
VALID_PONYTAIL_LEVELS = ("off", "full", "ultra")

# Declared literally rather than imported from `rudra.permissions.floor`,
# for the same reason VALID_PROVIDERS is: this module imports nothing from
# the rest of Rudra, so it stays readable and testable with no agent
# machinery. Kept in agreement by test_config_permissions_and_tools.py::
# test_the_schema_names_the_same_floor_rules_the_floor_module_does.
FLOOR_RULE_NAMES = ("outside-root", "git-dir", "rudra-state", "catastrophic-command")

# `outside-root` is deliberately absent: for the tools it covers, confinement
# comes from the backend's virtual_mode=True, not from Rudra's floor, so
# disabling it changed nothing and silently redirected the write into the
# project instead. Accepting a name and then not honouring it is worse than
# rejecting it. See TODO.md A1.50.
DISABLEABLE_FLOOR_RULES = ("git-dir", "rudra-state", "catastrophic-command")

# `tools`, `skills`, `mcp` and `memory` were all reserved here naming their
# implementing steps. Step 7 implemented `tools`, Step 11b `skills`, Step 13
# `mcp`, and Step 14a `memory` — all four are real sections now. The dict stays
# because the mechanism is how a future reserved section is declared.
RESERVED_SECTIONS: dict[str, str] = {}

# ChromaDB is the default because it is already a mempalace dependency and
# needs no server (C8.2). The rest are reachable but untested by Rudra —
# each one is a different failure surface, and shipping a name Rudra has
# never opened would be the inert-key mistake A1.47 records.
VALID_MEMORY_BACKENDS = frozenset({"chroma", "sqlite", "milvus", "qdrant", "pgvector"})


@dataclass(frozen=True)
class ModelConfig:
    """Everything needed to construct one role's chat model.

    Two ways to supply the key, and `api_key` wins where both are set:

    * `api_key` holds the key itself. This is what `~/.config/rudra/config.toml`
      is for -- a home-directory file that is in nobody's repository, the same
      place `~/.aws/credentials` and `~/.npmrc` keep theirs. Writing it into a
      *project* `config.toml` also works, and warns, because `README.md` tells
      users to commit that file (OPEN-6).
    * `api_key_env` names an environment variable holding it. Unchanged, and
      still the right answer for a key that must not touch any file.

    C1.5 said the value is never stored here. OPEN-6 narrowed that to what it
    was actually protecting: the value is never *displayed*. `repr=False` is
    how -- it keeps the key out of every repr, log line and traceback frame
    by construction rather than by a rule each call site has to remember.

    Field names are unchanged from Step 5 so `llm/factory.py` keeps working.
    """

    provider: str
    model: str
    base_url: str | None
    api_key_env: str | None
    temperature: float | None
    context_tokens: int | None
    max_output_tokens: int | None
    timeout: int | None
    # Last, and defaulted, because MODEL_KEYS is derived from these fields
    # and every construction site passes them by name.
    api_key: str | None = field(repr=False, default=None)


@dataclass(frozen=True)
class AgentConfig:
    """Agent execution settings."""

    # Show every assistant message and untruncated tool payload in the run
    # trace (Step 15a). Re-based from True to False when the key finally
    # got a consumer: it had had none since Step 9c (A1.90), so `true` was
    # a default nothing honoured -- and honouring it would have made
    # untruncated output the shipped behaviour. False still prints tool
    # calls, results and errors; it is `--verbose` that adds prose and the
    # full payloads.
    verbose: bool
    # How many times the fix loop may retry one task before giving up
    # (C6.5a). Three matches the convention the deleted file-by-file
    # orchestrator used. The loop usually stops sooner than this, on
    # no-progress detection -- see loop/bounds.py.
    max_fix_attempts: int = 3
    # How many clarifying questions the planner may ask across one whole
    # run (C6.8). 0 disables asking outright -- unlike max_fix_attempts,
    # where 0 would block every task without the coder running once, a
    # run that asks nothing is a legitimate unattended run.
    max_questions: int = 5
    # Wall-clock seconds one subagent invocation may spend before the
    # runaway guard stops it (OPEN-91). 0 turns the bound off, the way 0
    # does for max_questions above; the call ceiling
    # (subagents/runner.py::MAX_TOTAL_CALLS) is unaffected either way.
    # Configurable because the number that separates a runaway from real
    # work is a property of the PROVIDER's latency, and the user on a slow
    # one is the person best placed to raise it.
    max_invocation_seconds: int = 1200
    # Stream the model's prose token by token into the trace (C9.1) -- and on
    # the WIRE. This comment used to say it "changes only what the trace shows";
    # that clause was FALSE and T1 is the measurement that refuted it
    # (2026-12-21: two arms against a live engine, one variable, prompt_tokens
    # 1,231 in both -- no flag sent `stream: false`, `--stream` sent
    # `stream: true`). The other arm's cost is measured too: a non-streaming
    # reply is one JSON body and cannot carry a heartbeat, so 65 of 71 requests
    # in an 18 h engine boot were wholly wire-silent, worst case 805.5 s.
    # The chunk shape every parse loop depends on is unchanged, because the
    # second stream mode never leaves permissions/approval.py -- no measurement
    # has touched that clause, and it stands exactly as it stood.
    # The DECODE cost is ACCEPTED, not priced: still unmeasured against D6's
    # 32B floor, accepted against the wire silence above. `--no-stream` is the
    # off arm, and a server's `streaming.recommended` advert decides for a user
    # who set nothing at all (llm/batching.py::resolve_stream_tokens).
    # **ON since STREAM-ADVERT-T5** (2026-12-21), for the wire half above and
    # not for the trace: the measured alternative is a socket that says nothing
    # for the whole wall time. THREE sites carry this default -- here, DEFAULTS
    # below, and config/template.py, where `rudra init` writes it into a user's
    # project -- plus loader.py's `.get` fallback, which mirrors them. Flip one
    # and they disagree; the scaffold is the one that silently wins.
    stream_tokens: bool = True
    # Write the complete per-run record to .rudra/run/logs/debug-<id>.jsonl
    # (OPEN-7). On by default, unlike the `--debug` flag it replaces: the
    # run somebody needs a log of is never the run they remembered to pass
    # a flag to. Uncapped and unfiltered, so it is bounded by retention
    # rather than by size -- newest 20 runs, and .rudra/run/ is gitignored.
    debug_log: bool = True
    # Record the outgoing prompt in the debug log (OPEN-187): the system
    # prompt's digest on every model call, its full text only when the digest
    # changes. On by default, like debug_log, because the item exists because
    # its ABSENCE cost a same-day answer -- and a prompt is not a new class of
    # exposure, since debug_log already records write_file bodies (project
    # source) in full. Its own key, not debug_log's, so a user who wants
    # timings without the one record that can be large on every call can say so
    # with --no-prompt-log.
    prompt_log: bool = True
    # Copy this run's evidence -- usage.json, the ledger, the debug log and
    # the transcript -- out of the project and into
    # $XDG_STATE_HOME/rudra/runs/ when the run ends (OPEN-68). On by
    # default, and the reason is a measured loss rather than a preference:
    # every instrument above is written inside the project, the projects
    # Rudra is measured against are throwaway directories, and on
    # 2026-09-01 the whole pool of run evidence six items had been sized
    # against was found deleted. A copy that stays inside the project
    # survives nothing.
    run_archive: bool = True
    # Send Rudra's per-role output caps (OPEN-190, §11.6) on the vaayu /
    # openai_compatible providers. On by default; --no-output-caps / [agent]
    # output_caps = false turns RUDRA's own caps off for a measured A/B
    # without discarding a max_output_tokens the user wrote themselves (that
    # value is the user's and still wins). Same default-on, one-flag-flip
    # shape as debug_log/prompt_log, so one measured run isolates the change.
    output_caps: bool = True
    # Cap the compaction (summarization) summary's output length (OPEN-191,
    # §11.6). The summary call is unbounded upstream and decoded 555/595/595
    # tokens (~885 s at 0.504 s/token) in the measured run; 250 makes it ~380 s.
    # 0 disables the cap -- the pre-change behaviour the measured A/B needs --
    # the way 0 disables the bound for max_questions/max_invocation_seconds.
    # One integer, not a boolean plus a knob: its zero is the switch and its
    # positive value is the tuning. INTERIM: OPEN-195 removes the summary call
    # and this key with it.
    summary_max_tokens: int = 250
    # Stream the two model calls Rudra makes OUTSIDE every agent graph -- the
    # AGENTS.md summariser (run end) and the role probes -- explicitly
    # (OPEN-192, §11.6). An in-graph `.invoke` streams because it inherits the
    # graph's streaming callback handler (_should_stream's affirmative branch);
    # these calls have no such handler, so without this they go out wire-silent
    # for their whole duration and a long one looks exactly like a hang. On by
    # default; off reverts to the blocking `.invoke` for a single measured A/B,
    # the same one-flag-flip shape as output_caps / summary_max_tokens's zero.
    stream_out_of_graph: bool = True
    # Derive each role's context window from the SAFE window its server advertises,
    # instead of the raw [model.<role>] context_tokens key (OPEN-193, §11.6). When
    # on, the clamp target is DERIVED from the server's OWN advertised safe chain
    # (safe_prefix_chain, §22) when it publishes one -- OPEN-213 divides that chain
    # by deepagents' 0.85 trigger fraction so the trigger lands ON the chain, not at
    # 0.85 of it -- else a clamped fraction
    # of max_seq_len (context/budget.py::safe_window_for); an undeclared window takes
    # that target and a user value above it is clamped down -- so compaction fires
    # below the server's real limit instead of a user sailing past it into an HTTP
    # 400. **On by default (OPEN-193 Task 4):** verified live against Vaayu that a
    # long COLD first request at the advertised window is served. OPEN-214: the advert
    # is now boot-stable (safe_prefix_chain.tokens = max_seq_len, Vaayu-clamped cold on
    # its own side), so the interim COLD_FIRST_REQUEST_TOKENS clamp was deleted and the
    # cold limit is read from the wire. Deriving nothing (no server, nothing
    # advertised) is byte-identical to the raw-key read, so the default-on switch
    # degrades to today's behaviour for every non-advertising endpoint. The switch
    # is also what makes it a real A/B -- off, build_model reads the raw key
    # byte-identically. One flag, same shape as output_caps / stream_out_of_graph.
    window_from_server: bool = True
    # Move the mutable prompt blocks (facts, the project listing, recall, the
    # MCP catalog, laya's hints) out of the cacheable system-prompt head and
    # onto the turn's own message, leaving a byte-identical static head the
    # Vaayu prefix cache can borrow across dispatches (OPEN-194, §7/§11.3). ON
    # by default since the live A/B kept it (2026-12-15): the coder's
    # distinct_system_digests fell from one-per-dispatch to one-per-run, its
    # cached-input ratio rose, and NO quality counter regressed (reads_deduped,
    # writes_skipped, edits_reindented, tool_routes, greenfield all stayed 0).
    # Set to false to send the pre-OPEN-194 prompt (the whole thing in the
    # system message) -- byte-for-byte the old behaviour, and the A/B's off arm.
    stable_prompt_head: bool = True
    # Ponytail's rules adapted into the coder, tester, reviewer and planner prompts
    # (OPEN-216, docs/superpowers/specs/2026-12-23-ponytail-default-behaviour-design.md).
    # "ultra" (default): write the smallest change that fully does the task, never
    # cutting validation, error handling, security or accessibility; audit the run's
    # changes at review; and the clarify stage questions the request when it can ask.
    # "full" is the same without the questioning. "off" is every prompt byte for byte
    # as before the switch existed -- the live A/B's control arm.
    ponytail: str = "ultra"


@dataclass(frozen=True)
class PermissionsConfig:
    """Enforced from Step 7 (C3.3). See the Step 7 design spec §4.

    `allow`/`deny` are `tool` or `tool:pattern` strings using real tool
    names. `floor_disable` names built-in floor rules to switch off; it is
    per-rule rather than a boolean so one legitimate exception costs one
    name instead of surrendering the whole floor (spec §4.5).
    """

    mode: str
    allow: tuple[str, ...]
    deny: tuple[str, ...]
    floor_disable: tuple[str, ...]


@dataclass(frozen=True)
class CompatConfig:
    """The two middlewares D4 kept, both opt-in."""

    task_anchor: bool
    sandbox_paths: bool


@dataclass(frozen=True)
class ToolsConfig:
    """The tool layer. Un-reserved in Step 7, which implements it.

    The oversized-tool-result threshold that would naturally live here is
    unreachable through `create_deep_agent` (TODO.md A1.47), and a key that
    silently does nothing is worse than no key.

    `shell_in_auto` is off by default. Under `--auto` nobody reads the
    command before it runs, and a shell command can write anywhere the user
    can — measured, not theorised (A1.49). Unattended runs therefore get
    the filesystem tools, which the backend genuinely confines, unless the
    user opts in once. `ask` mode is unaffected.

    `auto_branch` is off by default for the same reason in a different
    shape: it mutates the user's repository before the model has done
    anything, and nobody asked for it (Step 8 spec S8.3).

    `test_timeout` is a real key rather than a constant because Angular's
    Karma builder hangs indefinitely without a browser (C11.3), and no one
    number fits both a three-second unit suite and an integration run.

    `max_parallel_tasks` clamps the parallel loop's fan-out. `0` (the
    default) honors the server's batching hint exactly; a positive value
    lowers the fan-out to `min(server, value)` and can never raise it above
    the server's number.
    """

    shell: bool
    shell_in_auto: bool
    auto_branch: bool
    test_timeout: int
    max_parallel_tasks: int
    # Whether an unattended run may proceed on a task whose upgrade the
    # knowledge graph records as having failed before. Off: fail-safe.
    proceed_known_bad: bool = False


@dataclass(frozen=True)
class DecideConfig:
    """The laya decision layer. `calibration_dir` None means "derive from
    state/paths.py at use time"; no absolute path is baked in here."""

    enabled: bool = True
    backend: str = "auto"  # auto | mlx | torch | off ("onnx" is read as "torch")
    mlx_repo: str = "convaiinnovations/laya"
    # The torch build's checkpoint: a Hub repo id or a local directory, handed
    # to `laya.load`. `onnx_model` is read as this (OPEN-281).
    torch_model: str = "convaiinnovations/laya"
    # Where the torch build runs: "auto" lets laya pick (CUDA when present),
    # else a torch device string ("cpu", "cuda", "cuda:1"). The MLX build ignores it.
    device: str = "auto"
    calibration_dir: str | None = None
    # Refresh calibration from the run archive at run end, when it can run.
    # The fit needs torch (fit-time only): the torch build has it, so auto-fit
    # works; MLX ships none, so it is a logged no-op (Documentation/16-laya.md).
    auto_fit: bool = True


@dataclass(frozen=True)
class SkillsConfig:
    """Which skills enter an agent's prompt index. Un-reserved in Step 11b.

    One key, deliberately. `enabled = []` is the off switch, so a separate
    `enable = false` would be a second way to say the same thing.

    Names are validated against the vendored bundles at load time: an
    unknown name is a typo, and `SkillsMiddleware` *silently skips* a skill
    it cannot find, so accepting one would mean a skill that never loads
    and never explains itself.
    """

    enabled: tuple[str, ...]


@dataclass(frozen=True)
class McpConfig:
    """MCP policy. Servers themselves live in .mcp.json (C4.2).

    The split is deliberate: `.mcp.json` must stay byte-compatible with a
    Claude Code config so users paste theirs in unchanged, so every
    Rudra-specific knob lives here instead.

    `mcp_in_auto` is off for the reason `[tools] shell_in_auto` is: an MCP
    server is an arbitrary subprocess and nobody reads the call before it
    runs (A1.49). `ask` mode is unaffected.

    `allow`/`deny` are `server__tool` glob patterns. `readonly` is the set a
    read-only subagent (the reviewer) may *see*; it never decides whether a
    call is permitted -- the permission engine alone decides that.
    """

    enabled: bool
    mcp_in_auto: bool
    disabled_servers: tuple[str, ...]
    allow: tuple[str, ...]
    deny: tuple[str, ...]
    timeout: int
    readonly: tuple[str, ...]


@dataclass(frozen=True)
class TelemetryConfig:
    """Where a run reports itself, besides `.rudra/run/logs/` (OPEN-110).

    Rudra's whole support channel is a user emailing that folder
    (CLAUDE.md §8a) -- found by hand, read for secrets by hand, attached by
    hand. This section is the other half: keys here send the run to the
    user's own Langfuse project as it happens, so the maintainer can be
    given a live trace tree instead of a zip file.

    **The keys are the switch.** `enabled` defaults to true and does
    nothing on its own: with no key pair there is no client, no handler and
    no network call, which is what keeps `CLAUDE.md` §1 goal 7 (local-first)
    true for every install that did not ask for this. `enabled = false` is
    for the other case -- a key pair in `~/.config/rudra/config.toml` and
    one project that must not be traced.

    `secret_key` is `repr=False` for `ModelConfig.api_key`'s reason
    (OPEN-6): a key may be STORED and is never SHOWN, and shown-ness is
    structural rather than a convention -- it cannot reach a repr, a log
    line or a traceback frame, and `cli.py::_safe_value` masks it in
    `config list`.

    `host` carries Langfuse Cloud's EU endpoint as its default because that
    is the SDK's own, and a self-hosted instance is one line -- which is
    the answer to "does this break local-first": the endpoint is the
    user's choice, and the feature is off until they make it.
    """

    enabled: bool
    host: str
    public_key: str | None
    public_key_env: str | None
    secret_key: str | None = field(repr=False, default=None)
    secret_key_env: str | None = None
    sample_rate: float = 1.0
    timeout: int = 10
    environment: str | None = None


@dataclass(frozen=True)
class MemoryConfig:
    """Long-term memory policy (Step 14, C8.2).

    One key, deliberately. There is no `enabled`: MemPalace is mandatory
    for every user (S14.2), so a key that cannot be turned off is worse
    than no key — the reasoning that kept the tool-result threshold out
    of [tools] (A1.47).

    There is no `recall_fraction` either. The injected recall block's
    budget is a constant in context/budget.py, carrying the comment
    SESSION_LOG_ENTRIES carries: an unmeasured knob is worse than a
    constant somebody can change with evidence (S12.4). It becomes a key
    when a measurement says what it should be.
    """

    backend: str


MODEL_KEYS = frozenset(f.name for f in fields(ModelConfig))

DEFAULTS: dict[str, Any] = {
    "model": {
        "default": {
            "provider": "ollama",
            "model": "qwen3:32b",
            # base_url and max_output_tokens are deliberately None here and
            # carry their Ollama values in PROVIDERS["ollama"] instead.
            # deep_merge merges per LEAF, and TOML has no null, so a value
            # left here cannot be cleared by a user table that names only
            # `provider`/`model` -- which is how the documented Anthropic
            # config ended up pointed at localhost:11434 with an Ollama-sized
            # max_tokens (CR-D1, CR-D2).
            "base_url": None,
            "api_key_env": None,
            "api_key": None,
            "temperature": 0.3,
            "context_tokens": None,
            "max_output_tokens": None,
            "timeout": 300,
        }
    },
    "agent": {
        "verbose": False,
        "max_fix_attempts": 3,
        "max_questions": 5,
        "max_invocation_seconds": 1200,
        "stream_tokens": True,
        "debug_log": True,
        "prompt_log": True,
        "run_archive": True,
        "output_caps": True,
        "summary_max_tokens": 250,
        "stream_out_of_graph": True,
        "window_from_server": True,
        "stable_prompt_head": True,
        "ponytail": "ultra",
    },
    "permissions": {"mode": "ask", "allow": [], "deny": [], "floor_disable": []},
    "compat": {"task_anchor": False, "sandbox_paths": False},
    "tools": {
        "shell": True,
        "shell_in_auto": False,
        "auto_branch": False,
        "test_timeout": 600,
        "max_parallel_tasks": 0,
        "proceed_known_bad": False,
    },
    "decide": {
        "enabled": True,
        "backend": "auto",
        "mlx_repo": "convaiinnovations/laya",
        "torch_model": "convaiinnovations/laya",
        "device": "auto",
        "calibration_dir": None,
        "auto_fit": True,
    },
    # The nine DEFAULT_ENABLED ships as data in rudra.skills.registry, not
    # duplicated here -- loader.py fills it in when the key is absent.
    "skills": {},
    # No server ships enabled (S13.4): every candidate duplicates something
    # Rudra already gates natively, and a default server is an unrequested
    # subprocess. Servers live in .mcp.json; this is policy only.
    "mcp": {
        "enabled": True,
        "mcp_in_auto": False,
        "disabled_servers": [],
        "allow": [],
        "deny": [],
        "timeout": 60,
        "readonly": [],
    },
    # The palace itself lives at <project>/.rudra/memory/palace/ via
    # rudra_paths() — never a config key, because D15 owns that layout.
    "memory": {
        "backend": "chroma",
    },
    # Off in effect, on by switch (OPEN-110): `enabled` is true and the KEYS
    # are what turns tracing on, so an install that never configures Langfuse
    # makes no network call and pays nothing. See TelemetryConfig.
    "telemetry": {
        "enabled": True,
        "host": "https://cloud.langfuse.com",
        "public_key": None,
        "public_key_env": None,
        "secret_key": None,
        "secret_key_env": None,
        "sample_rate": 1.0,
        "timeout": 10,
        "environment": None,
    },
}

__all__ = [
    "BUILTIN_ROLES",
    "DEFAULTS",
    "DISABLEABLE_FLOOR_RULES",
    "FLOOR_RULE_NAMES",
    "MODEL_KEYS",
    "RESERVED_SECTIONS",
    "McpConfig",
    "MemoryConfig",
    "SkillsConfig",
    "TelemetryConfig",
    "VALID_MEMORY_BACKENDS",
    "VALID_MODES",
    "VALID_PROVIDERS",
    "AgentConfig",
    "CompatConfig",
    "DecideConfig",
    "ModelConfig",
    "PermissionsConfig",
    "ToolsConfig",
]
