# Project Memory

This file is your persistent memory across sessions.
Rudra maintains it; you do not need to write to it.

## Project Facts
(not yet determined — the agent will fill this in)

## Project Structure
(not yet built)

## Architecture Notes

unitbox is a command‑line unit converter built as a standard Python package. The package lives under a `unitbox/` directory and exposes a console script entry point named `unitbox`, defined in `pyproject.toml`. The entry point reads three arguments from `sys.argv`—`VALUE`, `FROM`, and `TO`—and prints the converted result, exiting with a non‑zero status and a message on failure.

The core conversion logic lives in `unitbox/core.py`. A registry maps each supported unit to a `(scale, offset)` tuple relative to a base unit (celsius for temperature, meter for length, gram for mass). The `convert(value, from_unit, to_unit)` function applies the affine transformation `result = (value + from_offset) * from_scale / to_scale - to_offset` to handle temperature offsets correctly. It raises `ValueError` if the two units belong to different categories or if either unit is not in the registry.

Tests are located in `tests/test_unitbox.py` and verify a known conversion per category, a round‑trip property within a `1e‑9` tolerance, and the two error cases.

## Session Log

- 2026-12-26 t1 Write pyproject.toml with package metadata, pytest dependency, and [project.scripts] entry point for `unitbox`
  pyproject.toml, test_pyproject.py
- 2026-12-26 t2 Write unitbox/core.py with a registry mapping units to (scale, offset) tuples relative to base units (celsius, meter, gram), and a convert(value, from_unit, to_unit) function that handles affine temperature conversions and raises ValueError for cross-category or unknown units. Also write unitbox/__main__.py that reads VALUE FROM TO from sys.argv and prints the result or exits non-zero with a message.
  unitbox/__main__.py, unitbox/core.py
- 2026-12-26 t3 Write pytest tests covering: one known conversion per category (temperature, length, mass), round-trip property (convert across and back within 1e-9 tolerance), cross-category ValueError, and unknown-unit ValueError.
  tests/test_unitbox.py
