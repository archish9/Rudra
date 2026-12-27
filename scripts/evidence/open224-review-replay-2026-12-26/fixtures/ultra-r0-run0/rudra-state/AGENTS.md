# Project Memory

This file is your persistent memory across sessions.
Rudra maintains it; you do not need to write to it.

## Project Facts
(not yet determined — the agent will fill this in)

## Project Structure
(not yet built)

## Architecture Notes

**Architecture Notes**

**Layout**

The project is a single‑package Python library named `unitbox`. The source lives under `src/unitbox/`:

- `core.py` – contains the core conversion logic.
- `cli.py` – contains the command‑line interface entry point.
- `__init__.py` – re‑exports the public `convert` function for easy import.

Tests live at `tests/test_unitbox.py` and are discovered automatically by pytest. Project metadata and build configuration live in `pyproject.toml` at the repository root.

**Core module (`core.py`)**

`core.py` defines a private registry that maps each supported unit to an `(offset, scale)` tuple used for affine conversion. The public `convert(value, from_unit, to_unit)` function performs the arithmetic and enforces two error conditions:

- `UnitNotFoundError` – raised when either `from_unit` or `to_unit` is not present in the registry.
- `CategoryMismatchError` – raised when the two units belong to different measurement categories (e.g., trying to convert a length to a mass).

The registry currently covers three categories:

- Temperature: celsius, fahrenheit, kelvin.
- Length: meter, kilometer, mile, foot.
- Mass: gram, kilogram, pound.

**CLI module (`cli.py`)**

`cli.py` exposes a `main()` function that reads three arguments from `sys.argv` (`VALUE`, `FROM`, `TO`), calls `convert()`, prints the result, and exits with status 1 and a message on `stderr` for any invalid input.

The `pyproject.toml` entry point `[project.scripts]` maps the console script name `unitbox` to `unitbox.cli:main`, making the CLI installable and runnable as a standalone command after the package is installed.

**Design decisions**

- Affine conversion via `(offset, scale)` tuples was chosen to handle temperature scales, which require non‑zero offsets, while remaining general enough for linear conversions in other categories.
- The registry is private; only the `convert` function is part of the public API. This isolates callers from the internal representation and leaves room to change the registry structure without breaking consumers.
- The CLI and the library share the same `convert` function, so any conversion supported by the library is automatically available from the command line.

## Session Log

- 2026-12-25 t1 Write src/unitbox/core.py with a registry mapping units to (offset, scale) tuples for affine conversion, a convert(value, from_unit, to_unit) function that handles temperature (celsius/fahrenheit/kelvin), length (meter/kilometer/mile/foot), and mass (gram/kilogram/pound), and raises UnitNotFoundError for unknown units and CategoryMismatchError for cross-category conversions
  pyproject.toml, src/unitbox.egg-info/PKG-INFO, src/unitbox.egg-info/SOURCES.txt, src/unitbox.egg-info/dependency_links.txt, src/unitbox.egg-info/entry_points.txt, src/unitbox.egg-info/top_level.txt, src/unitbox/core.py, tests/test_unitbox.py
- 2026-12-25 t2 Write src/unitbox/__init__.py that re-exports the convert function
  src/unitbox/__init__.py
- 2026-12-25 t3 Write src/unitbox/cli.py with a main() function that reads VALUE FROM TO from sys.argv, calls convert(), prints the result, and exits 1 with a message to stderr on bad input
  src/unitbox/cli.py
- 2026-12-25 t4 Write tests/test_unitbox.py with pytest tests covering: one known conversion per category, round-trip property within tolerance, cross-category error, and unknown-unit error
- 2026-12-25 t5 Write pyproject.toml with [project] name/version/requires-python, [project.scripts] for unitbox entry point, and [tool.pytest.ini_options] for test discovery
