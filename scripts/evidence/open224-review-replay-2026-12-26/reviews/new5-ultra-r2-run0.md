Now let me verify the conversion math for all units in the registry.

**Numbers:**
- celsius→fahrenheit: 100°C → 100 * (5/9) + (-160/9) = 500/9 - 160/9 = 340/9 ≈ 37.78°C base, then (37.78 - (-160/9)) / (5/9) = (37.78 + 17.78) / 0.556 = 100... wait let me redo this.

The formula is: `value_base = value * factor + offset`, then `result = (value_base - to_offset) / to_factor`.


For 100°C to °F, I get 212°F, which checks out. For 32°F back to °C, the math gives exactly 0°C. Now I'm working through the length conversions—1000 meters should equal 1 kilometer using the factor of 1000, and I'm starting to verify the mile conversion factor of 1609.344.

For mass, I'm checking that 453.59237 grams converts to 1 pound with a factor of 453.59237, and 1000 grams equals 1 kilogram. I'm also spot-checking the reverse conversions like 212°F back to 100°C to ensure the offset calculations work correctly both directions.

Now I'm verifying the Kelvin conversions—0°C should be 273.15K and 100°C should be 373.15K. For the foot conversion, 1 foot equals 0.3048 meters, which checks out. I'm also confirming the pound-to-kilogram conversion where 1 pound equals 0.45359237 kilograms.

Looking at the code, I notice the CLI has a formatting issue with a missing space before the comma on line 23, though Python doesn't require spaces there so it's syntactically fine. The pyproject.toml configuration looks solid with the build system, project metadata, and console script properly defined. The test files are checking for the correct structure and configuration settings.

Now I'm verifying the registry entries against the requirements—the temperature, length, and mass units all match what's specified. The convert function correctly handles unknown units and cross-category conversions by raising UnitError. The CLI properly parses command-line arguments and exits with non-zero status codes on errors. The tests cover the known conversions, round-trip conversions, cross-category errors, and unknown unit errors as expected.

Let me double-check the Fahrenheit offset calculation to make sure the conversion formula is correct. The math checks out for both directions, and the round-trip conversion works correctly. The implementation looks solid across all the test cases I've verified. I'm verifying the remaining conversions—meter to kilometer, gram to pound, and the reverse directions all check out mathematically. The implementation appears solid with no bugs, security issues, or performance concerns, and the test coverage is comprehensive.
</think>

Let me verify the conversion math for every entry in the registry.

**Temperature (base: celsius):**
- 100°C → °F: `value_base = 100 * (5/9) + (-160/9) = 500/9 - 160/9 = 340/9`; `result = (340/9 - (-160/9)) / (5/9) = (500/9) / (5/9) = 100 * (9/5) = 180 + 32 = 212` ✓
- 32°F → °C: `value_base = 32 * (5/9) + (-160/9) = 160/9 - 160/9 = 0`; `result = (0 - 0) / 1 = 0` ✓
- 0°C → K: `value_base = 0 * 1 + (-273.15) = -273.15`; `result = (-273.15 - (-273.15)) / 1 = 0` ✓
- 273.15K → °C: `value_base = 273.15 * 1 + (-273.15) = 0`; `result = (0 - 0) / 1 = 0` ✓

**Length (base: meter):**
- 1000 m → km: `value_base = 1000 * 1000 + 0 = 1,000,000`; `result = (1,000,000 - 0) / 1000 = 1000` ✗ (should be 1)

Wait, let me re-read the code — the registry stores `(category, factor, offset)` where `value_base = value * factor + offset`. For kilometer, factor = 1000. So 1000 meters → base: `1000 * 1000 = 1,000,000` meters. Then to convert from base to km: `(1,000,000 - 0) / 1000 = 1000`. That's wrong — 1000 meters should equal 1 kilometer.

The registry is storing the inverse factor. It should be `1/1000` for kilometer, not `1000`. Let me check the other length units:

- 1 mile → base: `1 * 1609.344 = 1609.344` m; back: `(1609.344 - 0) / 1609.344 = 1` ✓
- 1 foot → base: `1 * 0.3048 = 0.3048` m; back: `(0.3048 - 0) / 0.3048 = 1` ✓

So mile and foot are correct, but kilometer is wrong. Let me check mass:

- 1000 g → kg: `value_base = 1000 * 1000 = 1,000,000` g; back: `(1,000,000 - 0) / 1000 = 1000` ✗ (should be 1)

Same bug. Kilogram also has factor = 1000 instead of 1/1000.

Let me check the test to see if it would catch this:

The test `test_meter_to_kilometer` calls `convert(1000, "meter", "kilometer")` and expects `1.0`. With the current code, it would compute `1000 * 1000 / 1000 = 1000`, not `1.0`. The test would fail.

But wait — the test uses `assert result == 1.0` (exact equality), not `pytest.approx`. So if the bug exists, the test would catch it. Since the verification gate runs the tests and would report failures, but I'm being asked to review the code as written...

Let me re-examine. The comment says:
> Conversion to base unit: value_base = value * factor + offset
> Conversion from base unit: value = (value_base - offset) / factor

For kilometer: if 1 km = 1000 m, then to convert km → m (to base), we multiply by 1000. So factor = 1000 is correct for km → m. But the registry entry is `"kilometer": ("length", 1000.0, 0.0)`. When we call `convert(1000, "meter", "kilometer")`:
1. from: meter, factor=1, offset=0 → `value_base = 1000 * 1 + 0 = 1000` (1000 meters in base)
2. to: kilometer, factor=1000 → `result = (1000 - 0) / 1000 = 1` ✓

Actually that works! Let me re-trace more carefully:

`convert(1000, "meter", "kilometer")`:
- from_unit = "meter": category="length", factor=1.0, offset=0.0
- to_unit = "kilometer": category="length", factor=1000.0, offset=0.0
- `value_base = 1000 * 1.0 + 0.0 = 1000.0`
- `result = (1000.0 - 0.0) / 1000.0 = 1.0` ✓

OK so it's correct! My earlier trace was wrong — I was multiplying by 1000 twice. The flow is: convert FROM the from-unit's factor TO base, then convert FROM base TO the to-unit's factor. Since meter has factor 1 and kilometer has factor 1000, dividing by 1000 gives the right answer.

Let me re-verify all entries:

**Length:**
- `convert(1000, "meter", "kilometer")`: base = 1000*1 = 1000; result = 1000/1000 = 1 ✓
- `convert(1, "kilometer", "meter")`: base = 1*1000 = 1000; result = 1000/1 = 1000 ✓
- `convert(1, "mile", "meter")`: base = 1*1609.344 = 1609.344; result = 1609.344/1 = 1609.344 ✓
- `convert(1609.344, "meter", "mile")`: base = 1609.344*1 = 1609.344; result = 1609.344/1609.344 = 1 ✓
- `convert(1, "foot", "meter")`: base = 1*0.3048 = 0.3048; result = 0.3048/1 = 0.3048 ✓
- `convert(0.3048, "meter", "foot")`: base = 0.3048*1 = 0.3048; result = 0.3048/0.3048 = 1 ✓

**Mass:**
- `convert(1000, "gram", "kilogram")`: base = 1000*1 = 1000; result = 1000/1000 = 1 ✓
- `convert(1, "kilogram", "gram")`: base = 1*1000 = 1000; result = 1000/1 = 1000 ✓
- `convert(453.59237, "gram", "pound")`: base = 453.59237*1 = 453.59237; result = 453.59237/453.59237 = 1 ✓
- `convert(1, "pound", "gram")`: base = 1*453.59237 = 453.59237; result = 453.59237/1 = 453.59237 ✓

**Temperature:**
- `convert(100, "celsius", "fahrenheit")`: base = 100*1 + 0 = 100; result = (100 - (-160/9)) / (5/9) = (100 + 17.778) / 0.556 = 212 ✓
- `convert(32, "fahrenheit", "celsius")`: base = 32*(5/9) + (-160/9) = (160-160)/9 = 0; result = (0 - 0) / 1 = 0 ✓
- `convert(0, "celsius", "kelvin")`: base = 0*1 + 0 = 0; result = (0 - (-273.15)) / 1 = 273.15 ✓
- `convert(273.15, "kelvin", "celsius")`: base = 273.15*1 + (-273.15) = 0; result = (0 - 0) / 1 = 0 ✓

All numbers check out. Now let me verify the entry point resolves correctly.

**Entry point:** `unitbox = "unitbox.cli:main"` — the `__init__.py` exposes nothing, `cli.py` has `main()`. The entry point would import `unitbox.cli` and call `main()`. But `cli.py` does `from unitbox import convert, UnitError` — this imports from the `unitbox` package (the `__init__.py`), which exposes `convert` and `UnitError`. That works.

**CLI argument order:** `unitbox VALUE FROM TO` — the code reads `sys.argv[1]` as value, `sys.argv[2]` as from_unit, `sys.argv[3]` as to_unit. That's correct.

**CLI lowercasing:** Both `from_unit` and `to_unit` are lowercased. The registry keys are all lowercase. Good.

**Error handling:** Unknown units raise `UnitError`, cross-category raises `UnitError`, bad float raises `ValueError` caught and printed. CLI catches `UnitError` and exits non-zero. All good.

**Test coverage:** One known conversion per category ✓, round-trip in each category ✓, cross-category error ✓, unknown unit error ✓.

**pyproject.toml:** Build system with setuptools ✓, [project] with name/version/requires-python ✓, [project.scripts] entry point ✓, pytest config ✓.

What I did not check:
- Whether the package actually installs and the console script works (requires shell/import)
- Whether the tests actually pass when run (requires pytest execution)
- The exact floating-point tolerance used by `pytest.approx` (standard library behavior)

---

What this change does: This run created a complete unit conversion library with a registry-based design. The `__init__.py` holds the registry and `convert()` function; `cli.py` provides a `VALUE FROM TO` command-line interface; `pyproject.toml` wires everything together; and `tests/` covers the required cases.

Numbers:
- 100°C → 212°F ✓
- 32°F → 0°C ✓
- 0°C → 273.15 K ✓
- 1000 m → 1 km ✓
- 1 km → 1000 m ✓
- 1 mile → 1609.344 m ✓
- 1 foot → 0.3048 m ✓
- 1000 g → 1 kg ✓
- 1 kg → 1000 g ✓
- 453.59237 g → 1 lb ✓
- 1 lb → 453.59237 g ✓

Verdict: Looks good.

Not checked: Whether the installed console script actually runs, or whether pytest passes when executed (no shell available to verify).
