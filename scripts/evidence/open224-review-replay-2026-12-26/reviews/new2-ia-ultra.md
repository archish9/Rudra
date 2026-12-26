Now let me verify the math in the registry by checking the formulas:

**Fahrenheit:**
- Forward: °F = °C × 9/5 + 32
- To base (celsius): base = °F × (5/9) - 160/9
  - Check: (°F - 32) × 5/9 = °F × 5/9 - 32 × 5/9 = °F × 5/9 - 160/9 ✓
- From base: °F = base × (5/9) + 32... wait, let me re-check the conversion logic.

</think>

Let me verify the conversion math carefully. The formula in `core.py` is:
- `base_value = value * from_scale + from_offset`
- `result = (base_value - to_offset) / to_scale`

Let me verify each unit's formula by hand.

**Temperature — celsius to fahrenheit:**
- Registry: `(5/9, -160/9)`
- Forward: `base = fahrenheit × (5/9) + (-160/9) = (5×fahrenheit - 160)/9`
  - This equals `(fahrenheit - 32) × 5/9` = `5×fahrenheit/9 - 160/9` ✓
- Back: `celsius = (base - (-160/9)) / (5/9) = (base + 160/9) × 9/5 = base × 9/5 + 32` ✓

**Temperature — kelvin:**
- Registry: `(1.0, -273.15)`
- Forward: `base = kelvin - 273.15` ✓
- Back: `kelvin = (base + 273.15) / 1.0 = base + 273.15` ✓

**Length — all use `(scale, 0.0):** simple ratio, correct.

**Mass — all use `(scale, 0.0):** simple ratio, correct.

Now let me check the entry point registration against the actual files:

- `pyproject.toml` registers `unitbox = "unitbox.cli:main"`
- But the only files are `unitbox/__main__.py` and `unitbox/core.py`
- There is no `unitbox/cli.py`

This is a broken entry point.

Let me also check the `__main__.py` — it has a `main()` function, but does it expose it correctly? The file imports `convert` from `core` and defines `main()`. The `__main__.py` would be invoked via `python -m unitbox`, not via `unitbox.cli:main`.

---

**What this change does:** Builds a unit conversion library (`unitbox`) with a registry in `core.py`, a CLI in `__main__.py`, and pytest coverage. The entry point in `pyproject.toml` points to a module that does not exist.

**Verdict:** Must fix (1 finding — broken entry point).

---

### Must fix

1. **Entry point points to non-existent module** (`pyproject.toml:13`)
   - **What this is:** `pyproject.toml` registers `unitbox = "unitbox.cli:main"`, but there is no `unitbox/cli.py` file. Only `unitbox/__main__.py` and `unitbox/core.py` exist.
   - **Problem:** After installation, running `unitbox` raises `ModuleNotFoundError: No module named 'unitbox.cli'`. The CLI is unreachable.
   - **Fix:** Either rename `unitbox/__main__.py` to `unitbox/cli.py`, or change the entry point to `unitbox.__main__:main`. The `__main__.py` already has the correct `main()` function.
   - **If we skip it:** The installed command fails immediately for every user.

---

### Nice to have

2. **`__main__.py` has dead `if __name__ == "__main__"` guard** (`unitbox/__main__.py:32-33`)
   - **What this is:** The `if __name__ == "__main__": main()` block calls `main()` directly when run with `python -m unitbox`.
   - **Problem:** This path is never used — the entry point goes through `cli:main`. The guard adds two lines of dead code.
   - **Fix:** Delete lines 32–33.
   - **If we skip it:** No functional impact; the code works fine.

---

**Lean:** -2 lines possible.

**Not checked:** Whether the package installs and runs correctly after fixing the entry point; whether `tomllib` is available on Python 3.10 (it was added in 3.11, so `test_pyproject.py` may need `tomli` on 3.10 — though this is in the test file, not the package itself).
