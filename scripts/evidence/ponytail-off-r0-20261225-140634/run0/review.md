No problems found. The implementation is correct and complete:

- **pyproject.toml**: Properly configured with `[project]`, `[project.scripts]` for CLI entry point, and `[tool.pytest.ini_options]` for test discovery.
- **src/unitbox/__init__.py**: Clean public API exporting only `convert`.
- **src/unitbox/core.py**: Correct affine conversion formula (`value_in_base = value * factor + offset`, then `result = (value_in_base - to_offset) / to_factor`), proper category checking, and appropriate error messages.
- **src/unitbox/cli.py**: Correct argument count validation, proper error handling with stderr output and non-zero exit codes.
- **tests/test_unitbox.py**: Complete test coverage for known conversions (one per category), round-trip property tests with 1e-9 tolerance, cross-category error tests, and unknown-unit error tests.
