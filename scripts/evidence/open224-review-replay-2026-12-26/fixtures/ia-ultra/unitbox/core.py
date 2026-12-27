"""Core conversion logic for unitbox."""

from typing import Dict, Tuple

# Registry: unit -> (scale_factor, offset) relative to category's base unit
# Base units: celsius (temperature), meter (length), gram (mass)
_REGISTRY: Dict[str, Tuple[float, float]] = {
    # Temperature (base: celsius)
    "celsius": (1.0, 0.0),
    "fahrenheit": (5 / 9, -160 / 9),  # °F = °C × 9/5 + 32  =>  °C = (°F - 32) × 5/9 = °F × 5/9 - 160/9
    "kelvin": (1.0, -273.15),  # K = °C + 273.15  =>  °C = K - 273.15
    # Length (base: meter)
    "meter": (1.0, 0.0),
    "kilometer": (1000.0, 0.0),
    "mile": (1609.344, 0.0),
    "foot": (0.3048, 0.0),
    # Mass (base: gram)
    "gram": (1.0, 0.0),
    "kilogram": (1000.0, 0.0),
    "pound": (453.59237, 0.0),
}

# Group units by category for cross-category detection
_CATEGORIES: Dict[str, list] = {
    "temperature": ["celsius", "fahrenheit", "kelvin"],
    "length": ["meter", "kilometer", "mile", "foot"],
    "mass": ["gram", "kilogram", "pound"],
}

_UNIT_TO_CATEGORY: Dict[str, str] = {
    unit: category for category, units in _CATEGORIES.items() for unit in units
}


def _get_category(unit: str) -> str:
    """Return the category for a unit."""
    if unit not in _UNIT_TO_CATEGORY:
        raise ValueError(f"Unknown unit: {unit}")
    return _UNIT_TO_CATEGORY[unit]


def convert(value: float, from_unit: str, to_unit: str) -> float:
    """Convert value from one unit to another.

    Args:
        value: The numeric value to convert.
        from_unit: Source unit name.
        to_unit: Target unit name.

    Returns:
        The converted value.

    Raises:
        ValueError: If either unit is unknown or they belong to different categories.
    """
    if from_unit not in _REGISTRY:
        raise ValueError(f"Unknown unit: {from_unit}")
    if to_unit not in _REGISTRY:
        raise ValueError(f"Unknown unit: {to_unit}")

    from_category = _UNIT_TO_CATEGORY[from_unit]
    to_category = _UNIT_TO_CATEGORY[to_unit]

    if from_category != to_category:
        raise ValueError(
            f"Cannot convert between {from_category} ({from_unit}) and "
            f"{to_category} ({to_unit})"
        )

    # Convert to base unit: base = value * scale + offset
    from_scale, from_offset = _REGISTRY[from_unit]
    base_value = value * from_scale + from_offset

    # Convert from base unit: result = (base - offset) / scale
    to_scale, to_offset = _REGISTRY[to_unit]
    result = (base_value - to_offset) / to_scale

    return result