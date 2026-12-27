"""Core conversion logic with unit registry."""

# Registry structure: each unit maps to (category, scale, offset)
# For simple-ratio conversions: offset = 0, scale = conversion factor to base unit
# For affine conversions (temperature): offset != 0
#
# To convert FROM a unit TO its base unit: value = input * scale + offset
# To convert FROM base unit TO a unit: value = (input - offset) / scale

_CATEGORY = 0
_SCALE = 1
_OFFSET = 2

_REGISTRY = {
    # Temperature (base: celsius)
    "celsius":    ("temperature", 1.0, 0.0),
    "fahrenheit": ("temperature", 5.0 / 9.0, -32.0 * 5.0 / 9.0),
    "kelvin":     ("temperature", 1.0, -273.15),
    # Length (base: meter)
    "meter":      ("length", 1.0, 0.0),
    "kilometer":  ("length", 1000.0, 0.0),
    "mile":       ("length", 1609.344, 0.0),
    "foot":       ("length", 0.3048, 0.0),
    # Mass (base: gram)
    "gram":       ("mass", 1.0, 0.0),
    "kilogram":   ("mass", 1000.0, 0.0),
    "pound":      ("mass", 453.59237, 0.0),
}


def convert(value, from_unit, to_unit):
    """Convert a value from one unit to another.

    Args:
        value: The numeric value to convert.
        from_unit: The source unit name.
        to_unit: The target unit name.

    Returns:
        The converted value.

    Raises:
        ValueError: If either unit is unknown or if units are in different categories.
    """
    if from_unit not in _REGISTRY:
        raise ValueError(f"Unknown unit: {from_unit!r}")
    if to_unit not in _REGISTRY:
        raise ValueError(f"Unknown unit: {to_unit!r}")

    from_category, from_scale, from_offset = _REGISTRY[from_unit]
    to_category, to_scale, to_offset = _REGISTRY[to_unit]

    if from_category != to_category:
        raise ValueError(
            f"Cannot convert between {from_category!r} ({from_unit!r}) "
            f"and {to_category!r} ({to_unit!r})"
        )

    # Convert to base unit, then to target unit
    base = value * from_scale + from_offset
    result = (base - to_offset) / to_scale
    return result