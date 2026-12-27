"""Command-line interface for unit conversion."""

import sys

from unitbox.core import convert


def main():
    """CLI entry point: convert VALUE FROM TO."""
    if len(sys.argv) != 4:
        print(f"Usage: {sys.argv[0]} VALUE FROM TO", file=sys.stderr)
        sys.exit(1)

    try:
        value = float(sys.argv[1])
    except ValueError:
        print(f"Invalid numeric value: {sys.argv[1]!r}", file=sys.stderr)
        sys.exit(1)

    from_unit = sys.argv[2].lower()
    to_unit = sys.argv[3].lower()

    try:
        result = convert(value, from_unit, to_unit)
    except ValueError as e:
        print(e, file=sys.stderr)
        sys.exit(1)

    print(result)


if __name__ == "__main__":
    main()