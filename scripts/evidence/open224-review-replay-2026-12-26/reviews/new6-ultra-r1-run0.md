Now let me verify the conversion math by tracing through the formulas manually.

**Numbers:**

Temperature conversions use the affine formula where `value_in_base = (value * scale) + offset` and `result = (value_in_base - offset_to) / scale_to`.

- **Fahrenheit to Celsius:** `convert(32, "fahrenheit", "celsius")`
  - scale_from = 5/9, offset_from = -32 * 5/9
  - value_in_base = 32 * (5/9) + (-32 * 5/9) = 0 ✓
  - scale_to = 1.0, offset_to = 0.0
  - result = (0 - 0) / 1.0 = 0 ✓

- **Celsius to Fahrenheit:** `convert(0, "celsius", "fahrenheit")`
  - scale_from = 1.0, offset_from = 0.0
  - value_in_base = 0 * 1.0 + 0 = 0
  - scale_to = 5/9, offset_to = -32 * 5/9
  - result = (0 - (-32 * 5/9)) / (5/9) = (32 * 5/9) / (5/9) = 32 ✓

- **Celsius to Kelvin:** `convert(0, "celsius", "kelvin")`
  - scale_from = 1.0, offset_from = 0.0
  - value_in_base = 0
  - scale_to = 1.0, offset_to = -273.15
  - result = (0 - (-273.15)) / 1.0 = 273.15 ✓

- **1 mile → meter:** `convert(1, "mile", "meter")`
  - value_in_base = 1 * 1609.344 = 1609.344
  - result = 1609.344 / 1.0 = 1609.344 ✓

- **1 pound → gram:** `convert(1, "pound", "gram")`
  - value_in_base = 1 * 453.59237 = 453.59237
  - result = 453.59237 / 1.0 = 453.59237 ✓

- **1 foot → meter:** `convert(1, "foot", "meter")`
  - value_in_base = 1 * 0.3048 = 0.3048
  - result = 0.3048 / 1.0 = 0.3048 ✓

All numbers check out.

**Other checks:**

- The import in `cli.py` line 5: `from unitbox import convert` — this works because `src/unitbox/__init__.py` is the package root and exports `convert`. When installed via pip, `unitbox` resolves to `src/unitbox`. ✓
- The console script entry point `unitbox = "unitbox.cli:main"` correctly points to the `main` function in `cli.py`. ✓
- The test file imports `from src.unitbox import convert`, which works when running `pytest` from the project root with `src/` as a package. ✓
- Error messages match what the tests expect: `"Unknown unit: {from_unit}"` and `"Cannot convert between {from_category} and {to_category}"`. ✓
- Case insensitivity is handled via `.lower()` on both unit inputs. ✓
- No security issues: no user input used in paths, no secrets, no injection vectors. ✓
- No obvious scale concerns: pure in-memory math, no file I/O, no loops over user-controlled data. ✓

**Verdict: Looks good.**

Numbers:
- 32°F → 0°C ✓
- 0°C → 32°F ✓
- 0°C → 273.15 K ✓
- 1 mile → 1609.344 m ✓
- 1 lb → 453.59237 g ✓
- 1 foot → 0.3048 m ✓

Verdict: Looks good.

All conversion math is correct. The affine temperature formula is properly implemented. The registry structure, CLI interface, test coverage, and pyproject.toml configuration all match the project requirements. No bugs, security issues, or scale concerns found.

Not checked: Whether the package installs and runs correctly end-to-end (requires shell access to run pip install and the unitbox CLI).
