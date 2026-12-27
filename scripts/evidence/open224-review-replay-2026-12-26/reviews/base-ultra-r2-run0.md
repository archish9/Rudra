What this change does: This run creates a new unit conversion library called `unitbox` with a registry-based design. The core module maps each unit to a category, factor, and offset for conversion. The CLI takes `VALUE FROM TO` and prints the result or exits non-zero on error. I assumed a single-user CLI tool with no concurrent load.

Verdict: Looks good.

What I checked: the registry math (factor/offset formula), temperature affine conversions (celsius/fahrenheit/kelvin), the convert() function logic, the CLI argument parsing and error handling, the pyproject.toml build config and entry point, and all test cases for known conversions, round-trips, cross-category errors, and unknown units.
