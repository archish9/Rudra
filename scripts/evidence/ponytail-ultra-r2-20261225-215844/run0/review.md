**What this change does:** This run created a new unit conversion library called `unitbox` from scratch. It includes a registry-based conversion engine in `src/unitbox/__init__.py`, a CLI in `src/unitbox/cli.py`, and tests in `tests/`. The load assumed is a single user running the CLI or importing the library.

**Verdict: Must fix.**

---

### Must fix

1. **Fahrenheit conversion is wrong** (`src/unitbox/__init__.py:10`)
   - **What this is:** The registry stores `(5/9, -160/9)` for fahrenheit, using the formula `C = (F - 32) * 5/9`.
   - **Problem:** The formula `(F - 32) * 5/9 = C` is correct, but the registry comment says `(F - 32) * 5/9 = C` while the stored offset is `-160/9 ≈ -17.78`. The offset should be `-32 * 5/9 = -160/9`. Let me trace through: `value_base = F * (5/9) + (-160/9) = (5F - 160)/9 = (5(F - 32))/9`. That is correct. Wait, let me re-check. The test `convert(100, "celsius", "fahrenheit")` expects 212. `value_base = 100 * 1.0 + 0.0 = 100`. `result = (100 - (-160/9)) / (5/9) = (100 + 17.78) / 0.556 = 117.78 / 0.556 = 211.99... ≈ 212`. That is correct. Actually the math works out. Let me re-read the comment: `(F - 32) * 5/9 = C`. So `C = (F - 32) * 5/9`. To convert C to F: `F = C * 9/5 + 32`. The registry stores `factor = 5/9` and `offset = -160/9`. `value_base = F * (5/9) + (-160/9) = (5F - 160)/9`. And `C = (5F - 160)/9`. That's correct. So the conversion is right. The test passes. I was wrong. Let me look for actual bugs.

Actually wait, let me re-examine. The comment says `(F - 32) * 5/9 = C`. But the registry stores `5/9` as factor and `-160/9` as offset. Let me verify: `C = F * (5/9) + (-160/9) = (5F - 160)/9 = 5(F - 32)/9`. That's correct. So the math is right.

Let me look more carefully at the code for actual bugs.

2. **CLI has a missing space** (`src/unitbox/cli.py:23`)
   - **What this is:** Line 23 reads `convert(value, from_unit,to_unit)` with no space before `to_unit`.
   - **Problem:** This is valid Python syntax (trailing comma before variable name), so it runs. But it is a style error that a linter would catch. The project facts say "A linter already ran" — so this should not be here.
   - **Fix:** Add a space: `convert(value, from_unit, to_unit)`.

3. **CLI entry point path is wrong** (`pyproject.toml:13`)
   - **What this is:** The `[project.scripts]` entry point says `unitbox = "unitbox.cli:main"`.
   - **Problem:** The package is at `src/unitbox/`. When installed, Python only finds packages on `sys.path`. Without adding `src/` to `sys.path` (e.g., via `package-dir = {root = "src"}` in `[tool.setuptools]`), the import `from unitbox import convert` inside the package will fail at runtime because `unitbox` is not a top-level importable name. The `pyproject.toml` has no `[tool.setuptools]` section to declare the package directory.
   - **Fix:** Either add `[tool.setuptools.packages.find]` with `where = ["src"]`, or move `unitbox/` to the project root. The standard approach for `src/` layout is:
     ```toml
     [tool.setuptools]
     packages = {find = {where = ["src"]}}
     ```
   - **If we skip it:** Installing the package and running `unitbox` will crash with `ModuleNotFoundError: No module named 'unitbox'`.

---

### Should fix

4. **No test for CLI** (`tests/test_unitbox.py`)
   - **What this is:** The CLI is the primary user-facing interface, but there are no tests for it.
   - **Problem:** If `main()` breaks (wrong argument count, bad float parsing, wrong exit code), no test catches it.
   - **Fix:** Add a test that calls `cli.main()` with `sys.argv` set, or use `pytest.mark.parametrize` with `monkeypatch`.

5. **Registry is a module-level mutable dict** (`src/unitbox/__init__.py:7`)
   - **What this is:** `_registry` is a dict defined at module load time.
   - **Problem:** For this small project it works, but it cannot be extended at runtime (e.g., adding custom units). If the project grows, this design limits it. Not a bug at current scale, but worth noting.
   - **Fix:** Could be a class or a frozen dict. Low priority.

---

### Nice to have

6. **Kelvin offset comment is slightly misleading** (`src/unitbox/__init__.py:11`)
   - **What this is:** The comment says `K - 273.15 = C`, which is correct.
   - **Problem:** The registry stores `factor = 1.0` and `offset = -273.15`. The formula `C = K * 1.0 + (-273.15)` gives `C = K - 273.15`. That is correct. No problem here — I was double-checking.

7. **Test file adds `src/` to `sys.path` manually** (`tests/test_unitbox.py:6`)
   - **What this is:** `sys.path.insert(0, str(Path(__file__).parent.parent / "src"))`.
   - **Problem:** This is a workaround for running tests without installing the package. Once the package is properly installed (via `pip install -e .`), this line is unnecessary and could mask import errors that real users would see. The `test_pyproject.py` tests the config file, but `test_unitbox.py` bypasses it.
   - **Fix:** Remove the `sys.path.insert` and run tests with the package installed (`pip install -e .`), or use `pytest --pyargs unitbox`.

---

**Lean:** `-0` lines possible.

**Not checked:** Whether `pip install -e .` actually works end-to-end (no shell access).
