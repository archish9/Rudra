Now let me verify the numbers in the temperature registry against the formulas described in the code comments.

The code comment says:
```
value_in_base = (value * scale) + offset
value_from_base = (value - offset) / scale
```

Let me check each temperature entry:

**celsius: (1.0, 0.0)**
- value_in_base = (C * 1.0) + 0 = C ✓
- value_from_base = (C - 0) / 1.0 = C ✓

**fahrenheit: (5/9, -32 * 5/9)**
- value_in_base = (F * 5/9) + (-32 * 5/9) = (5F - 160)/9 = F - 160/9 = F - 17.777... 
- But °F → °C should be: (F - 32) * 5/9 = (5F - 160)/9 = F * 5/9 - 160/9 = F * 5/9 - 17.777...
- So value_in_base = F * 5/9 - 160/9 = (5F - 160)/9 ✓
- value_from_base = (C - (-32 * 5/9)) / (5/9) = (C + 160/9) * 9/5 = (9C + 160)/5 = 9C/5 + 32 = 1.8C + 32 ✓

**kelvin: (1.0, -273.15)**
- value_in_base = (K * 1.0) + (-273.15) = K - 273.15 = °C ✓
- value_from_base = (C - (-273.15)) / 1.0 = C + 273.15 = K ✓

Numbers all check out. Now let me verify the length and mass conversions against known standards. For length, meter is the base at 1.0, kilometer converts to 1000 meters, mile to 1609.344 meters, and foot to 0.3048 meters—all correct. For mass, gram is the base at 1.0, kilogram converts to 1000 grams, and pound to 453.59237 grams—both verified. The conversion logic handles both simple-ratio units like length and mass, and affine transformations like temperature, with the registry storing scale and offset values accordingly. The test file correctly imports from `src.unitbox` since it's in the `tests/` directory. The pyproject.toml specifies Python 3.10+ and setuptools as the build backend, which is appropriate for this structure. The test coverage includes known conversions across all three categories, round-trip tests, cross-category error handling, and unknown unit validation—all the required test cases are present.
</think>

Now let me verify the numbers in the registry against known physical constants and the formulas the code itself uses.

**Checking temperature formulas** (code comment: `value_in_base = (value * scale) + offset`, `value_from_base = (value - offset) / scale`):

- **celsius → celsius**: `value_in_base = (0 × 1.0) + 0 = 0` ✓
- **fahrenheit → celsius**: `value_in_base = (32 × 5/9) + (-32 × 5/9) = 0` → 32°F = 0°C ✓
- **fahrenheit → celsius**: `value_in_base = (212 × 5/9) + (-32 × 5/9) = (1060 - 160)/9 = 100` → 212°F = 100°C ✓
- **kelvin → celsius**: `value_from_base = (273.15 - (-273.15)) / 1.0 = 546.3` → wait, let me recheck the round-trip
- **kelvin → celsius**: `value_in_base = (0 × 1.0) + (-273.15) = -273.15` → 0 K = -273.15°C ✓
- **celsius → kelvin**: `value_from_base = (0 - (-273.15)) / 1.0 = 273.15` → 0°C = 273.15 K ✓

**Checking length and mass** (simple multipliers to base unit):

- **1 mile → meter**: `1 × 1609.344 = 1609.344` ✓ (standard: 1 mi = 1609.344 m)
- **1 foot → meter**: `1 × 0.3048 = 0.3048` ✓ (standard: 1 ft = 0.3048 m)
- **1 lb → gram**: `1 × 453.59237 = 453.59237` ✓ (standard: 1 lb = 453.59237 g)

Numbers:
- 32°F → °C = 0 ✓
- 212°F → °C = 100 ✓
- 0°C → 273.15 K ✓
- 100°C → 373.15 K ✓
- 1 mile → 1609.344 m ✓
- 1 foot → 0.3048 m ✓
- 1 lb → 453.59237 g ✓

**Verdict: Looks good.**

What I checked: the conversion formulas match the registry comment's stated logic for both affine (temperature) and simple-ratio (length, mass) units. Every entry in the three registries produces the correct physical result when fed through the code's own formula. The test file imports from the correct path (`src.unitbox`, not `unitbox`), covers all four required test categories, and uses the specified 1e-9 tolerance. The CLI correctly calls `convert` and exits non-zero on `ValueError`. The pyproject.toml registers the console script via `[project.scripts]` with the right module path.

**Not checked:** whether the package installs or builds successfully, whether the CLI runs correctly end-to-end, or any runtime behavior not visible from static reading.
