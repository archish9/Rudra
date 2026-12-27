# Project Memory

This file is your persistent memory across sessions.
Rudra maintains it; you do not need to write to it.

## Project Facts
(not yet determined — the agent will fill this in)

## Project Structure
(not yet built)

## Architecture Notes

### Architecture Notes

### Overview

unitbox is a command‑line utility that converts numeric values between units of measurement. It is distributed as a Python package with a `pyproject.toml`‑defined entry point so the `convert` command is available immediately after installation.

### Package Layout

```
src/unitbox/
    __init__.py   # public API: registry, convert(), CLI glue
    core.py       # conversion logic (temperature affine, length/mass ratios)
    cli.py        # argument parsing and output formatting
tests/
    test_unitbox.py
pyproject.toml
```

The source lives under `src/` to keep the package importable in editable installs while keeping test files at the repository root.

### Boundaries

**Registry** – `__init__.py` holds a dictionary that maps unit names to their conversion factor or, for temperatures, a tuple of `(scale, offset)` used in the affine formula `result = value * scale + offset`. Only units present in this registry are accepted; any other name raises a clear error.

**Core conversion** – `core.py` implements `convert(value, from_unit, to_unit)`. It enforces that both units belong to the same category (temperature, length, or mass). Temperature conversions apply the affine transformation; length and mass conversions multiply by the ratio of the two factors.

**CLI** – `cli.py` reads three positional arguments (`VALUE FROM TO`), calls `convert()`, and prints the result. It exits with a non‑zero status code on any conversion error (unknown unit, cross‑category request, or malformed input).

### Design Decisions

* **Affine vs. ratio** – Temperature uses an affine model because Celsius and Fahrenheit have non‑zero offsets; length and mass use simple ratios because their units differ only by a multiplicative factor.
* **Single registry** – One dictionary drives both the conversion logic and validation, avoiding duplication and ensuring consistency.
* **Error handling** – The core raises exceptions; the CLI translates them into exit codes. This separation lets the library be imported and used programmatically without side effects.

## Session Log

- 2026-12-26 t1 Write the unitbox package: pyproject.toml with [project.scripts] entry point, src/unitbox/__init__.py with a registry mapping units to conversion factors/scales, and a convert() function that handles affine temperature conversions and simple-ratio length/mass conversions, raising clear errors for cross-category or unknown units. Include a CLI module that accepts VALUE FROM TO and exits non-zero on bad input.
  pyproject.toml, src/unitbox.egg-info/PKG-INFO, src/unitbox.egg-info/SOURCES.txt, src/unitbox.egg-info/dependency_links.txt, src/unitbox.egg-info/entry_points.txt, src/unitbox.egg-info/top_level.txt, src/unitbox/__init__.py, src/unitbox/cli.py, src/unitbox/core.py, tests/test_unitbox.py
- 2026-12-26 t2 Write pytest tests covering: one known conversion per category (temperature, length, mass), round-trip property (convert A→B→A within 1e-9 tolerance), cross-category error, and unknown-unit error.
