What this change does: This run creates a new unit conversion package called `unitbox` with a registry-based core module, a CLI entry point, and pytest tests. The registry uses an affine transformation formula `(value - offset) * scale` to handle both temperature (with offsets) and linear units (offset=0).

Load assumed: Single user running the CLI or importing the library; no concurrency concerns.

Numbers:
- 100°C → 212°F: (100 - 32) * (5/9) = 37.78... ✗ (should be 212.0)
- 0°C → 32°F: (0 - 32) * (5/9) = -17.78... ✗ (should be 32.0)
- 1 mile → 1609.344 m: 1 / 1609.344 = 0.000621371 ✓
- 1 pound → 453.59237 g: 1 / 453.59237 = 0.00220462 ✓

Verdict: Must fix.

**Must fix:**

1. **All temperature conversions give wrong results** (`src/unitbox/core.py:79-80`)
   - **What this is:** The conversion formula is `base_value = (value - from_def.offset) * from_def.scale` then `result = base_value / to_def.scale + to_def.offset`.
   - **Problem:** The formula is backwards. For Fahrenheit to Celsius: with fahrenheit=(32, 5/9), the code computes `(100 - 32) * (5/9) = 37.78` instead of the correct `212`. The offset and scale are swapped between the two units. The correct formula should be: convert to base by `(value + offset) / scale` and convert from base by `value * scale - offset`. Or equivalently, use the inverse scale: `base = (value - offset) / scale` and `result = base * scale + offset`.
   - **Fix:** Change line 79 to `base_value = (value - from_def.offset) / from_def.scale` and line 80 to `result = base_value * to_def.scale + to_def.offset`. This inverts the scale (divides instead of multiplies) so that the offset is subtracted first, then the scale is applied as a division.
   - **If we skip it:** Every temperature conversion is wrong by a large margin. The test `test_temperature_celsius_to_fahrenheit` will fail.

**Should fix:**

2. **CLI has a missing space on line 21** (`src/unitbox/cli.py:21`)
   - **What this is:** `convert(value,from_unit,to_unit)` — no space after the comma between `value` and `from_unit`.
   - **Problem:** This is syntactically valid Python (trailing comma), but it is inconsistent with the rest of the codebase style and harder to read.
   - **Fix:** Change to `convert(value, from_unit, to_unit)`.
   - **If we skip it:** The code works, but style is inconsistent.

**Nice to have:**

3. **UnitDefinition dataclass is unused outside the registry** (`src/unitbox/core.py:23-28`)
   - **What this is:** A frozen dataclass holds the unit definition data.
   - **Problem:** It is only used internally in the `_REGISTRY` dict. The `convert()` function accesses `.category`, `.offset`, and `.scale` attributes on these objects, but callers never see this type.
   - **Fix:** Replace `UnitDefinition` instances with plain tuples `(category, offset, scale)` in the registry, and access by index. This removes one class and makes the registry more obvious.
   - **If we skip it:** Extra abstraction with no benefit, but it does no harm.

Lean: -4 lines possible (remove the dataclass class and use tuples instead).

Not checked: Whether the package installs correctly, whether the console script runs, whether tests pass when the temperature bug is fixed.
