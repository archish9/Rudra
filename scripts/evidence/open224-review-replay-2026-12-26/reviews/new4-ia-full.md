Now let me verify the math on the temperature conversion formulas, and check the entry point registration.

**Temperature math check (lines 16-18 of core.py):**

The formula: `base = value * from_scale + from_offset`, then `result = (base - to_offset) / to_scale`

For Fahrenheit → Celsius:
- `base = fahrenheit_value * (5/9) + (-32 * 5/9)` = `F * 5/9 - 32 * 5/9`
- `result = (base - 0) / 1.0` = `base`
- So `C = F * 5/9 - 32 * 5/9` ✓ (standard formula)

For Celsius → Fahrenheit:
- `base = celsius_value * 1.0 + 0` = `C`
- `result = (C - (-32 * 5/9)) / (5/9)` = `(C + 32 * 5/9) / (5/9)` = `C * 9/5 + 32` ✓ (standard formula)

For Kelvin → Celsius:
- `base = kelvin_value * 1.0 + (-273.15)` = `K - 273.15`
- `result = (base - 0) / 1.0` = `K - 273.15` ✓

For Celsius → Kelvin:
- `base = celsius_value * 1.0 + 0` = `C`
- `result = (C - (-273.15)) / 1.0` = `C + 273.15` ✓

**Entry point check:** `pyproject.toml` line 11 registers `unitbox = "unitbox.cli:main"`. The `cli.py` file has `def main():` at line 8. ✓

**Known conversion check (test line 12):** `convert(0, "celsius", "fahrenheit")` — plugging in: `base = 0 * 1 + 0 = 0`, `result = (0 - (-32 * 5/9)) / (5/9) = (32 * 5/9) / (5/9) = 32`. ✓

**Mass check (test line 18):** `convert(453.59237, "gram", "pound")` — gram scale=1, pound scale=453.59237, both offset=0. `base = 453.59237 * 1 = 453.59237`, `result = (453.59237 - 0) / 453.59237 = 1.0`. ✓

**Round-trip tolerance check:** `1e-9` matches the project fact `round_trip_tolerance = 1e-9`. ✓

**All four test categories present:** known conversion per category ✓, round-trip ✓, cross-category error ✓, unknown-unit error ✓.

**CLI error handling:** `ValueError` caught and printed to stderr with non-zero exit (lines 23-27 of cli.py). Invalid numeric input caught and printed to stderr with non-zero exit (lines 14-18). Usage message on wrong arg count (lines 10-12). ✓

**No issues found.** The code is clean, correct, and complete.

---

**What this change does:** This run created a complete unit conversion library with a registry-based core module, a CLI that takes `VALUE FROM TO`, and four categories of pytest tests. I assumed a single-user CLI script (no concurrency concerns).

**Verdict: Looks good.**

I verified the temperature affine conversion math step-by-step (Fahrenheit offset = -32 × 5/9 ≈ -17.78, Kelvin offset = -273.15), confirmed the entry point `unitbox.cli:main` exists, checked the known conversions (0°C = 32°F, 453.59237g = 1lb), and confirmed all four required test categories are present with the correct round-trip tolerance of 1e-9.

**Not checked:** Whether the package installs correctly in a fresh environment, or whether the CLI runs end-to-end after installation.
