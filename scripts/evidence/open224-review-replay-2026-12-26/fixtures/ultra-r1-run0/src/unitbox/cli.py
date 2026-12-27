"""CLI interface for unitbox."""

import sys

from unitbox import convert


def main() -> None:
    """CLI entry point: unitbox VALUE FROM TO."""
    if len(sys.argv) != 4:
        print("Usage: unitbox VALUE FROM TO", file=sys.stderr)
        sys.exit(1)

    try:
        value = float(sys.argv[1])
        from_unit = sys.argv[2]
        to_unit = sys.argv[3]
        result = convert(value, from_unit,to_unit)
        print(result)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)