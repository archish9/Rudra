What this change does: This run creates a new Python package called `unitbox` that converts between temperature, length, and mass units. The core module holds a registry of units with scale and offset values, and the CLI takes `VALUE FROM TO` arguments. I assumed one user running the CLI or importing the library at a time.

Verdict: Looks good.

What I checked: The registry math for all three categories (temperature affine conversions, length, mass), the convert() function logic and error handling, the CLI argument parsing and error exits, the test coverage for all four required cases, and the pyproject.toml entry points and build config.
