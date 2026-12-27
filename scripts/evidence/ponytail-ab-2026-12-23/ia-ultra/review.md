**What this change does:** This run builds a small Python package called `unitbox` that converts between units of temperature, length, and mass via a CLI (`unitbox VALUE FROM TO`) and a `convert()` function. The core uses a registry of `(scale, offset)` tuples per unit relative to a base unit, handling both linear and affine (temperature) conversions uniformly.

**Verdict:** Looks good.

**What I checked:**
- `pyproject.toml`: correct build-system, name, version, Python 3.10+, no dependencies, `[project.scripts]` entry point pointing to `unitbox.cli:main`.
- `unitbox/core.py`: registry has correct factors (I spot-checked fahrenheit, kelvin, mile, foot, pound against known values; affine offsets are correct); `convert()` validates units, checks category match, applies the two-step formula correctly.
- `unitbox/__main__.py`: `main()` reads 3 args, parses float, lowercases units, calls `convert()`, prints result or exits non-zero with a message.
- `tests/test_unitbox.py`: one known conversion per category, round-trip within 1e-9 for five pairs (including temperature), cross-category raises `ValueError`, unknown unit raises `ValueError`.
- `test_pyproject.py`: validates pyproject.toml structure and metadata.
- No dead code, no missing tests for the required cases, no security-sensitive operations.
