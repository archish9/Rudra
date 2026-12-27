Now let me verify the conversion math for the temperature registry values, since those are the most complex (affine conversions):

**Fahrenheit → Celsius check:**
- Registry: `(5/9, -32 * 5/9)` = `(5/9, -160/9)`
- Formula: `(value * scale) + offset` = `(32 * 5/9) + (-160/9)` = `(160/9) - (160/9)` = 0 ✓

**Kelvin → Celsius check:**
- Registry: `(1.0, -273.15)`
- Formula: `(value * 1.0) + (-273.15)` = `K - 273.15` ✓

**Celsius → Fahrenheit check (round-trip):**
- 0°C → base: `(0 * 1.0) + 0.0` = 0
- 0 → °F: `(0 - (-160/9)) / (5/9)` = `(160/9) * (9/5)` = 160/5 = 32 ✓

**Celsius → Kelvin check (round-trip):**
- 0°C → base: 0
- 0 → K: `(0 - (-273.15)) / 1.0` = 273.15 ✓

All math is correct.

---

**What this change does:** This run creates a new `unitbox` package from scratch — a unit conversion library with three categories (temperature, length, mass) and a CLI entry point. Temperature uses affine (offset + scale) conversion; length and mass use simple multipliers. The registry maps each unit to its base-unit factor, and `convert()` handles both types.

**Load assumed:** Single user running the CLI or importing the library. No concurrency concerns.

**Verdict: Looks good.**

**What I checked:**
- Conversion math for all three temperature pairs (celsius↔fahrenheit, celsius↔kelvin, fahrenheit↔kelvin) — all correct.
- Length and mass conversion formulas — correct.
- Registry values: fahrenheit `(5/9, -32*5/9)` and kelvin `(1.0, -273.15)` — correct.
- `convert()` raises `ValueError` for unknown units and cross-category conversions — correct.
- CLI parses exactly 3 args, prints result on success, exits non-zero with error message on failure — correct.
- `pyproject.toml` has `[project.scripts] unitbox = "unitbox.cli:main"` — correct.
- Tests cover known conversions, round-trip property, cross-category errors, and unknown-unit errors — correct.
- No security surface (no file I/O, network, secrets, or user input beyond three CLI args).
- No concurrency issues (stateless functions, no shared state).

**Not checked:** Whether the package installs cleanly or the CLI actually runs — I cannot execute code.
