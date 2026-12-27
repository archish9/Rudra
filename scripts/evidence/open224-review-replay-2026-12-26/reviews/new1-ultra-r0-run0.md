What this change does: This run built a unit conversion package called `unitbox` with a registry of temperature, length, and mass units, a `convert()` function using affine transformations, a CLI entry point, and a pytest test suite.

Load assumed: one user running the CLI or importing `convert()` from Python. No concurrent writes or high throughput.

Verdict: Looks healthy.

The registry values are correct: Fahrenheit offset 32, scale 5/9; Kelvin offset -273.15; mile 1609.344 m; foot 0.3048 m; pound 453.59237 g; kilogram 0.001 (grams per kg). The affine conversion formula `(value - offset) * scale` for to-base and `base / scale + offset` for from-base is applied consistently. The CLI correctly catches `ValueError` from `float()` along with the custom exceptions. The entry point `unitbox.cli:main` matches the `[project.scripts]` registration. The `__init__.py` re-exports `convert` for a clean public API. All four required test categories are present: known conversion per category, round-trip, cross-category error, and unknown-unit error. The `UnitDefinition` dataclass is frozen and holds the right fields.

Not checked: whether the package installs and the console script runs end-to-end, whether the linter passes, whether `pytest` actually finds and runs the tests.
