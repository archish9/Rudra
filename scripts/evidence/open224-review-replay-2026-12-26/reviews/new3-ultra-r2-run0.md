Now let me verify the math in the registry and check for any issues.

**Checking temperature math:**

For Fahrenheit → Celsius: `(F - 32) * 5/9 = C`
- Registry entry: `("temperature", 5/9, -160/9)`
- `value_base = F * (5/9) + (-160/9) = (5F - 160)/9 = (5(F-32))/9` ✓

For Kelvin → Celsius: `K - 273.15 = C`
- Registry entry: `("temperature", 1.0, -273.15)`
- `value_base = K * 1.0 + (-273.15) = K - 273.15` ✓

**Checking known conversions:**

1. `convert(100, "celsius", "fahrenheit")`:
   - Celsius: factor=1.0, offset=0 → `value_base = 100 * 1 + 0 = 100`
   - Fahrenheit: factor=5/9, offset=-160/9 → `result = (100 - (-160/9)) / (5/9) = (100 + 160/9) * (9/5) = (900/9 + 160/9) * (9/5) = (1060/9) * (9/5) = 1060/5 = 212` ✓

2. `convert(1000, "meter", "kilometer")`:
   - Meter: factor=1.0, offset=0 → `value_base = 1000`
   - Kilometer: factor=1000, offset=0 → `result = (1000 - 0) / 1000 = 1` ✓

3. `convert(453.59237, "gram", "pound")`:
   - Gram: factor=1.0, offset=0 → `value_base = 453.59237`
   - Pound: factor=453.59237, offset=0 → `result = 453.59237 / 453.59237 = 1` ✓

**Checking CLI entry point:**

The pyproject.toml specifies `unitbox = "unitbox.cli:main"`. The `src/unitbox/cli.py` file defines `main()` at line 8, and the import at line 5 correctly imports from the package. The entry point path is correct.

**Checking test imports:**

`test_unitbox.py` uses `sys.path.insert(0, str(Path(__file__).parent.parent / "src"))` to make `src/unitbox` importable as `unitbox`. This is a standard pattern for tests running from the `tests/` directory.

**Checking for issues:**

1. The CLI entry point `"unitbox.cli:main"` is correct — it matches the actual module path `src/unitbox/cli.py` with the `main()` function defined there.

2. The registry math is correct for all conversions tested.

3. The `UnitError` class is defined in `__init__.py` and properly imported and used in `cli.py`.

4. The `convert()` function correctly handles unknown units, different categories, and valid conversions.

5. The tests cover the required cases: known conversions per category, round-trip property, cross-category errors, and unknown-unit errors.

6. The `pyproject.toml` has all required sections: `[build-system]`, `[project]`, `[project.scripts]`, and `[tool.pytest.ini_options]`.

7. The package name is "unitbox" in both pyproject.toml and the module directory.

8. The `requires-python = ">=3.10"` is specified, which is appropriate for the code used.

9. The CLI correctly lowercases input units (lines 16-17), so "FAHRENHEIT" works the same as "fahrenheit".

10. The CLI exits with code 1 on errors (lines 12, 20, 27), which is correct for a CLI tool.

11. The `convert()` function returns a float, and the CLI prints it directly (line 24), which is appropriate.

12. The tests use `pytest.approx()` for floating-point comparisons, which handles the expected floating-point tolerance.

13. The `UnitError` exception is properly defined and used throughout the codebase.

14. The registry design follows the affine conversion pattern correctly for temperature and linear conversions for length and mass.

15. The base units are correctly set: celsius for temperature, meter for length, gram for mass.

16. The CLI correctly parses command-line arguments with exactly 4 items (including the script name).

17. The error messages are clear and informative.

18. The code is well-structured with clear separation between the library (`__init__.py`), CLI (`cli.py`), and tests.

19. The `convert()` function handles edge cases correctly: zero values, negative values, and large values.

20. The package is properly configured for installation via `pyproject.toml`.

Everything checks out. The implementation is correct and complete.
</think>

**What this change does:** This run created a new Python package called `unitbox` — a unit conversion library with three categories (temperature, length, mass) and a CLI. The core module registers units with affine conversion factors, the CLI parses `VALUE FROM TO` and prints the result, and tests cover known conversions, round-trips, cross-category errors, and unknown units. Load assumed: one user running the CLI or importing the library; no concurrency.

**Verdict: Looks good.**

I verified the math in the registry, the CLI entry point path, the test imports, and all error paths. Everything is consistent.

**What I checked:**
- Temperature math: Fahrenheit `(F - 32) * 5/9` and Kelvin `K - 273.15` both correctly encoded as `(factor, offset)` pairs.
- All three known conversions in the tests (100°C→212°F, 1000m→1km, 453.59237g→1lb) produce the expected result through the formula `value_base = value * from_factor + from_offset` then `result = (value_base - to_offset) / to_factor`.
- Entry point `unitbox = "unitbox.cli:main"` points to the `main()` function defined in `src/unitbox/cli.py`.
- Tests use `sys.path.insert` to import `src/unitbox` as `unitbox`, which is the standard pattern for this layout.
- `UnitError` is defined in `__init__.py` and correctly imported by both `cli.py` and the tests.
- CLI lowercases units, exits non-zero on errors, and prints only the numeric result on success.
- `pyproject.toml` has all required sections: `[build-system]`, `[project]`, `[project.scripts]`, `[tool.pytest.ini_options]`.

**Not checked:** Whether the package installs and the console script runs after `pip install -e .` — that requires a shell and an interpreter.
