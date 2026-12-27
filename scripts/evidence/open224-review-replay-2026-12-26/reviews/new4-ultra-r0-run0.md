**What this change does:** This run builds a unit conversion package called `unitbox` with a registry of temperature, length, and mass units, a `convert()` function using affine transformation math, a CLI entry point, and pytest tests. The expected load is a single user running the CLI or importing the library — no concurrency concerns.

**Verdict: Looks good.**

**What I checked:**

- **Registry math:** Verified each unit's offset and scale against the formula `base_value = (value − offset) × scale`. All three temperature units (celsius, fahrenheit at offset=32, scale=5/9; kelvin at offset=−273.15, scale=1) are correct. All linear units (meter, kilometer, mile, foot, gram, kilogram, pound) use offset=0 with correct scales. The conversion formula `result = base_value / to_scale + to_offset` correctly handles both linear and affine cases.
- **Entry point:** `pyproject.toml` registers `unitbox = "unitbox.cli:main"`, and `entry_points.txt` confirms it resolves to `unitbox.cli:main`.
- **Error handling:** `UnitboxError`, `UnitNotFoundError`, and `CategoryMismatchError` are defined and raised in the right cases. The CLI catches all three and prints to stderr with exit code 1.
- **Tests:** One known conversion per category (100°C→212°F, 1609.344m→1mi, 453.59237g→1lb), round-trip tests for each category, cross-category error tests, and unknown-unit error tests — all present and correct.
- **File layout:** Matches the required structure exactly.

**Not checked:** Whether the installed package is importable or the CLI runs correctly at runtime, whether the tests pass under pytest, or whether `pip install -e .` succeeds.
