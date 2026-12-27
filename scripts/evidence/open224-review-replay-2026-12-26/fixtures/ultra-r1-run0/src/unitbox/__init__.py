"""Unit conversion library with registry-based conversion."""

# Registry structure:
# - For simple-ratio units (length, mass): {unit: multiplier_relative_to_base}
# - For affine units (temperature): {unit: (scale, offset)} where:
#   value_in_base = (value * scale) + offset
#   value_from_base = (value - offset) / scale

# Base units: celsius (temperature), meter (length), gram (mass)

TEMPERATURE_UNITS = {
    "celsius": (1.0, 0.0),
    "fahrenheit": (5 / 9, -32 * 5 / 9),  # °F → °C: (F - 32) * 5/9
    "kelvin": (1.0, -273.15),  # K → °C: K - 273.15
}

LENGTH_UNITS = {
    "meter": 1.0,
    "kilometer": 1000.0,
    "mile": 1609.344,
    "foot": 0.3048,
}

MASS_UNITS = {
    "gram": 1.0,
    "kilogram": 1000.0,
    "pound": 453.59237,
}

# Map units to their category
UNIT_TO_CATEGORY = {}
for unit in TEMPERATURE_UNITS:
    UNIT_TO_CATEGORY[unit] = "temperature"
for unit in LENGTH_UNITS:
    UNIT_TO_CATEGORY[unit] = "length"
for unit in MASS_UNITS:
    UNIT_TO_CATEGORY[unit] = "mass"


def convert(value: float, from_unit: str, to_unit: str) -> float:
    """Convert value from one unit to another within the same category.
    
    Args:
        value: The numeric value to convert.
        from_unit: The source unit name.
        to_unit: The target unit name.
    
    Returns:
        The converted value.
    
    Raises:
        ValueError: If units are unknown or from different categories.
    """
    from_lower = from_unit.lower()
    to_lower = to_unit.lower()

    # Check if units exist
    if from_lower not in UNIT_TO_CATEGORY:
        raise ValueError(f"Unknown unit: {from_unit}")
    if to_lower not in UNIT_TO_CATEGORY:
        raise ValueError(f"Unknown unit: {to_unit}")

    # Check if same category
    from_category = UNIT_TO_CATEGORY[from_lower]
    to_category = UNIT_TO_CATEGORY[to_lower]
    if from_category != to_category:
        raise ValueError(f"Cannot convert between {from_category} and {to_category}")

    # Convert to base unit, then to target unit
    if from_category == "temperature":
        # Affine conversion: first to celsius (base)
        scale_from, offset_from = TEMPERATURE_UNITS[from_lower]
        value_in_base = (value * scale_from) + offset_from
        # Then from celsius to target
        scale_to, offset_to = TEMPERATURE_UNITS[to_lower]
        result = (value_in_base - offset_to) / scale_to
    elif from_category == "length":
        value_in_base = value * LENGTH_UNITS[from_lower]
        result = value_in_base / LENGTH_UNITS[to_lower]
    else:  # mass
        value_in_base = value * MASS_UNITS[from_lower]
        result = value_in_base / MASS_UNITS[to_lower]

    return result