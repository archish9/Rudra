What this change does: This run created a unit conversion library (`unitbox`) with a registry-based `convert()` function, an affine-aware temperature conversion, a CLI entry point, and pytest tests covering known conversions, round-trips, cross-category errors, and unknown-unit errors. The package uses a `src/` layout with no explicit package discovery config in `pyproject.toml`.

Verdict: Must fix (import will break at install time).

---

**Must fix:**

1. **Import path broken at install time** (`tests/test_unitbox.py:5`)
   - **What this is:** The test imports `from src.unitbox import convert`, but the `pyproject.toml` has no `[tool.setuptools.packages.find]` section and no `src-layout` marker. Without explicit package discovery config, setuptools defaults to finding packages in the root directory (looking for `unitbox/`, not `src/unitbox/`). After `pip install -e .`, Python will find `unitbox` directly on the path, not `src.unitbox`.
   - **Problem:** Running `pytest` after installation will raise `ModuleNotFoundError: No module named 'src.unitbox'`. The test only passes in the current dev environment because `PYTHONPATH` or the test runner happens to have `src/` on the path.
   - **Fix:** Either (a) add `[tool.setuptools.packages.find]` with `where = ["src"]` to `pyproject.toml` so `src.unitbox` is the installed package name, or (b) change the import to `from unitbox import convert` and move `src/unitbox/` to `unitbox/` at the project root. Option (a) preserves the src layout and matches the current import.
   - **If we skip it:** The installed package is broken — `unitbox` CLI works but `import unitbox` fails, and `pytest` fails after install.

---

**Should fix:**

2. **CLI entry point points to wrong module** (`pyproject.toml:13`)
   - **What this is:** The console script is `unitbox = "unitbox.cli:main"`, but the module is at `src/unitbox/cli.py`. After install, setuptools will look for `unitbox.cli` as a top-level package.
   - **Problem:** Same root cause as finding 1. Without explicit package discovery, `unitbox` is not a package at all — the CLI entry point will fail with `ModuleNotFoundError`.
   - **Fix:** Same fix as finding 1: add `[tool.setuptools.packages.find]` with `where = ["src"]` so `src/unitbox/` is installed as the `unitbox` package. Then `unitbox.cli` resolves correctly to `src/unitbox/cli.py`.
   - **If we skip it:** `unitbox` command fails immediately after install.

3. **Missing `packages.find` config** (`pyproject.toml` — no `[tool.setuptools.packages.find]` section)
   - **What this is:** With a `src/` layout and no explicit discovery config, setuptools will not find `src/unitbox/` as the `unitbox` package.
   - **Problem:** This single gap causes both findings 1 and 2. It is not a style preference — the package simply will not install correctly.
   - **Fix:** Add to `pyproject.toml`:
     ```toml
     [tool.setuptools.packages.find]
     where = ["src"]
     ```
   - **If we skip it:** The package installs nothing usable.

---

**Nice to have:**

4. **Missing test for case-insensitive known conversion** (`tests/test_unitbox.py`)
   - **What this is:** The code lowercases unit names, but the known-conversion tests only use lowercase. There is no test that `convert(0, "CELSIUS", "FAHRENHEIT")` returns 32.
   - **Problem:** Low risk since the lowercasing is simple, but a bug there would not be caught.
   - **Fix:** Add one case-insensitive test per category in `TestKnownConversions`.

5. **Missing test for kelvin to fahrenheit** (`tests/test_unitbox.py`)
   - **What this is:** No test converts directly between kelvin and fahrenheit (only through celsius as an intermediate).
   - **Problem:** The affine formula is tested indirectly but not directly. A mistake in the kelvin offset would only be caught by round-trip tests.
   - **Fix:** Add `assert convert(273.15, "kelvin", "fahrenheit") == pytest.approx(32.0)`.

---

Lean: -0 lines possible. No dead code, unused options, or unnecessary abstractions found.

Not checked: runtime behavior of the CLI (no shell access), actual test pass/fail (no test runner), floating-point edge cases at extreme temperatures (e.g. near absolute zero), whether the project README exists.
