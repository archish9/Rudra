# Project Memory

This file is your persistent memory across sessions.
Rudra maintains it; you do not need to write to it.

## Project Facts
(not yet determined — the agent will fill this in)

## Project Structure
(not yet built)

## Architecture Notes

**Architecture Notes**

Unitbox is a small command‑line utility that converts numeric values between units within a single measurement category (temperature, length, or mass). It is packaged as a single Python project with a minimal, flat structure.

**Project layout**

```
pyproject.toml
src/
    unitbox/
        __init__.py   # core conversion logic
        cli.py        # command‑line interface
tests/
    test_unitbox.py
    test_pyproject.py
```

`pyproject.toml` defines the package metadata and exposes a console entry point named `unitbox` that runs the CLI.

**Core module (`src/unitbox/__init__.py`)**

The core module contains a registry that maps each supported unit to its conversion metadata:

* For simple ratio conversions (length and mass) the registry stores a factor relative to a chosen base unit.
* For temperature conversions the registry stores both a factor and an offset to support affine transformations.

The module exposes a single public function `convert(value, from_unit, to_unit)` that:

1. Looks up both units in the registry.
2. Raises `ValueError` if either unit is unknown.
3. Raises `ValueError` if the two units belong to different categories.
4. Otherwise applies the appropriate arithmetic (factor only, or factor + offset) and returns the converted value.

**CLI (`src/unitbox/cli.py`)**

The CLI is a thin wrapper around `convert()`. It reads three arguments from the command line—`VALUE FROM TO`—calls `convert()`, prints the result, and exits with status 0. Any `ValueError` raised by `convert()` is caught, printed as a message, and causes a non‑zero exit.

**Boundaries**

* The core module has no dependencies outside the standard library; it is suitable for import by other Python code.
* The CLI depends only on the core module; it is the only part of the project that interacts with the filesystem or user terminal.
* No configuration files or environment variables are used.
* The registry is a simple in‑memory dictionary; there is no persistence or dynamic loading of units.

## Session Log

- 2026-12-25 t1 Write pyproject.toml with package metadata, pytest dependency, and [project.scripts] entry point for unitbox
  pyproject.toml, tests/test_pyproject.py
- 2026-12-25 t2 Write the core module: a registry mapping units to conversion factors/offsets, and a convert() function that handles same-category conversions and raises ValueError for cross-category or unknown units. Include affine temperature conversions (celsius/fahrenheit/kelvin) and simple-ratio conversions for length (meter/kilometer/mile/foot) and mass (gram/kilogram/pound). Also write the CLI __main__.py that imports convert(), takes VALUE FROM TO arguments, prints the result, and exits non-zero with a message on errors.
  src/unitbox/__init__.py, src/unitbox/cli.py
- 2026-12-25 t3 Write pytest tests covering: one known conversion per category (temperature, length, mass), round-trip property (convert forward and back within tolerance), cross-category ValueError, and unknown-unit ValueError
  tests/test_unitbox.py
