"""Unit conversion core with affine transformation registry."""

from __future__ import annotations

from dataclasses import dataclass


class UnitboxError(Exception):
    """Base exception for unitbox errors."""
    pass


class UnitNotFoundError(UnitboxError):
    """Raised when a unit is not found in the registry."""
    pass


class CategoryMismatchError(UnitboxError):
    """Raised when converting between units of different categories."""
    pass


@dataclass(frozen=True)
class UnitDefinition:
    """Definition of a unit with its category and affine transformation."""
    category: str
    offset: float
    scale: float


# Registry: unit name -> (category, offset, scale)
# Conversion to base unit: base_value = (value - offset) * scale
_REGISTRY: dict[str, UnitDefinition] = {
    # Temperature (base: celsius)
    "celsius": UnitDefinition("temperature", 0.0, 1.0),
    "fahrenheit": UnitDefinition("temperature", 32.0, 5.0 / 9.0),
    "kelvin": UnitDefinition("temperature", -273.15, 1.0),
    # Length (base: meter)
    "meter": UnitDefinition("length", 0.0, 1.0),
    "kilometer": UnitDefinition("length", 0.0, 0.001),
    "mile": UnitDefinition("length", 0.0, 1609.344),
    "foot": UnitDefinition("length", 0.0, 0.3048),
    # Mass (base: gram)
    "gram": UnitDefinition("mass", 0.0, 1.0),
    "kilogram": UnitDefinition("mass", 0.0, 0.001),
    "pound": UnitDefinition("mass", 0.0, 453.59237),
}


def convert(value: float, from_unit: str, to_unit: str) -> float:
    """Convert a value from one unit to another.

    Args:
        value: The numeric value to convert.
        from_unit: The source unit name.
        to_unit: The target unit name.

    Returns:
        The converted value in the target unit.

    Raises:
        UnitNotFoundError: If either unit is not in the registry.
        CategoryMismatchError: If the units are from different categories.
    """
    if from_unit not in _REGISTRY:
        raise UnitNotFoundError(f"Unknown unit: {from_unit}")
    if to_unit not in _REGISTRY:
        raise UnitNotFoundError(f"Unknown unit: {to_unit}")

    from_def = _REGISTRY[from_unit]
    to_def = _REGISTRY[to_unit]

    if from_def.category != to_def.category:
        raise CategoryMismatchError(
            f"Cannot convert between {from_def.category} and {to_def.category}"
        )

    # Convert to base unit, then to target unit
    base_value = (value - from_def.offset) * from_def.scale
    result = base_value / to_def.scale + to_def.offset
    return result