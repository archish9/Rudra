"""Tests for pyproject.toml configuration."""

import re
from pathlib import Path


def get_pyproject_path():
    """Return the path to pyproject.toml."""
    return Path(__file__).parent.parent / "pyproject.toml"


def read_pyproject_content():
    """Read pyproject.toml content."""
    path = get_pyproject_path()
    with open(path, "r") as f:
        return f.read()


def test_pyproject_toml_exists():
    """pyproject.toml should exist at project root."""
    path = get_pyproject_path()
    assert path.exists(), "pyproject.toml should exist at project root"


def test_build_system_section_exists():
    """Build system section should exist with setuptools."""
    content = read_pyproject_content()
    
    assert "[build-system]" in content, "build-system section should exist"
    assert 'requires = ["setuptools' in content or "requires = [" in content, \
        "build-system should specify requires"
    assert "build-backend = " in content, "build-backend should be defined"


def test_project_section_exists():
    """Project section should exist with name and version."""
    content = read_pyproject_content()
    
    assert "[project]" in content, "project section should exist"
    assert 'name = "unitbox"' in content, 'package name should be "unitbox"'
    assert 'version = ' in content, "version should be defined"
    assert "requires-python = " in content, "requires-python should be defined"


def test_console_script_entry_point_exists():
    """Console script 'unitbox' should be defined."""
    content = read_pyproject_content()
    
    assert "[project.scripts]" in content, "project.scripts section should exist"
    assert "unitbox = " in content, "unitbox console script should be defined"
    assert 'unitbox = "unitbox.cli:main"' in content, \
        "unitbox script should invoke unitbox.cli:main"


def test_pytest_configured():
    """Pytest should be configured to find tests in 'tests' directory."""
    content = read_pyproject_content()
    
    assert "[tool.pytest.ini_options]" in content, \
        "pytest ini_options should be configured"
    assert 'testpaths = ["tests"]' in content, \
        'pytest should be configured to find tests in "tests" directory'


def test_package_name_is_unitbox():
    """Package name should be 'unitbox'."""
    content = read_pyproject_content()
    
    match = re.search(r'name\s*=\s*"([^"]+)"', content)
    assert match is not None, "name field should exist in [project]"
    assert match.group(1) == "unitbox", 'package name should be "unitbox"'


def test_version_is_defined():
    """Package should have a version defined."""
    content = read_pyproject_content()
    
    match = re.search(r'version\s*=\s*"([^"]+)"', content)
    assert match is not None, "version field should exist in [project]"
    assert match.group(1) == "0.1.0", 'version should be "0.1.0"'


def test_requires_python_is_defined():
    """Package should specify Python version requirement."""
    content = read_pyproject_content()
    
    match = re.search(r'requires-python\s*=\s*"([^"]+)"', content)
    assert match is not None, "requires-python should be defined"
    assert ">=3" in match.group(1), "should require Python 3.x"