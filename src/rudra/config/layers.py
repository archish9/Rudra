"""The five configuration layers (TODO.md C2.1).

Each reader returns a plain nested dict in the same shape. None of them
knows about precedence — that lives entirely in `loader.deep_merge`, which
is the point: two of this project's three config defects (A5.1, A5.2) were
"which source won?" questions that per-field resolver chains could not
answer.
"""

from __future__ import annotations

import copy
import os
import tomllib
import warnings
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from rudra.config.schema import DEFAULTS, MODEL_KEYS
from rudra.state.paths import rudra_paths

LAYER_NAMES = ("builtin", "user", "project", "env", "cli")

# OLLAMA_* -> the RUDRA_* name that replaced it (C1.3, kept one more release
# by S6.4). VERBOSE joins them per A1.42.
_DEPRECATED_VARS = {
    "OLLAMA_BASE_URL": "RUDRA_BASE_URL",
    "OLLAMA_MODEL": "RUDRA_MODEL",
    "OLLAMA_MODEL_PLANNER": "RUDRA_PLANNER_MODEL",
    "OLLAMA_MODEL_CODER": "RUDRA_CODER_MODEL",
    "OLLAMA_TEMPERATURE": "RUDRA_TEMPERATURE",
    "OLLAMA_TIMEOUT": "RUDRA_TIMEOUT",
    "OLLAMA_NUM_PREDICT": "RUDRA_MAX_OUTPUT_TOKENS",
    "VERBOSE": "RUDRA_VERBOSE",
}

# Environment variables under the RUDRA_ prefix that are not configuration.
_NON_CONFIG_VARS = frozenset({"RUDRA_LIVE_TESTS"})

_NUMERIC_MODEL_KEYS = frozenset({"temperature", "context_tokens", "max_output_tokens", "timeout"})

# RUDRA_* spellings of the [telemetry] string keys (OPEN-110). A table
# rather than five branches, and it does NOT carry `enabled`, which is a
# boolean and needs `_as_bool` -- a typo there must not fail permissive
# (CR-D4).
_TELEMETRY_VARS = {
    "LANGFUSE_HOST": "host",
    "LANGFUSE_PUBLIC_KEY": "public_key",
    "LANGFUSE_SECRET_KEY": "secret_key",
    "LANGFUSE_PUBLIC_KEY_ENV": "public_key_env",
    "LANGFUSE_SECRET_KEY_ENV": "secret_key_env",
    "TELEMETRY_ENVIRONMENT": "environment",
}

_warned_vars: set[str] = set()
"""Deduped explicitly rather than via the warnings module's per-location
filter, so "warns once per variable" is deterministically testable."""


def _reset_deprecation_warnings() -> None:
    """Test support: let a later test observe the first warning again."""
    _warned_vars.clear()


def warn_old_spelling(key: str, message: str) -> None:
    """Warn once per process that a config file uses an old spelling.

    A FutureWarning, not the DeprecationWarning `_legacy` raises: Python hides
    DeprecationWarning from end users by default, and this one is meant for the
    person who wrote the file. Deduped in the same set, so
    `_reset_deprecation_warnings` resets both.
    """
    if key in _warned_vars:
        return
    _warned_vars.add(key)
    warnings.warn(message, FutureWarning, stacklevel=3)


class ConfigError(Exception):
    """A configuration file is unreadable, malformed, or invalid.

    Always names the offending file, and the line where the source gives one.
    """


def _legacy(name: str) -> str | None:
    value = os.getenv(name)
    if value is None:
        return None
    if name not in _warned_vars:
        _warned_vars.add(name)
        warnings.warn(
            f"{name} is deprecated; use {_DEPRECATED_VARS[name]} instead. "
            f"It will be removed in the next release.",
            DeprecationWarning,
            stacklevel=4,
        )
    return value


_TRUE_WORDS = frozenset({"true", "1", "yes", "on"})
_FALSE_WORDS = frozenset({"false", "0", "no", "off", ""})


def _as_bool(raw: str, name: str) -> bool:
    """Parse a boolean env var, strictly.

    Total, and it raises rather than guessing. This used to be
    `raw.strip().lower() not in {"false","0","no","off",""}`, so anything
    unrecognised was True -- and it backs RUDRA_SHELL_IN_AUTO, the single
    opt-in that lets an unattended `--auto` run execute arbitrary shell.
    `RUDRA_SHELL_IN_AUTO=flase` silently meant "yes". A typo must not fail
    in the permissive direction, and the neighbouring paths already agree:
    the TOML spelling of the same typo is a hard error, and
    RUDRA_PERMISSIONS_MODE is validated against VALID_MODES (CR-D4).
    """
    word = raw.strip().lower()
    if word in _TRUE_WORDS:
        return True
    if word in _FALSE_WORDS:
        return False
    raise ConfigError(
        f"{name}: expected true or false, got {raw!r}. "
        f"Accepted: {', '.join(sorted(_TRUE_WORDS))} / "
        f"{', '.join(sorted(w for w in _FALSE_WORDS if w))}."
    )


def _as_number(raw: str) -> Any:
    try:
        return int(raw)
    except ValueError:
        try:
            return float(raw)
        except ValueError:
            return raw


def builtin_layer() -> dict[str, Any]:
    """Layer 1. A deep copy — callers merge into their result in place."""
    return copy.deepcopy(DEFAULTS)


def user_toml_path() -> Path:
    """Layer 2's location: `$XDG_CONFIG_HOME/rudra/`, else `~/.config/rudra/`."""
    xdg = os.getenv("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "rudra" / "config.toml"


def read_toml(path: Path) -> dict[str, Any]:
    """Parse a TOML file. Absent is `{}`; unreadable or malformed raises.

    A file that exists but cannot be read is never silently skipped — that
    would hand the user a config which looks applied and is not.
    """
    if not path.exists():
        return {}
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: invalid TOML — {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"{path}: cannot be read — {exc}") from exc


def user_toml_layer() -> dict[str, Any]:
    """Layer 2."""
    return read_toml(user_toml_path())


def project_toml_layer(project_root: Path) -> dict[str, Any]:
    """Layer 3."""
    return read_toml(rudra_paths(project_root).config_toml)


def _split_role_and_suffix(tail: str, known_roles: Iterable[str]) -> tuple[str, str]:
    """Map `PLANNER_MODEL` -> ("planner", "model"), `MODEL` -> ("default", "model").

    Roles are matched first, which is what the pre-Step-6 resolver did.
    Ambiguity is real: `RUDRA_PLANNER_MODEL` could be a suffix named
    `PLANNER_MODEL`, and only the known-role list settles it.
    """
    lowered = tail.lower()
    for role in known_roles:
        prefix = f"{role}_"
        if role != "default" and lowered.startswith(prefix):
            return role, lowered[len(prefix) :]
    return "default", lowered


def env_layer(known_roles: Iterable[str]) -> dict[str, Any]:
    """Layer 4: `RUDRA_*`, plus the deprecated shims.

    `known_roles` is the builtin set union whatever roles the merged TOML
    declared, so `[model.reviewer]` makes `RUDRA_REVIEWER_MODEL` work with no
    code change here.
    """
    roles = tuple(known_roles)
    layer: dict[str, Any] = {}

    def put(section: str, *path: str, value: Any) -> None:
        node = layer.setdefault(section, {})
        for key in path[:-1]:
            node = node.setdefault(key, {})
        node[path[-1]] = value

    for name, raw in os.environ.items():
        if not name.startswith("RUDRA_") or name in _NON_CONFIG_VARS:
            continue
        tail = name[len("RUDRA_") :]
        if tail == "VERBOSE":
            put("agent", "verbose", value=_as_bool(raw, name))
            continue
        if tail == "PERMISSIONS_MODE":
            put("permissions", "mode", value=raw.strip())
            continue
        # Before _split_role_and_suffix, which would otherwise read SHELL as
        # a role-and-suffix pair.
        if tail == "SHELL":
            put("tools", "shell", value=_as_bool(raw, name))
            continue
        if tail == "SHELL_IN_AUTO":
            put("tools", "shell_in_auto", value=_as_bool(raw, name))
            continue
        if tail == "AUTO_BRANCH":
            put("tools", "auto_branch", value=_as_bool(raw, name))
            continue
        # Also before _split_role_and_suffix: it would read TEST_TIMEOUT as
        # role "test" plus suffix "timeout", which IS a MODEL_KEY, and invent
        # a [model.test] section out of a [tools] setting.
        if tail == "TEST_TIMEOUT":
            put("tools", "test_timeout", value=_as_number(raw))
            continue
        # [telemetry], each spelled out for the reason above: every one of
        # these ends in a word `_split_role_and_suffix` would try to read as
        # a role, and a silently dropped key here means a user who believes
        # their runs are traced and is not (OPEN-110).
        if tail in _TELEMETRY_VARS:
            put("telemetry", _TELEMETRY_VARS[tail], value=raw.strip())
            continue
        if tail == "TELEMETRY_ENABLED":
            put("telemetry", "enabled", value=_as_bool(raw, name))
            continue
        role, suffix = _split_role_and_suffix(tail, roles)
        if suffix in MODEL_KEYS:
            value: Any = _as_number(raw) if suffix in _NUMERIC_MODEL_KEYS else raw
            put("model", role, suffix, value=value)

    # Deprecated shims, applied only where the modern name did not already win.
    legacy_model = _legacy("OLLAMA_MODEL")
    legacy_pairs: list[tuple[str, str, str | None]] = [
        ("default", "base_url", _legacy("OLLAMA_BASE_URL")),
        ("default", "model", legacy_model),
        ("planner", "model", _legacy("OLLAMA_MODEL_PLANNER") or legacy_model),
        ("coder", "model", _legacy("OLLAMA_MODEL_CODER") or legacy_model),
        ("default", "temperature", _legacy("OLLAMA_TEMPERATURE")),
        ("default", "timeout", _legacy("OLLAMA_TIMEOUT")),
        ("default", "max_output_tokens", _legacy("OLLAMA_NUM_PREDICT")),
    ]
    for role, key, raw_value in legacy_pairs:
        if raw_value is None:
            continue
        if layer.get("model", {}).get(role, {}).get(key) is not None:
            continue
        put(
            "model",
            role,
            key,
            value=_as_number(raw_value) if key in _NUMERIC_MODEL_KEYS else raw_value,
        )

    if "RUDRA_VERBOSE" not in os.environ:
        legacy_verbose = _legacy("VERBOSE")
        if legacy_verbose is not None:
            put("agent", "verbose", value=_as_bool(legacy_verbose, "OLLAMA_VERBOSE"))

    return layer


def cli_layer(
    verbose: bool | None,
    permission_mode: str | None,
    allow_shell: bool | None = None,
    *,
    allow_mcp: bool | None = None,
    stream_tokens: bool | None = None,
    prompt_log: bool | None = None,
    output_caps: bool | None = None,
    allow_known_bad: bool | None = None,
) -> dict[str, Any]:
    """Layer 5. Only flags the user actually passed appear."""
    layer: dict[str, Any] = {}
    agent: dict[str, Any] = {}
    if verbose is not None:
        agent["verbose"] = verbose
    if stream_tokens is not None:
        agent["stream_tokens"] = stream_tokens
    if prompt_log is not None:
        agent["prompt_log"] = prompt_log
    if output_caps is not None:
        agent["output_caps"] = output_caps
    if agent:
        layer["agent"] = agent
    if permission_mode is not None:
        layer["permissions"] = {"mode": permission_mode}
    tools: dict[str, Any] = {}
    if allow_shell is not None:
        tools["shell_in_auto"] = allow_shell
    if allow_known_bad is not None:
        tools["proceed_known_bad"] = allow_known_bad
    if tools:
        layer["tools"] = tools
    if allow_mcp is not None:
        layer["mcp"] = {"mcp_in_auto": allow_mcp}
    return layer


__all__ = [
    "LAYER_NAMES",
    "ConfigError",
    "builtin_layer",
    "cli_layer",
    "env_layer",
    "project_toml_layer",
    "read_toml",
    "user_toml_layer",
    "user_toml_path",
]
