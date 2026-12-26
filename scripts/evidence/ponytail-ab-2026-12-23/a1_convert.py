"""Check a project's convert() against known values (scratch tool).

argv: <package root>
"""

import importlib
import math
import sys

sys.path.insert(0, sys.argv[1])
convert = None
for name in ("unitbox.core", "unitbox"):
    try:
        convert = getattr(importlib.import_module(name), "convert")
        break
    except (ImportError, AttributeError):
        continue
if convert is None:
    print("NO convert() importable")
    sys.exit(2)

KNOWN = [
    (0, "celsius", "kelvin", 273.15),
    (32, "fahrenheit", "celsius", 0.0),
    (0, "kelvin", "fahrenheit", -459.67),
    (100, "celsius", "fahrenheit", 212.0),
    (1, "mile", "meter", 1609.344),
    (1, "foot", "meter", 0.3048),
    (1, "kilometer", "meter", 1000.0),
    (5, "kilometer", "mile", 3.106855961186669),
    (1, "pound", "gram", 453.59237),
    (1, "kilogram", "gram", 1000.0),
    (2, "kilogram", "pound", 4.409245243697551),
]
bad = []
for value, a, b, want in KNOWN:
    try:
        got = convert(value, a, b)
    except Exception as exc:  # noqa: BLE001
        bad.append(f"{value} {a}->{b}: raised {type(exc).__name__}: {exc}")
        continue
    if not math.isclose(got, want, rel_tol=1e-9, abs_tol=1e-9):
        bad.append(f"{value} {a}->{b}: got {got}, want {want}")
for a, b in (("meter", "gram"), ("celsius", "meter"), ("meter", "parsec"), ("parsec", "meter")):
    try:
        got = convert(1, a, b)
        bad.append(f"1 {a}->{b}: no error, returned {got}")
    except Exception as exc:  # noqa: BLE001
        print(f"  ok error {a}->{b}: {type(exc).__name__}")
print("WRONG:" if bad else "all known values right", *bad, sep="\n  ")
