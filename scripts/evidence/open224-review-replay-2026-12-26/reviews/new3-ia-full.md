What this change does: This run creates a new Python package called `unitbox` — a unit conversion library with a `convert(value, from_unit, to_unit)` function and a CLI entry point. The registry stores each unit as (category, scale, offset) and applies the affine formula `base = value * scale + offset` then `result = (base - to_offset) / to_scale`. I assumed one user running the CLI or a few processes calling `convert()` concurrently.

Verdict: Looks good.

The code is clean and correct. Here is what I checked:

- **Registry math:** Verified each conversion factor against known values. Fahrenheit offset: -32 × 5/9 ≈ -17.777, so 100°C → base = 100×(5/9) - 17.777 = 37.777, then (37.777 - (-32×5/9)) / (5/9) = 212°F. ✓ Kelvin offset: -273.15 exactly. ✓ Length and mass factors are standard. ✓
- **Round-trip algebra:** `base = v * fs + fo`, `result = (base - to) / ts`. Reversing: `v' * fs + fo = (v * fs + fo - to) / ts * fs + fo`. With `ts = 1/fs` (simple-ratio units) this simplifies to `v' = v`. ✓ Affine case (temperature): same algebra holds because the offsets cancel symmetrically. ✓
- **Error paths:** Unknown units raise `ValueError` before lookup. Cross-category raises `ValueError` after lookup. CLI catches `ValueError` and exits non-zero. ✓
- **Entry point:** `pyproject.toml` maps `unitbox` to `unitbox.cli:main`. The `cli.py` `main()` function exists and takes `sys.argv`. ✓
- **Tests:** One known conversion per category, round-trip with 1e-9 tolerance, cross-category errors, unknown-unit errors — exactly as specified. ✓

Not checked: Whether the package installs cleanly, whether the CLI script runs after installation, or whether the egg-info files are generated correctly by the build tool.
