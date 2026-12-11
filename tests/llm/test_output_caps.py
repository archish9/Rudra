"""Per-role output caps on the self-hosted entries (OPEN-190).

Rudra sends `max_tokens` on every Vaayu / openai_compatible request so the
server can size its admission reservation and no reply can decode for hours.
The caps ride on the two self-hosted ProviderEntries, NOT in DEFAULTS: a
DEFAULTS value cannot be cleared by a project TOML (TOML has no null), so a
Vaayu-tuned ceiling would stick on a hosted-provider user permanently
(§11.4, CR-D1/CR-D2). These tests assert the caps reach only the two
measured providers, that the user's own value overrides them, and that no
other provider inherits anything.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest

from rudra.config import AgentConfig
from rudra.config.loader import build_config
from rudra.llm import build_model
from rudra.llm.providers import PROVIDERS
from tests.test_llm_factory import make_config


@dataclass(frozen=True)
class _Settings:
    """Stand-in for ModelConfig — build_kwargs only reads attributes.

    `max_output_tokens` defaults to None (unlike the suite's other
    FakeSettings) so the entry's role cap / provider default is what the
    tests exercise; a non-None value here is the user's own override.
    """

    base_url: str | None = None
    temperature: float | None = None
    max_output_tokens: int | None = None
    context_tokens: int | None = None
    timeout: int | None = None


def _settings(**overrides: Any) -> _Settings:
    return _Settings(**overrides)


def test_vaayu_caps_the_coder_at_two_thousand() -> None:
    kwargs = PROVIDERS["vaayu"].build_kwargs(_settings(), role="coder")
    assert kwargs["max_tokens"] == 2000


def test_vaayu_caps_the_reviewer_lower_than_the_coder() -> None:
    v = PROVIDERS["vaayu"]
    assert (
        v.build_kwargs(_settings(), role="reviewer")["max_tokens"]
        < v.build_kwargs(_settings(), role="coder")["max_tokens"]
    )


def test_the_default_role_cap_is_generous_because_agents_md_outlives_the_run() -> None:
    assert PROVIDERS["vaayu"].build_kwargs(_settings(), role="default")["max_tokens"] >= 4000


def test_openai_compatible_gets_the_same_caps() -> None:
    assert (
        PROVIDERS["openai_compatible"].build_kwargs(_settings(), role="coder")["max_tokens"]
        == PROVIDERS["vaayu"].build_kwargs(_settings(), role="coder")["max_tokens"]
    )


@pytest.mark.parametrize("name", ["ollama", "anthropic", "openai", "google"])
def test_no_other_provider_gains_a_role_cap(name: str) -> None:
    assert PROVIDERS[name].role_max_output_tokens is None


def test_ollama_still_emits_its_own_provider_default() -> None:
    assert PROVIDERS["ollama"].build_kwargs(_settings(), role="coder")["num_predict"] == 131072


def test_an_explicit_user_value_beats_the_role_cap() -> None:
    s = _settings(max_output_tokens=9999)
    assert PROVIDERS["vaayu"].build_kwargs(s, role="coder")["max_tokens"] == 9999


def test_an_unknown_role_falls_back_and_emits_nothing_for_vaayu() -> None:
    assert "max_tokens" not in PROVIDERS["vaayu"].build_kwargs(_settings(), role="weird")


def test_the_old_positional_call_still_works() -> None:
    PROVIDERS["vaayu"].build_kwargs(_settings())  # must not raise


def test_no_cap_reaches_the_wire_as_an_explicit_none() -> None:
    kwargs = PROVIDERS["anthropic"].build_kwargs(_settings(), role="coder")
    assert "max_tokens" not in kwargs or kwargs["max_tokens"] is not None


# --- Task 2: the [agent] output_caps switch -------------------------------


def _vaayu_cfg(*, output_caps: bool, max_output_tokens: int | None = None) -> Any:
    """A Config whose coder role points at vaayu (no key needed), with the
    switch set. `max_output_tokens=None` lets Rudra's role cap apply; a value
    here is the user's own override."""
    cfg = make_config(
        provider="vaayu",
        model="vaayu",
        base_url="http://localhost:8000/v1",
        api_key_env=None,
        max_output_tokens=max_output_tokens,
    )
    return replace(cfg, agent=AgentConfig(verbose=False, output_caps=output_caps))


def test_output_caps_defaults_to_true(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    proj = tmp_path / "proj"
    proj.mkdir()
    cfg = build_config(proj)
    assert cfg.agent.output_caps is True


def test_output_caps_false_in_toml_is_honoured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    proj = tmp_path / "proj"
    (proj / ".rudra").mkdir(parents=True)
    (proj / ".rudra" / "config.toml").write_text("[agent]\noutput_caps = false\n")
    cfg = build_config(proj)
    assert cfg.agent.output_caps is False


def test_output_caps_true_emits_the_role_cap() -> None:
    model = build_model("coder", _vaayu_cfg(output_caps=True))
    assert model.max_tokens == 2000


def test_output_caps_false_emits_no_role_cap() -> None:
    model = build_model("coder", _vaayu_cfg(output_caps=False))
    assert model.max_tokens is None


def test_output_caps_false_still_honours_an_explicit_user_value() -> None:
    # The switch turns off RUDRA's defaults, not the user's own setting.
    model = build_model("coder", _vaayu_cfg(output_caps=False, max_output_tokens=9999))
    assert model.max_tokens == 9999
