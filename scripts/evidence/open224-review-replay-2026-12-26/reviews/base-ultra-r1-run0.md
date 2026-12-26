What this change does: This run creates a unit conversion library with a registry-based `convert()` function and a CLI entry point. The registry stores simple-ratio multipliers for length/mass and (scale, offset) pairs for affine temperature conversions. The load assumed is a single user running the CLI or importing the library.

Verdict: Must fix — one bug, one test that will fail.

**Must fix:**

1. **CLI crashes on successful conversion** (`src/unitbox/cli.py:18`)
   - **What this is:** The `main()` function calls `convert(value, from_unit,to_unit)` with a missing space before `to_unit`.
   - **Problem:** Python parses this as a single 3-tuple argument `(value, from_unit, to_unit)` instead of three separate arguments. The `convert` function receives one argument instead of three and raises `ValueError: Unknown unit: (1.0, 'celsius', 'fahrenheit')`. The CLI then prints that error and exits non-zero, even for perfectly valid input.
   - **Fix:** Change line 18 to `result = convert(value, from_unit, to_unit)` — add the space.
   - **If we skip it:** Every successful conversion prints an error and exits non-zero. The CLI is completely broken.

2. **Tests import from wrong path** (`tests/test_unitbox.py:5`)
   - **What this is:** The test file imports `from src.unitbox import convert`.
   - **Problem:** The package is declared as `name = "unitbox"` in pyproject.toml with no `src/` layout configured, and the package lives under `src/unitbox/`. When installed, the package installs as `unitbox`, not `src.unitbox`. The import `from src.unitbox` will fail with `ModuleNotFoundError: No module named 'src'` unless the user manually adds `src/` to `PYTHONPATH`. The `test_pyproject.py` tests pass because they only read the file as text.
   - **Fix:** Change line 5 to `from unitbox import convert`. This matches the package name and works after `pip install -e .`.
   - **If we skip it:** `pytest tests/test_unitbox.py` fails with `ModuleNotFoundError` on a clean install.

**Should fix:**

3. **No test for case-insensitive unit matching** (`tests/test_unitbox.py`)
   - **What this is:** The `convert` function lowercases both units (lines 54-55), so "CELSIUS" and "celsius" should be equivalent. The test file tests that unknown units are case-insensitive (line 154), but there is no test that a *known* unit works when given in uppercase or mixed case.
   - **Problem:** If someone accidentally removes the `.lower()` calls, the known-conversion tests all still pass because they use lowercase strings. The bug only surfaces when a user types `unitbox 100 celsius fahrenheit` and the CLI passes it through — but the CLI always lowercases through `convert`, so this is low risk. Still, the asymmetry is misleading.
   - **Fix:** Add one test like `assert convert(100, "CELSIUS", "FAHRENHEIT") == pytest.approx(212.0)`.
   - **If we skip it:** The case-insensitive behavior has no positive test coverage.

4. **Test file reads pyproject.toml as text instead of parsing it** (`tests/test_pyproject.py`)
   - **What this is:** Every test in `test_pyproject.py` opens the file and does string checks like `'name = "unitbox"' in content`.
   - **Problem:** These tests pass if the string appears anywhere (even in a comment), miss typos like `name = 'unitbox'` (single quotes), and do not verify the structure is valid TOML. A malformed pyproject.toml passes all tests.
   - **Fix:** Use Python's `tomllib` (stdlib, no dependency) to parse the file and assert on actual values and types.
   - **If we skip it:** The tests give false confidence. A broken pyproject.toml that still contains the right strings passes.

Lean: -4 lines possible (the `test_pyproject.py` string checks for `requires` and `build-backend` are redundant with the `[build-system]` block check, and the `test_pyproject_toml_exists` test is subsumed by every other test that also opens the file).

Not checked: the actual runtime behavior of the CLI or library — no shell access.
