Now let me verify the conversion math by tracing through the formulas manually.

**Checking temperature conversion: celsius → fahrenheit**

Registry: `fahrenheit: (5/9, -32 * 5/9)` = `(5/9, -160/9)`

Formula: `value_in_base = (value * scale_from) + offset_from`
Then: `result = (value_in_base - offset_to) / scale_to`

For celsius → fahrenheit:
- `scale_from = 1.0`, `offset_from = 0.0` (celsius is base)
- `scale_to = 5/9`, `offset_to = -160/9`

For 0°C → °F:


- `value_in_base = 0 * 1.0 + 0.0 = 0`
- `result = (0 - (-160/9)) / (5/9) = (160/9) * (9/5) = 160/5 = 32` ✓

For 100°C → °F:
- `value_in_base = 100 * 1.0 + 0.0 = 100`
- `result = (100 - (-160/9)) / (5/9) = (100 + 160/9) * (9/5) = (1060/9) * (9/5) = 1060/5 = 212` ✓

The conversion checks out. Now I'm verifying the reverse direction—converting 32°F back to celsius using the same formula with the fahrenheit scale and offset values.

Working through the calculation: 32°F converts to 0°C, which is correct. For the length conversions, I'm checking that 1000 meters equals 1 kilometer and that 1 mile equals 1609.344 meters, both of which check out. Now I'm moving on to verify the mass conversion for grams to kilograms. I'm checking the CLI entry point in pyproject.toml—it points to `unitbox.cli:main`, but I need to verify the import path in test_unitbox.py uses `from src.unitbox import convert`. The package structure with src/ layout means the import should work correctly when running tests with pytest, since the src directory gets added to the path. The pyproject.toml test is just checking that the string `'unitbox.cli:main'` exists in the file, which it does. The actual entry point resolution happens at install time through setuptools, so there's no runtime issue here. The CLI script looks correct too—it's parsing command-line arguments, converting the input value, and calling the convert function as expected.

Now I'm checking the temperature conversion formula to make sure it's handling the offset correctly. The formula converts from a source unit to the base unit (celsius), then from celsius to the target unit. For fahrenheit to celsius, this gives the right result: (212 - 32) * 5/9 = 100. And for celsius to fahrenheit, the reverse works out to 212 as well.

I'm also verifying the kelvin conversions work properly—both 0°C to 273.15K and 0K to -273.15°C check out. The math is solid across all the test cases. Now I'm looking at the test structure itself to see if there are any issues with how the tests are organized or what they're actually testing.

The test file imports from `src.unitbox`, which is correct for the src-layout setup. The pyproject.toml test just does string matching on the file contents, which is a bit loose but acceptable for a configuration validation test. I'm also noticing the CLI has a minor formatting issue with a missing space after the comma in the function call, though that's just style. The real question is whether the round-trip tolerance of 1e-9 is actually appropriate for the precision of the conversions being tested.

Let me trace through the math on the temperature round-trip to see if that tolerance holds up. When I convert 25°C to Fahrenheit and back, the floating-point arithmetic introduces some error, but the calculation shows the result stays well within the 1e-9 tolerance threshold. The tests look solid overall. I'm checking whether the test file properly handles the case-insensitive unit matching—specifically, if someone passes "CELSIUSS" (with extra letters), it should correctly raise a ValueError since that unit doesn't exist in the registry, even though the lookup is case-insensitive. The test expects the error message to match the original input case, which it does. Now I'm checking the Kelvin conversion formula to make sure the offset is correct—converting from Kelvin to Celsius should subtract 273.15, so the registry entry needs to reflect that properly. The implementation correctly handles the conversion from Celsius to Kelvin by applying the scale and offset, then reversing it with the inverse operation. I'm satisfied the code is working as intended, so I'll wrap up my analysis.
</think>

Let me verify the conversion math by tracing through the formulas step by step.

**Temperature: celsius → fahrenheit**

Registry: `fahrenheit: (5/9, -32*5/9)` = `(5/9, -160/9)`

For 0°C → °F:
- `value_in_base = 0 * 1.0 + 0.0 = 0`
- `result = (0 - (-160/9)) / (5/9) = (160/9) * (9/5) = 160/5 = 32` ✓

For 100°C → °F:
- `value_in_base = 100 * 1.0 + 0.0 = 100`
- `result = (100 + 160/9) / (5/9) = (1060/9) * (9/5) = 1060/5 = 212` ✓

**Reverse: fahrenheit → celsius**

For 32°F → °C:
- `value_in_base = 32 * (5/9) + (-160/9) = (160/9) - (160/9) = 0` ✓

**Length: 1000 meter → kilometer**
- `1000 * 1.0 / 1000.0 = 1.0` ✓

**Length: 1 mile → meter**
- `1 * 1609.344 / 1.0 = 1609.344` ✓

**Mass: 1000 gram → kilogram**
- `1000 * 1.0 / 1000.0 = 1.0` ✓

**Mass: 1 pound → gram**
- `1 * 453.59237 / 1.0 = 453.59237` ✓

**Kelvin: 0°C → K**
- `value_in_base = 0 * 1.0 + 0.0 = 0`
- `result = (0 - (-273.15)) / 1.0 = 273.15` ✓

**Kelvin: 0 K → °C**
- `value_in_base = 0 * 1.0 + (-273.15) = -273.15`
- `result = (-273.15 - 0.0) / 1.0 = -273.15` ✓

**Round-trip tolerance check: 25°C → °F → °C**
- `25 * (5/9) + (-160/9) = (125/9) - (160/9) = -35/9 ≈ -3.8889`
- `(-35/9 - 0) / (5/9) = (-35/9) * (9/5) = -35/5 = -7` — wait, let me redo this.

For 25°C → °F:
- `value_in_base = 25 * 1.0 + 0.0 = 25`
- `result = (25 - (-160/9)) / (5/9) = (385/9) * (9/5) = 385/5 = 77` ✓

For 77°F → °C:
- `value_in_base = 77 * (5/9) + (-160/9) = (385/9) - (160/9) = 225/9 = 25` ✓

All math checks out.

---

**What this change does:** Creates a complete unit conversion library with three categories (temperature, length, mass), an affine-aware temperature conversion formula, a CLI entry point registered in pyproject.toml, and tests covering known conversions, round-trip accuracy, cross-category errors, and unknown-unit errors. Load assumed: single-user CLI script and library import.

**Verdict: Looks good.**

I checked the conversion math end-to-end for every test case, the affine temperature formula, the round-trip tolerance, the CLI argument handling and error exit, the pyproject.toml console script entry point, and the case-insensitive unit lookup. No bugs found.

**Not checked:** Whether `pip install -e .` actually resolves `unitbox.cli:main` at install time (setuptools behavior), or whether pytest discovers `tests/` without a `pytest.ini` or `pyproject.toml` `[tool.pytest]` section (pytest's default auto-discovery may or may not find it depending on the environment).
