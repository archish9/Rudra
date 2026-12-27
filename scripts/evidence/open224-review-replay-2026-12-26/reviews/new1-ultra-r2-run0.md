What this change does: This run creates a new unit conversion library called `unitbox` with a registry-based design, a CLI entry point, and tests. I assumed a single-user CLI tool with no concurrency.

Verdict: Looks good.

What I checked:
- Registry math: verified celsius↔fahrenheit (factor 5/9, offset -160/9), kelvin↔celsius (factor 1.0, offset -273.15), all length and mass factors against known values.
- Round-trip algebra: `value * f + o_from` then `(result - o_to) / f` simplifies to original — correct for all three categories.
- CLI: reads three args, converts VALUE to float, lowercases unit names, prints result or exits non-zero on error.
- Entry point: `unitbox = "unitbox.cli:main"` matches the `main()` function in `cli.py`.
- Tests: one known conversion per category, round-trip per category, cross-category error, unknown-unit error — all present.
- pyproject.toml: build-system, project metadata, [project.scripts], pytest config all present and consistent.

Not checked: whether the package installs cleanly, whether the CLI script actually runs after install, whether pytest discovers and passes the tests.
