"""Command-line interface for unitbox."""

from __future__ import annotations

import sys

from unitbox import convert
from unitbox.core import CategoryMismatchError, UnitNotFoundError


def main() -> None:
    """CLI entry point: unitbox VALUE FROM TO."""
    if len(sys.argv) != 4:
        print(f"Usage: {sys.argv[0]} VALUE FROM TO", file=sys.stderr)
        sys.exit(1)

    try:
        value = float(sys.argv[1])
        from_unit = sys.argv[2]
        to_unit = sys.argv[3]
        result = convert(value, from_unit,to_unit)
        print(result)
    except (ValueError, UnitNotFoundError, CategoryMismatchError) as e:
        print(e, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()