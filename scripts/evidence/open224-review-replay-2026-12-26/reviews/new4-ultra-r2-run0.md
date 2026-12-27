Let me verify the math in the registry by checking the formulas:

**Temperature conversions:**
- Celsius to Fahrenheit: `F = C * 9/5 + 32` → `C = (F - 32) * 5/9`
- Registry stores: `fahrenheit: ("temperature", 5/9, -160/9)`
  - To base: `F * 5/9 + (-160/9)` = `(5F - 160)/9` = `(5F - 160)/9`
  - From base: `(C - (-160/9)) / (5/9)` = `(C + 160/9) * 9/5` = `(9C + 160)/5` = `9C/5 + 32` ✓

- Kelvin to Celsius: `C = K - 273.15`
- Registry stores: `kelvin: ("temperature", 1.0, -273.15)`
  - To base: `K * 1.0 + (-273.15)` = `K - 273.15` ✓
  - From base: `(C - (-273.15)) / 1.0` = `C + 273.15` ✓

**Length conversions:**
- Meter to Kilometer: factor 1000 ✓
- Meter to Mile: factor 1609.344 ✓
- Meter to Foot: factor 0.3048 ✓

**Mass conversions:**
- Gram to Kilogram: factor 1000 ✓
- Gram to Pound: factor 453.59237 ✓

All math checks out.

**What this change does:** This run creates a new unit conversion library called `unitbox` with three categories (temperature, length, mass), a registry-based conversion system that handles affine temperature conversions, a CLI interface, and comprehensive tests covering known conversions, round-trip accuracy, and error handling.

**Verdict: Looks good.**

The implementation is correct and complete. The registry math is verified, the CLI handles input properly, and tests cover all required cases. I checked the math formulas, error handling, entry points, and test coverage against the project requirements.

**Not checked:** I cannot verify that the package installs correctly, the console script works after installation, or the tests pass when run, as I have no shell or execution tools.
