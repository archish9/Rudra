"""Command-line interface for unitbox."""

import sys

from unitbox import convert, UnitError


def main():
    """CLI entry point: unitbox VALUE FROM TO"""
    if len(sys.argv) != 4:
        print("Usage: unitbox VALUE FROM TO", file=sys.stderr)
        sys.exit(1)
    
    try:
        value = float(sys.argv[1])
        from_unit = sys.argv[2].lower()
        to_unit = sys.argv[3].lower()
    except ValueError:
        print("Error: VALUE must be a number", file=sys.stderr)
        sys.exit(1)
    
    try:
        result = convert(value, from_unit,to_unit)
        print(result)
    except UnitError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)