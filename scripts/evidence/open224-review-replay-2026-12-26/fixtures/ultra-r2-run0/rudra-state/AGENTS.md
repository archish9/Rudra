# Project Memory

This file is your persistent memory across sessions.
Rudra maintains it; you do not need to write to it.

## Project Facts
(not yet determined — the agent will fill this in)

## Project Structure
(not yet built)

## Architecture Notes

**Architecture Notes**

This project is a Python command‑line tool called *unitbox* that converts numeric values between units of measurement. It is structured as a standard Python package with a single entry point that can be invoked from the shell.

**Package layout**

The source lives under `src/unitbox/`. The package’s public interface is defined in `__init__.py`, which exports a `convert(value, from_unit, to_unit)` function and a registry mapping unit names to their conversion parameters. The CLI logic lives in `cli.py` (or `__main__.py`) and is invoked by the `unitbox` console script declared in `pyproject.toml`.

**Conversion model**

The registry stores each unit relative to a single base unit per category: Celsius for temperature, meter for length, gram for mass. Conversions within a category are performed by scaling and, where necessary, applying an offset (the affine model used for temperature). The `convert` function raises an exception when the two units belong to different categories or when a unit name is not found in the registry.

**Entry point**

`pyproject.toml` defines a `[project.scripts]` entry point named `unitbox`. When installed, this runs the `main()` function in the CLI module, which expects three arguments: a numeric value, a source unit, and a target unit. It prints the converted result and exits with a non‑zero status on any input error.

**Testing**

Tests are located in `tests/test_unitbox.py` and cover a representative conversion per category, round‑trip accuracy within floating‑point tolerance, and error handling for cross‑category and unknown‑unit requests. A separate `tests/test_pyproject.py` validates the project configuration itself.

## Session Log

- 2026-12-25 t1 Create pyproject.toml with build system, package metadata, [project.scripts] entry point for 'unitbox', and pytest configuration
  pyproject.toml, tests/test_pyproject.py
- 2026-12-25 t2 Create the unitbox package: __init__.py with a registry mapping units to conversion factors/offsets relative to base units (celsius, meter, gram), and a convert(value, from_unit, to_unit) function that handles affine temperature conversions and raises clear errors for cross-category or unknown units
  src/unitbox/__init__.py, src/unitbox/cli.py
- 2026-12-25 t3 Create the CLI entry point module (e.g., unitbox/__main__.py or unitbox/cli.py) with a main() function that takes VALUE FROM TO arguments, prints the converted value, and exits non-zero with a message on bad input
- 2026-12-25 t4 Write pytest tests covering: one known conversion per category (temperature, length, mass), round-trip property in each category with floating-point tolerance, cross-category conversion error, and unknown-unit error
  tests/test_unitbox.py
