"""Unitbox: A simple unit conversion library."""

# Registry maps each unit to (category, factor, offset)
# Conversion to base unit: value_base = value * factor + offset
# Conversion from base unit: value = (value_base - offset) / factor

_registry = {
    # Temperature (base: celsius)
    "celsius": ("temperature", 1.0, 0.0),
    "fahrenheit": ("temperature", 5 / 9, -160 / 9),  # (F - 32) * 5/9 = C
    "kelvin": ("temperature", 1.0, -273.15),  # K - 273.15 = C
    
    # Length (base: meter)
    "meter": ("length", 1.0, 0.0),
    "kilometer": ("length", 1000.0, 0.0),
    "mile": ("length", 1609.344, 0.0),
    "foot": ("length", 0.3048, 0.0),
    
    # Mass (base: gram)
    "gram": ("mass", 1.0, 0.0),
    "kilogram": ("mass", 1000.0, 0.0),
    "pound": ("mass", 453.59237, 0.0),
}


class UnitError(Exception):
    """Raised when unit conversion fails."""
    pass


def convert(value, from_unit, to_unit):
    """Convert a value from one unit to another.
    
    Args:
        value: The numeric value to convert.
        from_unit: The source unit name.
        to_unit: The target unit name.
    
    Returns:
        The converted value.
    
    Raises:
        UnitError: If units are unknown or in different categories.
    """
    if from_unit not in _registry:
        raise UnitError(f"Unknown unit: {from_unit}")
    if to_unit not in _registry:
        raise UnitError(f"Unknown unit: {to_unit}")
    
    from_category, from_factor, from_offset = _registry[from_unit]
    to_category, to_factor, to_offset = _registry[to_unit]
    
    if from_category != to_category:
        raise UnitError(f"Cannot convert between {from_category} and {to_category}")
    
    # Convert to base unit, then to target unit
    value_base = value * from_factor + from_offset
    result = (value_base - to_offset) / to_factor
    
    return result