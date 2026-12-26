What this change does: This run created a new Python package called `unitbox` — a unit conversion library with a `convert(value, from_unit, to_unit)` function and a CLI entry point. The registry handles temperature (affine), length, and mass conversions. I assumed one user running the CLI or calling the library at a time.

Verdict: Looks healthy. No bugs, security issues, or scale problems found. The tests cover the required cases.

I checked:
- The affine temperature formula (Fahrenheit offset: `-32 * 5/9 ≈ -17.777...`, Kelvin offset: `-273.15`) — correct.
- The simple-ratio conversions for length and mass — all standard values match.
- Round-trip math: `base = v*scale + offset`, `result = (base - offset) / scale` — algebraically correct for both affine and simple-ratio cases.
- Error paths: unknown units raise `ValueError`, cross-category raises `ValueError`.
- CLI: correct arg count, `float()` parse, non-zero exit on error, lowercased unit names.
- `__init__.py` re-exports `convert` for `from unitbox import convert`.
- `pyproject.toml` entry point: `unitbox = "unitbox.cli:main"`.
- Tests cover all four required cases (known conversion per category, round-trip, cross-category error, unknown-unit error) with the specified `1e-9` tolerance.
