Now let me verify the conversion math by tracing through the formulas manually:

**Temperature: celsius → fahrenheit**
- Formula: °F = °C × 9/5 + 32
- Registry: `("fahrenheit": (5/9, -160/9))`
- `convert(0, "celsius", "fahrenheit")`:
  - base_value = 0 × 1.0 + 0 = 0
  - result = (0 - (-160/9)) / (5/9) = (160/9) × (9/5) = 160/5 = 32 ✓

**Temperature: kelvin → celsius**
- Formula: K = °C + 273.15, so °C = K - 273.15
- Registry: `("kelvin": (1.0, -273.15))`
- `convert(273.15, "kelvin", "celsius")`:
  - base_value = 273.15 × 1.0 + (-273.15) = 0
  - result = (0 - 0) / 1.0 = 0 ✓

**Length: meter → mile**
- Formula: 1 mile = 1609.344 meters
- `convert(1609.344, "meter", "mile")`:
  - base_value = 1609.344 × 1.0 + 0 = 1609.344
  - result = (1609.344 - 0) / 1609.344 = 1.0 ✓

**Mass: gram → pound**
- Formula: 1 pound = 453.59237 grams
- `convert(453.59237, "gram", "pound")`:
  - base_value = 453.59237 × 1.0 + 0 = 453.59237
  - result = (453.59237 - 0) / 453.59237 = 1.0 ✓

All math checks out.

---

**What this change does:** This run creates a new Python package called `unitbox` with a core conversion module, a CLI entry point, and tests. The core module uses a registry of (scale, offset) tuples to handle both linear and affine conversions (temperature needs an offset, length and mass are simple ratios). The load assumed is one user running the CLI or importing the library.

**Verdict:** Must fix (1 finding).

---

## Must fix

1. **CLI entry point points to a non-existent module** (`pyproject.toml:13`, `test_pyproject.py:49`)
   - **What this is:** The `[project.scripts]` section registers `unitbox = "unitbox.cli:main"`, but there is no `unitbox/cli.py` file. The actual CLI code lives in `unitbox/__main__.py`.
   - **Problem:** When a user installs the package and runs `unitbox`, Python raises `ModuleNotFoundError: No module named 'unitbox.cli'`. The command fails to start.
   - **Fix:** Either create `unitbox/cli.py` with the `main()` function, or change the entry point to `unitbox.__main__:main`. The second option requires no new file:
     ```toml
     unitbox = "unitbox.__main__:main"
     ```
   - **If we skip it:** Every user who installs the package gets a broken command.

---

**Not checked:** Whether `ruff` or `mypy` pass when run, whether the package installs cleanly with `pip install -e .`, whether the CLI actually works once the entry point is fixed.
