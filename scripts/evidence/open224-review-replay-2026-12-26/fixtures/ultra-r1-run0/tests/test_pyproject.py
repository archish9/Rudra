"""Tests for pyproject.toml configuration."""

import configparser
import re


def test_pyproject_toml_exists():
    """Verify pyproject.toml exists and is readable."""
    with open("pyproject.toml", "r") as f:
        content = f.read()
    assert len(content) > 0


def test_build_system_config():
    """Verify build-system section has required fields."""
    with open("pyproject.toml", "r") as f:
        content = f.read()
    
    assert "[build-system]" in content
    assert "requires" in content
    assert "build-backend" in content
    assert "setuptools" in content


def test_project_metadata():
    """Verify project metadata has required fields."""
    with open("pyproject.toml", "r") as f:
        content = f.read()
    
    assert "[project]" in content
    assert 'name = "unitbox"' in content
    assert 'version = "0.1.0"' in content
    assert 'description = "A simple unit conversion library and CLI"' in content
    assert 'requires-python = ">=3.10"' in content


def test_console_script_entry_point():
    """Verify [project.scripts] defines the unitbox CLI entry point."""
    with open("pyproject.toml", "r") as f:
        content = f.read()
    
    assert "[project.scripts]" in content
    assert 'unitbox = "unitbox.cli:main"' in content