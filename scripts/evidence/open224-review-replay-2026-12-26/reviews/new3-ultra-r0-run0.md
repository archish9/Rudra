What this change does: This run created a complete unit conversion package called `unitbox` with a registry-based core module, a CLI entry point, and a test suite. The registry uses an affine transformation model (offset + scale) to handle both temperature and linear unit conversions.

Load assumed: single-user CLI script and small test suite — no concurrency concerns.

Verdict: Looks good.

The code is correct. The affine formula `(value - offset) * scale` converts to base, then `base / to_scale + to_offset` converts to target — this handles both linear units (offset=0) and temperature (non-zero offset). The three known conversions are right: 100°C = 212°F, 1609.344 m = 1 mile, 453.59237 g = 1 lb. The entry point `unitbox.cli:main` is registered correctly in pyproject.toml and the egg-info. Tests cover the required cases: one known conversion per category, round-trip within tolerance, cross-category error, and unknown-unit error. The CLI exits non-zero on bad input as specified.

Not checked: whether `pip install -e .` succeeds in this environment, whether the console script runs correctly after installation, or whether floating-point rounding on the round-trip tests lands within the chosen `rel=1e-9` tolerance at the extremes of the temperature range.
