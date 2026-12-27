No `unitbox/cli.py` exists. The entry point `unitbox.cli:main` points at a module that does not exist. The `__main__.py` defines `main()` but there is no `unitbox/cli.py`.

Let me also verify the conversion math by checking the registry values against known facts:

**Numbers:**
- 0 °C → 32 °F ✓ (freezing point of water)
- 100 °C → 212 °F ✓ (boiling point of water)
- 1609.344 m → 1 mile ✓ (definition of a mile)
- 453.59237 g → 1 pound ✓ (definition of a pound)

---

**Verdict: Must fix.**

**Must fix:**

1. **CLI entry point broken** (`pyproject.toml:13`)
   - **What this is:** The `[project.scripts]` entry point registers `unitbox = "unitbox.cli:main"`.
   - **Problem:** There is no `unitbox/cli.py` file. The only CLI code lives in `unitbox/__main__.py`. Installing the package and running `unitbox` will fail with `ModuleNotFoundError: No module named 'unitbox.cli'`.
   - **Fix:** Either create `unitbox/cli.py` with the `main()` function, or change the entry point to `unitbox.__main__:main`. The second option is simpler and avoids a new file.
   - **If we skip it:** The package cannot be invoked from the command line at all.

**Nice to have:**

2. **Unused import** (`unitbox/__main__.py:3`)
   - `sys` is imported but never used. `sys.exit` and `sys.stderr` are called, so the import is needed — this is not a finding.

**Lean:** -0 lines possible.

**Not checked:** Whether `pytest.approx` tolerance is satisfied by the affine conversion math (requires running tests).
