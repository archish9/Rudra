Now let me verify the conversion math by tracing through the formulas manually.

**Temperature math check:**

The registry comment says:
- To convert FROM a unit TO its base unit: `value = input * scale + offset`
- To convert FROM base unit TO a unit: `value = (input - offset) / scale`

For Fahrenheit → Celsius:
- From F to base (C): `base = value * from_scale + from_offset = 0 * (5/9) + (-32 * 5/9) = -160/9 ≈ -17.78`
- From base to C: `result = (base - to_offset) / to_scale = (-160/9 - 0) / 1 = -160/9 ≈ -17.78`

But 0°F should be -17.78°C. Let me check the known conversion: 0°C = 32°F. So 32°F should be 0°C.

Let me trace 32°F → °C:
- `base = 32 * (5/9) + (-32 * 5/9) = 160/9 - 160/9 = 0` ✓
- `result = (0 - 0) / 1 = 0` ✓

Now check 0°C → 32°F:
- `base = 0 * 1 + 0 = 0`
- `result = (0 - (-32 * 5/9)) / (5/9) = (160/9) / (5/9) = 160/9 * 9/5 = 32` ✓

The math checks out.

**Length math check:**

1000 m → km:
- `base = 1000 * 1 + 0 = 1000`
- `result = (1000 - 0) / 1000 = 1` ✓

**Mass math check:**

453.59237 g → lb:
- `base = 453.59237 * 1 + 0 = 453.59237`
- `result = (453.59237 - 0) / 453.59237 = 1` ✓

**Round-trip check (C → F → C):**

Starting with 25°C:
- C → F: `base = 25 * 1 + 0 = 25`, `result = (25 - (-32*5/9)) / (5/9) = (25 + 160/9) * 9/5 = (385/9) * 9/5 = 385/5 = 77`
- F → C: `base = 77 * (5/9) + (-32*5/9) = (385/9 - 160/9) = 225/9 = 25`, `result = (25 - 0) / 1 = 25` ✓

The math is all correct.

**Other checks:**

- `pyproject.toml`: Correct `[project.scripts]` entry point, correct build-backend.
- `cli.py`: Takes 3 args (VALUE FROM TO), lowercases units, exits non-zero on error. ✓
- `__init__.py`: Exports `convert`. ✓
- Tests cover all 4 required cases: known conversion per category, round-trip, cross-category error, unknown unit error. ✓
- Round-trip tolerance is 1e-9. ✓
- Entry point `unitbox = "unitbox.cli:main"` matches `def main()` in cli.py. ✓

I don't see any bugs, security issues, or scale problems. This is a simple single-user CLI tool. No concurrency concerns.

**Numbers:**
- 0°C → 32°F ✓
- 1000 m → 1 km ✓
- 453.59237 g → 1 lb ✓
- 25°C → 77°F → 25°C (round-trip) ✓
- 32°F → 0°C ✓
</think>

**What this change does:** This run created a complete unit conversion library with a registry-based core module, a CLI entry point, and a test suite covering known conversions, round-trip accuracy, cross-category errors, and unknown-unit errors. The load assumed is a single user running the CLI or importing the library — no concurrency, no persistence.

**Numbers:**
- 0°C → 32°F ✓
- 1000 m → 1 km ✓
- 453.59237 g → 1 lb ✓
- 25°C → 77°F → 25°C (round-trip at 1e-9) ✓
- 32°F → 0°C ✓

**Verdict: Looks good.**

I traced the affine temperature formula and the simple-ratio formulas through the two-step conversion (to base, then to target). Every entry in the registry produces the expected result. The tests cover all four required cases. The CLI exits non-zero on bad input. The entry point name matches the function name. No issues found.

**Not checked:** Whether the package installs or the CLI runs after `pip install` — I cannot run anything.
