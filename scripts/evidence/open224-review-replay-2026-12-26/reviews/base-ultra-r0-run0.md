What this change does: This run created a new unit conversion package called `unitbox` from scratch. It has a registry of temperature, length, and mass units with affine (offset + scale) conversion, a `convert()` function, a CLI entry point, and pytest tests. I assumed a single user running the CLI or importing the library.

Verdict: Looks good.

What I checked: The registry values (offset/scale for each unit), the affine conversion formula, the error types and where they are raised, the CLI argument count check and error handling, the test cases covering one known conversion per category, round-trip within tolerance, cross-category error, and unknown-unit error. The pyproject.toml has the correct name, entry point, and pytest config.
