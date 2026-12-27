**No problems found.**

The implementation is correct and complete:

- **core.py**: Registry correctly handles affine temperature conversions (offset + scale) and linear conversions for length/mass. The `convert()` function properly raises `UnknownUnitError` and `CrossCategoryError` with appropriate messages.

- **__main__.py**: CLI correctly parses exactly 3 arguments, exits non-zero on errors, and prints the result on success.

- **__init__.py**: Clean public API exposing only `convert`.

- **pyproject.toml**: Properly configured with `[project]`, `[project.scripts]` for the `unitbox` console script, and pytest configuration.

- **tests/**: Both test files provide comprehensive coverage including known conversions in each category, round-trip tests, cross-category error tests, and unknown-unit error tests.
