"""Merge the layers, record provenance, validate once, build the dataclasses.

Precedence exists in exactly one place — `deep_merge` — and every value
carries the name of the layer that set it. That is the whole reason this
module replaced a chain of per-field `x or y or default` lookups: A5.1 and
A5.2 were both "which source won?" defects, invisible to the old shape.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from rudra.config.layers import (
    ConfigError,
    _reset_deprecation_warnings,
    builtin_layer,
    cli_layer,
    env_layer,
    project_toml_layer,
    read_toml,
    user_toml_path,
    warn_old_spelling,
)
from rudra.config.schema import (
    BUILTIN_ROLES,
    DEFAULTS,
    DISABLEABLE_FLOOR_RULES,
    FLOOR_RULE_NAMES,
    MODEL_KEYS,
    RESERVED_SECTIONS,
    VALID_MEMORY_BACKENDS,
    VALID_MODES,
    VALID_PONYTAIL_LEVELS,
    VALID_PROVIDERS,
    AgentConfig,
    CompatConfig,
    DecideConfig,
    McpConfig,
    MemoryConfig,
    ModelConfig,
    PermissionsConfig,
    SkillsConfig,
    TelemetryConfig,
    ToolsConfig,
)
from rudra.state.paths import rudra_paths

_TOP_LEVEL = (
    "model",
    "agent",
    "permissions",
    "compat",
    "tools",
    "decide",
    "skills",
    "mcp",
    "memory",
    "telemetry",
)
_AGENT_KEYS = frozenset(
    {
        "verbose",
        "max_fix_attempts",
        "max_questions",
        "max_invocation_seconds",
        "stream_tokens",
        "debug_log",
        "prompt_log",
        "run_archive",
        "output_caps",
        "summary_max_tokens",
        "stream_out_of_graph",
        "window_from_server",
        "stable_prompt_head",
        "ponytail",
    }
)
_PERMISSION_KEYS = frozenset({"mode", "allow", "deny", "floor_disable"})
_COMPAT_KEYS = frozenset({"task_anchor", "sandbox_paths"})
_SKILLS_KEYS = frozenset({"enabled"})
_TOOLS_BOOL_KEYS = frozenset({"shell", "shell_in_auto", "auto_branch", "proceed_known_bad"})
_TOOLS_INT_KEYS = frozenset({"test_timeout", "max_parallel_tasks"})
_TOOLS_KEYS = _TOOLS_BOOL_KEYS | _TOOLS_INT_KEYS
_DECIDE_KEYS = frozenset(
    {"enabled", "backend", "mlx_repo", "torch_model", "device", "calibration_dir", "auto_fit"}
)
# Old spellings in [decide], still read (OPEN-281). The backend called "onnx"
# never loaded anything: it called a laya function that does not exist, and
# its replacement loads a torch checkpoint, so both names changed.
_DECIDE_OLD_KEYS = {"onnx_model": "torch_model"}
_DECIDE_OLD_BACKENDS = {"onnx": "torch"}
_MCP_BOOL_KEYS = frozenset({"enabled", "mcp_in_auto"})
_MCP_LIST_KEYS = frozenset({"disabled_servers", "allow", "deny", "readonly"})
_MCP_KEYS = _MCP_BOOL_KEYS | _MCP_LIST_KEYS | frozenset({"timeout"})
_MEMORY_KEYS = frozenset({"backend"})
_TELEMETRY_STR_KEYS = frozenset(
    {"host", "public_key", "public_key_env", "secret_key", "secret_key_env", "environment"}
)
_TELEMETRY_KEYS = _TELEMETRY_STR_KEYS | frozenset({"enabled", "sample_rate", "timeout"})
_POSITIVE_INT_KEYS = ("context_tokens", "max_output_tokens", "timeout")


def deep_merge(layers: list[tuple[str, dict]]) -> tuple[dict[str, Any], dict[str, str]]:
    """Merge layer dicts in order, per leaf, recording who set what.

    Returns the merged mapping and a dotted-key -> layer-name provenance map.
    Merging per leaf (not per table) is what lets a project override one key
    of `[model.planner]` without erasing its siblings from the user file.
    """
    merged: dict[str, Any] = {}
    provenance: dict[str, str] = {}

    def walk(target: dict[str, Any], source: dict[str, Any], layer: str, prefix: str) -> None:
        for key, value in source.items():
            dotted = f"{prefix}{key}"
            if isinstance(value, dict):
                node = target.get(key)
                if not isinstance(node, dict):
                    node = {}
                    target[key] = node
                walk(node, value, layer, f"{dotted}.")
            else:
                target[key] = value
                provenance[dotted] = layer

    for name, layer_dict in layers:
        walk(merged, layer_dict, name, "")
    return merged, provenance


def _rename_old_decide_spellings(layer: dict[str, Any], where: str) -> dict[str, Any]:
    """One layer with its old [decide] spellings renamed, before any merge.

    Renamed inside the layer that wrote them, never after the merge, so
    precedence is still decided by `deep_merge` alone: a project file's
    `onnx_model` beats a user file's `torch_model` exactly as a project file's
    `torch_model` would. Both spellings in ONE layer is an error, because
    nothing says which the user meant.
    """
    table = layer.get("decide")
    if not isinstance(table, dict):
        return layer
    renamed = dict(table)
    for old, new in _DECIDE_OLD_KEYS.items():
        if old not in renamed:
            continue
        if new in renamed:
            raise ConfigError(
                f"[decide] sets both {old} and {new} in {where}. {old} is the old "
                f"spelling of {new}; keep only {new}."
            )
        renamed[new] = renamed.pop(old)
        warn_old_spelling(
            f"decide.{old}@{where}",
            f"[decide] {old} in {where} is the old spelling of {new}, and is read as "
            f"{new}. Rename it.",
        )
    backend = renamed.get("backend")
    if isinstance(backend, str) and backend in _DECIDE_OLD_BACKENDS:
        renamed["backend"] = _DECIDE_OLD_BACKENDS[backend]
        warn_old_spelling(
            f"decide.backend={backend}@{where}",
            f'[decide] backend = "{backend}" in {where} is the old name of '
            f'"{renamed["backend"]}", and is read as "{renamed["backend"]}". Rename it.',
        )
    return {**layer, "decide": renamed}


def _where(provenance: dict[str, str], sources: dict[str, Path | None], dotted: str) -> str:
    layer = provenance.get(dotted)
    path = sources.get(layer) if layer else None
    if path:
        return str(path)
    return f"the {layer} layer" if layer else "configuration"


def _suggest(unknown: str, valid: frozenset[str] | tuple[str, ...]) -> str:
    close = difflib.get_close_matches(unknown, sorted(valid), n=1)
    if close:
        return f" Did you mean '{close[0]}'?"
    return f" Valid keys: {', '.join(sorted(valid))}."


def validate(
    merged: dict[str, Any], provenance: dict[str, str], sources: dict[str, Path | None]
) -> None:
    """Reject anything the rest of the program would otherwise misread.

    Unknown keys are fatal because the common case is a typo, and silently
    ignoring one means the user's setting never applies with no signal.
    """
    for section in merged:
        if section in RESERVED_SECTIONS:
            raise ConfigError(f"[{section}] is {RESERVED_SECTIONS[section]}.")
        if section not in _TOP_LEVEL:
            raise ConfigError(f"Unknown section [{section}].{_suggest(section, _TOP_LEVEL)}")
        # Shape, not just name. Everything below iterates these as tables,
        # so a scalar (`model = 5`) raised `TypeError: 'int' object is not
        # iterable` out of validate() -- and _load_config_or_exit catches
        # only ConfigError, so the user got a full traceback for a
        # malformed config file, which its own docstring says must never
        # happen (CR-D5).
        if not isinstance(merged[section], dict):
            raise ConfigError(
                f"[{section}] must be a table of settings, not {type(merged[section]).__name__}."
            )

    for role, settings in merged.get("model", {}).items():
        if not isinstance(settings, dict):
            raise ConfigError(
                f"[model.{role}] must be a table of settings, not {type(settings).__name__}."
            )
        for key, value in settings.items():
            dotted = f"model.{role}.{key}"
            if key not in MODEL_KEYS:
                raise ConfigError(
                    f"Unknown key '{key}' in [model.{role}] "
                    f"({_where(provenance, sources, dotted)}).{_suggest(key, MODEL_KEYS)}"
                )
            if key == "provider" and value not in VALID_PROVIDERS:
                raise ConfigError(
                    f"Unknown provider '{value}' in [model.{role}] "
                    f"({_where(provenance, sources, dotted)}). "
                    f"Valid providers: {', '.join(sorted(VALID_PROVIDERS))}."
                )
            if key in _POSITIVE_INT_KEYS and value is not None:
                if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                    raise ConfigError(
                        f"{key} in [model.{role}] must be a positive integer, got {value!r} "
                        f"({_where(provenance, sources, dotted)})."
                    )
            if key == "temperature" and value is not None:
                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    raise ConfigError(
                        f"temperature in [model.{role}] must be a number, got {value!r}."
                    )
            # The type only -- never the value, and never a repr of it.
            # Every other branch here interpolates `value` into its message,
            # which for this one key would print the secret (C1.5).
            if key == "api_key" and value is not None and not isinstance(value, str):
                raise ConfigError(
                    f"api_key in [model.{role}] must be a string, got "
                    f"{type(value).__name__} ({_where(provenance, sources, dotted)})."
                )

    agent = merged.get("agent", {})
    for key in agent:
        if key not in _AGENT_KEYS:
            raise ConfigError(f"Unknown key '{key}' in [agent].{_suggest(key, _AGENT_KEYS)}")

    # These booleans were the only [agent] values never type-checked, and
    # they are coerced with bare bool() -- so `verbose = "false"` was True,
    # because a non-empty string is truthy. The quoted spelling of "off"
    # meant "on", silently enabling untruncated-payload tracing and token
    # streaming. Every other section already rejects a wrong type (CR-D3).
    # `debug_log` joined the list with OPEN-7 for the same reason, and it
    # defaults to ON -- so the truthiness bug there would be inverted and
    # worse: `debug_log = "false"` would keep writing the log.
    for key in (
        "verbose",
        "stream_tokens",
        "debug_log",
        "prompt_log",
        "run_archive",
        "output_caps",
        "stable_prompt_head",
    ):
        value = agent.get(key)
        if value is not None and not isinstance(value, bool):
            raise ConfigError(f"{key} in [agent] must be true or false, got {value!r}.")

    attempts = agent.get("max_fix_attempts")
    if attempts is not None and (
        not isinstance(attempts, int) or isinstance(attempts, bool) or attempts < 1
    ):
        # Zero would make every task block without the coder running once,
        # which looks like a broken model rather than a config mistake.
        raise ConfigError(
            f"max_fix_attempts in [agent] must be a whole number of 1 or more, got {attempts!r}."
        )

    questions = agent.get("max_questions")
    if questions is not None and (
        not isinstance(questions, int) or isinstance(questions, bool) or questions < 0
    ):
        # 0 is legal here, unlike max_fix_attempts: it is how an
        # unattended workflow says "never ask" in config rather than at
        # the command line.
        raise ConfigError(
            f"max_questions in [agent] must be a whole number of 0 or more, got {questions!r}."
        )

    seconds = agent.get("max_invocation_seconds")
    if seconds is not None and (
        not isinstance(seconds, int) or isinstance(seconds, bool) or seconds < 0
    ):
        # 0 is legal, like max_questions and unlike max_fix_attempts: it is
        # how a user on a very slow provider says "no time bound" without
        # losing the call ceiling, which is a separate guard (OPEN-91).
        raise ConfigError(
            "max_invocation_seconds in [agent] must be a whole number of 0 or more, "
            f"got {seconds!r}."
        )

    summary_cap = agent.get("summary_max_tokens")
    if summary_cap is not None and (
        not isinstance(summary_cap, int) or isinstance(summary_cap, bool) or summary_cap < 0
    ):
        # 0 is legal, like max_questions: it is how a measured A-arm asks for
        # the pre-change behaviour (no Rudra cap on the compaction summary).
        raise ConfigError(
            "summary_max_tokens in [agent] must be a whole number of 0 or more, "
            f"got {summary_cap!r}."
        )

    # OPEN-216: a string enum, refused the way permissions.mode is below. A
    # non-string (`ponytail = true`, as if it were an on/off switch) is refused
    # by the same membership test, with the same message.
    level = agent.get("ponytail", "ultra")
    if not isinstance(level, str) or level not in VALID_PONYTAIL_LEVELS:
        raise ConfigError(
            f"Unknown ponytail level {level!r} "
            f"({_where(provenance, sources, 'agent.ponytail')}). "
            f"Valid levels: {', '.join(VALID_PONYTAIL_LEVELS)}."
        )

    permissions = merged.get("permissions", {})
    for key in permissions:
        if key not in _PERMISSION_KEYS:
            raise ConfigError(
                f"Unknown key '{key}' in [permissions].{_suggest(key, _PERMISSION_KEYS)}"
            )
    mode = permissions.get("mode")
    if mode not in VALID_MODES:
        raise ConfigError(
            f"Unknown permissions mode '{mode}' "
            f"({_where(provenance, sources, 'permissions.mode')}). "
            f"Valid modes: {', '.join(VALID_MODES)}."
        )
    for key in ("allow", "deny", "floor_disable"):
        value = permissions.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ConfigError(f"[permissions] {key} must be a list of strings, got {value!r}.")
    # A typo must be fatal here specifically: silently ignoring one leaves a
    # floor rule armed that the user believes they turned off, and they find
    # out by being blocked mid-run.
    for name in permissions.get("floor_disable", []):
        if name == "outside-root":
            raise ConfigError(
                "[permissions] floor_disable cannot contain 'outside-root'. "
                "Writes, edits and deletes are confined to the project by the "
                "file-access layer itself, not by this rule, so disabling it "
                "would change nothing and silently redirect the write back "
                "into the project. Shell commands are not confined by it "
                f"either. Disableable rules: {', '.join(DISABLEABLE_FLOOR_RULES)}. "
                "See Documentation/09-permissions.md."
            )
        if name not in FLOOR_RULE_NAMES:
            raise ConfigError(
                f"Unknown floor rule '{name}' in [permissions] floor_disable "
                f"({_where(provenance, sources, 'permissions.floor_disable')})."
                f"{_suggest(name, FLOOR_RULE_NAMES)}"
            )

    for key, value in merged.get("compat", {}).items():
        if key not in _COMPAT_KEYS:
            raise ConfigError(f"Unknown key '{key}' in [compat].{_suggest(key, _COMPAT_KEYS)}")
        if not isinstance(value, bool):
            raise ConfigError(f"[compat] {key} must be true or false, got {value!r}.")

    for key in merged.get("decide", {}):
        if key not in _DECIDE_KEYS:
            raise ConfigError(f"Unknown key '{key}' in [decide].{_suggest(key, _DECIDE_KEYS)}")

    for key, value in merged.get("tools", {}).items():
        if key not in _TOOLS_KEYS:
            raise ConfigError(f"Unknown key '{key}' in [tools].{_suggest(key, _TOOLS_KEYS)}")
        if key in _TOOLS_BOOL_KEYS:
            if not isinstance(value, bool):
                raise ConfigError(f"[tools] {key} must be true or false, got {value!r}.")
            continue
        # bool is a subclass of int, so `test_timeout = true` would otherwise
        # pass isinstance and quietly become a one-second timeout.
        if isinstance(value, bool) or not isinstance(value, int):
            unit = "" if key == "max_parallel_tasks" else " of seconds"
            raise ConfigError(f"[tools] {key} must be a whole number{unit}, got {value!r}.")
        if key == "max_parallel_tasks":
            # A count, not a duration: 0 is meaningful (honor the server).
            if value < 0:
                raise ConfigError(f"[tools] {key} must be 0 or greater, got {value!r}.")
        elif value <= 0:
            raise ConfigError(f"[tools] {key} must be greater than 0, got {value!r}.")

    for key, value in merged.get("mcp", {}).items():
        if key not in _MCP_KEYS:
            raise ConfigError(f"Unknown key '{key}' in [mcp].{_suggest(key, _MCP_KEYS)}")
        if key in _MCP_BOOL_KEYS:
            if not isinstance(value, bool):
                raise ConfigError(f"[mcp] {key} must be true or false, got {value!r}.")
        elif key in _MCP_LIST_KEYS:
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise ConfigError(f"[mcp] {key} must be a list of strings, got {value!r}.")
        else:
            # bool is a subclass of int, so `timeout = true` would otherwise
            # pass isinstance and quietly become a one-second timeout.
            if isinstance(value, bool) or not isinstance(value, int):
                raise ConfigError(f"[mcp] {key} must be a whole number of seconds, got {value!r}.")
            if value <= 0:
                raise ConfigError(f"[mcp] {key} must be greater than 0, got {value!r}.")

    for key, value in merged.get("memory", {}).items():
        if key not in _MEMORY_KEYS:
            raise ConfigError(f"Unknown key '{key}' in [memory].{_suggest(key, _MEMORY_KEYS)}")
        if not isinstance(value, str) or value not in VALID_MEMORY_BACKENDS:
            valid = ", ".join(sorted(VALID_MEMORY_BACKENDS))
            raise ConfigError(f"[memory] backend must be one of {valid}, got {value!r}.")

    _validate_telemetry(merged.get("telemetry", {}))

    _validate_skills(merged.get("skills", {}))


def _validate_telemetry(section: dict[str, Any]) -> None:
    """Reject a [telemetry] section the client could not be built from.

    Typos are fatal here for the reason they are everywhere else in this
    file, and the reason bites harder in this section than most: a
    misspelled key means a user who believes their runs are being traced
    is not being traced, and finds out when they are asked for a trace
    that does not exist.
    """
    for key, value in section.items():
        if key not in _TELEMETRY_KEYS:
            raise ConfigError(
                f"Unknown key '{key}' in [telemetry].{_suggest(key, _TELEMETRY_KEYS)}"
            )
        if key == "enabled":
            if not isinstance(value, bool):
                raise ConfigError(f"[telemetry] enabled must be true or false, got {value!r}.")
        elif key == "sample_rate":
            # bool is a subclass of int, so `sample_rate = true` would
            # otherwise pass as 1.0 -- the [tools] test_timeout trap.
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ConfigError(
                    f"[telemetry] sample_rate must be a number between 0 and 1, got {value!r}."
                )
            if not 0.0 <= float(value) <= 1.0:
                raise ConfigError(
                    f"[telemetry] sample_rate must be between 0 and 1, got {value!r}."
                )
        elif key == "timeout":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ConfigError(
                    f"[telemetry] timeout must be a whole number of seconds, got {value!r}."
                )
            if value <= 0:
                raise ConfigError(f"[telemetry] timeout must be greater than 0, got {value!r}.")
        elif value is not None and not isinstance(value, str):
            raise ConfigError(f"[telemetry] {key} must be a string, got {value!r}.")

    host = section.get("host")
    if isinstance(host, str) and not host.startswith(("http://", "https://")):
        # Named rather than accepted, because the SDK would take it, fail
        # every export in a background thread, and say so nowhere the user
        # is looking.
        raise ConfigError(f"[telemetry] host must start with http:// or https://, got {host!r}.")


def _build_telemetry(merged: dict[str, Any]) -> TelemetryConfig:
    """The [telemetry] policy. Mirrors _build_mcp so the two read alike."""
    section = {**DEFAULTS["telemetry"], **merged.get("telemetry", {})}
    return TelemetryConfig(
        enabled=bool(section["enabled"]),
        host=str(section["host"]),
        public_key=section["public_key"] or None,
        public_key_env=section["public_key_env"] or None,
        secret_key=section["secret_key"] or None,
        secret_key_env=section["secret_key_env"] or None,
        sample_rate=float(section["sample_rate"]),
        timeout=int(section["timeout"]),
        environment=section["environment"] or None,
    )


def _build_skills(merged: dict[str, Any]) -> SkillsConfig:
    """The enabled set, defaulting to what the bundles ship.

    The default lives in `rudra.skills.registry`, not in DEFAULTS, so the
    shipped set is declared once beside the corpus it describes. Imported
    here rather than at module scope for the circular-import reason
    `_validate_skills` explains.
    """
    from rudra.skills.registry import DEFAULT_ENABLED

    section = merged.get("skills", {})
    if "enabled" not in section:
        return SkillsConfig(enabled=tuple(sorted(DEFAULT_ENABLED)))
    return SkillsConfig(enabled=tuple(section["enabled"]))


def _build_mcp(merged: dict[str, Any]) -> McpConfig:
    """The [mcp] policy, with list keys frozen into tuples.

    Built here rather than by splatting the merged dict, because DEFAULTS
    carries lists and every other config tuple in Rudra is immutable.
    """
    section = {**DEFAULTS["mcp"], **merged.get("mcp", {})}
    return McpConfig(
        enabled=bool(section["enabled"]),
        mcp_in_auto=bool(section["mcp_in_auto"]),
        disabled_servers=tuple(section["disabled_servers"]),
        allow=tuple(section["allow"]),
        deny=tuple(section["deny"]),
        timeout=int(section["timeout"]),
        readonly=tuple(section["readonly"]),
    )


def _build_memory(merged: dict[str, Any]) -> MemoryConfig:
    """The [memory] policy. Mirrors _build_mcp so the two read alike."""
    section = {**DEFAULTS["memory"], **merged.get("memory", {})}
    return MemoryConfig(backend=str(section["backend"]))


def _validate_skills(section: dict) -> None:
    """Check [skills] against the skills that are actually vendored.

    An unknown name is fatal rather than ignored for the same reason a
    floor-rule typo is: SkillsMiddleware *silently skips* a skill it cannot
    find, so accepting a typo would leave the user believing a skill is
    active when it never loads and nothing ever says so.

    Imported here rather than at module scope: schema.py imports nothing
    from Rudra by design, and Step 6 deadlocked on exactly this shape of
    circular import.
    """
    from rudra.skills.registry import BUNDLES

    for key in section:
        if key not in _SKILLS_KEYS:
            raise ConfigError(f"Unknown key '{key}' in [skills].{_suggest(key, _SKILLS_KEYS)}")

    enabled = section.get("enabled")
    if enabled is None:
        return
    if not isinstance(enabled, list) or not all(isinstance(name, str) for name in enabled):
        raise ConfigError(
            f'[skills] enabled must be a list of skill names, e.g. ["brainstorming"], '
            f"got {enabled!r}."
        )

    known = tuple(sorted({name for bundle in BUNDLES for name in bundle.skill_names()}))
    for name in enabled:
        if name not in known:
            raise ConfigError(f"Unknown skill '{name}' in [skills] enabled.{_suggest(name, known)}")


@dataclass(frozen=True)
class Config:
    """Fully resolved configuration for one project."""

    agent: AgentConfig
    permissions: PermissionsConfig
    compat: CompatConfig
    tools: ToolsConfig
    skills: SkillsConfig
    mcp: McpConfig
    memory: MemoryConfig
    telemetry: TelemetryConfig
    models: dict[str, ModelConfig]
    # Defaulted so a Config built by hand without [decide] stays valid.
    decide: DecideConfig = field(default_factory=DecideConfig)
    provenance: dict[str, str] = field(default_factory=dict)
    sources: dict[str, Path | None] = field(default_factory=dict)
    project_root: Path | None = None

    def model_for(self, role: str) -> ModelConfig:
        """Settings for a role, falling back to `default` for unknown roles.

        Step 9 calls build_model("reviewer") before any reviewer config
        exists. Falling back beats raising, and beats shipping config keys
        for roles with no consumer yet.
        """
        return self.models.get(role, self.models["default"])

    def get_checkpoint_path(self, project_dir: Path) -> Path:
        """Where checkpoints live. Creates nothing — see TODO.md A1.43."""
        return rudra_paths(project_dir).checkpoints_db


def committed_api_key_notice(cfg: Config) -> str | None:
    """One line naming roles whose `api_key` came from the PROJECT config.

    A literal key is supported and is the point of OPEN-6, but the two
    config files differ in exposure and only provenance can tell them
    apart. `~/.config/rudra/config.toml` is a home-directory file in
    nobody's repository. `<project>/.rudra/config.toml` is the file
    `README.md` tells users to commit, so a key there is one `git add`
    from a public repository.

    A warning rather than an error: refusing would be Rudra overruling a
    user who may have a perfectly good reason (a private repo, a throwaway
    key), which is the paternalism OPEN-6 was filed against. Saying so once
    per run is the honest middle -- an inline comment in the template was
    already measured as insufficient.
    """
    roles = sorted(
        role
        for role in cfg.models
        if cfg.models[role].api_key and cfg.provenance.get(f"model.{role}.api_key") == "project"
    )
    # `[telemetry] secret_key` is the same exposure in a different section
    # (OPEN-110): a Langfuse secret key in the file README tells users to
    # commit is one `git add` from a public repository, exactly as a model
    # key is. One notice rather than two, because the remedy is identical
    # and a user who sees the first and not the second will move one key.
    telemetry_key = bool(
        getattr(getattr(cfg, "telemetry", None), "secret_key", None)
        and cfg.provenance.get("telemetry.secret_key") == "project"
    )
    if not roles and not telemetry_key:
        return None

    named = []
    if roles:
        named.append(f"api_key ({', '.join(roles)})")
    if telemetry_key:
        named.append("[telemetry] secret_key")
    return (
        f"A credential is set in this project's .rudra/config.toml: "
        f"{' and '.join(named)}. That file is documented as safe to commit, so the "
        f"key would be committed with it. Move it to ~/.config/rudra/config.toml, "
        f"or name an environment variable instead (api_key_env / secret_key_env)."
    )


def _build_models(merged: dict[str, Any]) -> dict[str, ModelConfig]:
    """Apply role inheritance AFTER the cross-layer merge.

    Doing it per layer would mean a project-level [model.planner] fails to
    inherit a user-level [model.default].
    """
    table = merged.get("model", {})
    base = dict(table.get("default", {}))
    roles = {*BUILTIN_ROLES, *table}
    models: dict[str, ModelConfig] = {}
    for role in roles:
        settings = {**base, **table.get(role, {})}
        models[role] = ModelConfig(**{key: settings.get(key) for key in MODEL_KEYS})
    return models


def build_config(
    project_root: Path | None = None,
    *,
    verbose: bool | None = None,
    permission_mode: str | None = None,
    allow_shell: bool | None = None,
    allow_mcp: bool | None = None,
    stream_tokens: bool | None = None,
    prompt_log: bool | None = None,
    output_caps: bool | None = None,
    allow_known_bad: bool | None = None,
) -> Config:
    """Read all five layers, merge, validate, construct."""
    root = Path(project_root) if project_root is not None else Path.cwd()

    # .env feeds layer 4 only, read from the project root with override=False
    # so a real environment variable still beats it (A5.1).
    load_dotenv(root / ".env")

    user_path = user_toml_path()
    user = read_toml(user_path)
    project = project_toml_layer(root)

    # Roles the env layer must recognise = builtin plus whatever TOML declared.
    # Guarded, because this runs BEFORE validate(): a scalar `model = 5` in
    # either file raised `TypeError: 'int' object is not iterable` here,
    # never reaching the ConfigError that _load_config_or_exit knows how to
    # print (CR-D5). Naming the file is worth the extra branch -- the user
    # has two config files and the error must say which one is wrong.
    for label, layer in (("user", user), ("project", project)):
        section = layer.get("model")
        if section is not None and not isinstance(section, dict):
            raise ConfigError(
                f"[model] in the {label} config must be a table of roles, "
                f"not {type(section).__name__}."
            )
    declared = {*BUILTIN_ROLES, *user.get("model", {}), *project.get("model", {})}

    project_toml = rudra_paths(root).config_toml
    user = _rename_old_decide_spellings(user, str(user_path))
    project = _rename_old_decide_spellings(project, str(project_toml))

    ordered = [
        ("builtin", builtin_layer()),
        ("user", user),
        ("project", project),
        ("env", env_layer(declared)),
        (
            "cli",
            cli_layer(
                verbose,
                permission_mode,
                allow_shell,
                allow_mcp=allow_mcp,
                stream_tokens=stream_tokens,
                prompt_log=prompt_log,
                output_caps=output_caps,
                allow_known_bad=allow_known_bad,
            ),
        ),
    ]
    merged, provenance = deep_merge(ordered)

    sources: dict[str, Path | None] = {
        "builtin": None,
        "user": user_path if user_path.exists() else None,
        "project": project_toml if project_toml.exists() else None,
        "env": None,
        "cli": None,
    }

    validate(merged, provenance, sources)

    permissions = merged.get("permissions", {})
    return Config(
        agent=AgentConfig(
            verbose=bool(merged.get("agent", {}).get("verbose", False)),
            max_fix_attempts=int(merged.get("agent", {}).get("max_fix_attempts", 3)),
            max_questions=int(merged.get("agent", {}).get("max_questions", 5)),
            max_invocation_seconds=int(merged.get("agent", {}).get("max_invocation_seconds", 1200)),
            stream_tokens=bool(merged.get("agent", {}).get("stream_tokens", True)),
            debug_log=bool(merged.get("agent", {}).get("debug_log", True)),
            prompt_log=bool(merged.get("agent", {}).get("prompt_log", True)),
            run_archive=bool(merged.get("agent", {}).get("run_archive", True)),
            output_caps=bool(merged.get("agent", {}).get("output_caps", True)),
            summary_max_tokens=int(merged.get("agent", {}).get("summary_max_tokens", 250)),
            stream_out_of_graph=bool(merged.get("agent", {}).get("stream_out_of_graph", True)),
            window_from_server=bool(merged.get("agent", {}).get("window_from_server", True)),
            stable_prompt_head=bool(merged.get("agent", {}).get("stable_prompt_head", True)),
            ponytail=str(merged.get("agent", {}).get("ponytail", "ultra")),
        ),
        permissions=PermissionsConfig(
            mode=permissions.get("mode", "ask"),
            allow=tuple(permissions.get("allow", [])),
            deny=tuple(permissions.get("deny", [])),
            floor_disable=tuple(permissions.get("floor_disable", [])),
        ),
        compat=CompatConfig(**merged.get("compat", {})),
        tools=ToolsConfig(**merged.get("tools", {})),
        decide=DecideConfig(**merged.get("decide", {})),
        skills=_build_skills(merged),
        mcp=_build_mcp(merged),
        memory=_build_memory(merged),
        telemetry=_build_telemetry(merged),
        models=_build_models(merged),
        provenance=provenance,
        sources=sources,
        project_root=root,
    )


_config: Config | None = None


def get_config(
    project_root: Path | None = None,
    *,
    verbose: bool | None = None,
    permission_mode: str | None = None,
    allow_shell: bool | None = None,
    allow_mcp: bool | None = None,
    stream_tokens: bool | None = None,
    prompt_log: bool | None = None,
    output_caps: bool | None = None,
    allow_known_bad: bool | None = None,
) -> Config:
    """Return the process-wide Config, loading it on first use.

    `project_root` is honored only on the call that actually constructs the
    Config — which is why cli.py must resolve the project path before its
    first get_config() call (TODO.md A5.2).
    """
    global _config
    if _config is None:
        _config = build_config(
            project_root,
            verbose=verbose,
            permission_mode=permission_mode,
            allow_shell=allow_shell,
            allow_mcp=allow_mcp,
            stream_tokens=stream_tokens,
            prompt_log=prompt_log,
            output_caps=output_caps,
            allow_known_bad=allow_known_bad,
        )
    return _config


def reset_config() -> None:
    """Drop the cached Config so the next get_config() re-reads everything.

    Also clears the deprecation-warning dedupe set, so a test asserting
    "warns once" is not silenced by an earlier test that already tripped it.
    This was the pre-Step-6 contract and is deliberately preserved.
    """
    global _config
    _config = None
    _reset_deprecation_warnings()


__all__ = [
    "Config",
    "ConfigError",
    "build_config",
    "committed_api_key_notice",
    "deep_merge",
    "get_config",
    "reset_config",
    "validate",
]
