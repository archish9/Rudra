"""`[agent] ponytail` -- how lean Rudra's agents write (OPEN-216, design §5.1).

Values are exactly `off`, `full`, `ultra`, default `ultra`. TOML only: no env var
and no CLI flag reads it.
"""

from __future__ import annotations

import os

import pytest

from rudra.config.loader import ConfigError, build_config, reset_config


@pytest.fixture(autouse=True)
def _clean_config(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("RUDRA_", "OLLAMA_")) or name == "VERBOSE":
            monkeypatch.delenv(name, raising=False)
    reset_config()
    yield
    reset_config()


def _write(tmp_path, body: str):
    rudra = tmp_path / ".rudra"
    rudra.mkdir(parents=True, exist_ok=True)
    (rudra / "config.toml").write_text(body, encoding="utf-8")


def test_ponytail_defaults_to_ultra(tmp_path):
    assert build_config(tmp_path).agent.ponytail == "ultra"


@pytest.mark.parametrize("level", ["off", "full", "ultra"])
def test_each_level_is_accepted(tmp_path, level):
    _write(tmp_path, f'[agent]\nponytail = "{level}"\n')
    assert build_config(tmp_path).agent.ponytail == level


@pytest.mark.parametrize("raw", ['"max"', "true", '"Ultra"'])
def test_an_unknown_level_is_fatal_and_names_the_valid_ones(tmp_path, raw):
    _write(tmp_path, f"[agent]\nponytail = {raw}\n")
    with pytest.raises(ConfigError, match="off, full, ultra"):
        build_config(tmp_path)


def test_the_template_shows_the_switch():
    from rudra.config.template import CONFIG_TEMPLATE

    assert '# ponytail = "ultra"' in CONFIG_TEMPLATE
