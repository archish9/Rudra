"""Tests for pyproject.toml metadata and structure."""

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib  # noqa: F401
from pathlib import Path


def test_pyproject_exists():
    assert Path("pyproject.toml").exists()


def test_build_system_uses_setuptools():
    with open("pyproject.toml") as f:
        data = tomllib.loads(f.read())
    assert data["build-system"]["requires"] == ["setuptools>=61.0"]
    assert data["build-system"]["build-backend"] == "setuptools.build_meta"


def test_package_name_is_unitbox():
    with open("pyproject.toml") as f:
        data = tomllib.loads(f.read())
    assert data["project"]["name"] == "unitbox"


def test_version_is_present():
    with open("pyproject.toml") as f:
        data = tomllib.loads(f.read())
    assert "version" in data["project"]


def test_requires_python_310():
    with open("pyproject.toml") as f:
        data = tomllib.loads(f.read())
    assert data["project"]["requires-python"] == ">=3.10"


def test_no_hardcoded_dependencies():
    with open("pyproject.toml") as f:
        data = tomllib.loads(f.read())
    assert data["project"].get("dependencies", []) == []


def test_cli_entry_point_registered():
    with open("pyproject.toml") as f:
        data = tomllib.loads(f.read())
    scripts = data["project"]["scripts"]
    assert "unitbox" in scripts
    assert scripts["unitbox"] == "unitbox.cli:main"