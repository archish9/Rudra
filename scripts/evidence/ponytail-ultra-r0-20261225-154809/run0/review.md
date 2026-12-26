What this change does: This run creates a new Python package called `unitbox` with a unit conversion registry (`core.py`), a public API (`__init__.py`), a CLI entry point (`cli.py`), and pytest tests. The registry uses an affine transformation model (offset + scale) to handle both temperature and linear unit conversions.

I assumed a single developer running tests locally and using the CLI interactively.

Verdict: Looks good.

What I checked:
- `core.py`: Registry structure, affine formula correctness (offset/scale), error types, convert() logic — all correct.
- `cli.py`: Argument count check, float parsing, exception handling, stderr + exit-1 on errors — all correct.
- `__init__.py`: Clean re-export of `convert` — correct.
- `tests/test_unitbox.py`: One known conversion per category (temp/length/mass), round-trip with tolerance, cross-category error, unknown-unit error — all four required cases covered.
- `pyproject.toml`: Package name, version, requires-python, console script entry point, pytest config — all correct.
- Egg-info files: Generated correctly by the build/install process.

Not checked: Nothing significant — all files were short and fully read.
