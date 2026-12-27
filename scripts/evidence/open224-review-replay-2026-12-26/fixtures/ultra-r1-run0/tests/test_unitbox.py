"""Tests for unitbox unit conversion library."""

import pytest

from src.unitbox import convert


class TestKnownConversions:
    """Test known conversions for each category."""

    def test_temperature_celsius_to_fahrenheit(self):
        """Known conversion: 0°C = 32°F, 100°C = 212°F."""
        assert convert(0, "celsius", "fahrenheit") == pytest.approx(32.0)
        assert convert(100, "celsius", "fahrenheit") == pytest.approx(212.0)

    def test_temperature_celsius_to_kelvin(self):
        """Known conversion: 0°C = 273.15K, 100°C = 373.15K."""
        assert convert(0, "celsius", "kelvin") == pytest.approx(273.15)
        assert convert(100, "celsius", "kelvin") == pytest.approx(373.15)

    def test_temperature_fahrenheit_to_celsius(self):
        """Known conversion: 32°F = 0°C, 212°F = 100°C."""
        assert convert(32, "fahrenheit", "celsius") == pytest.approx(0.0)
        assert convert(212, "fahrenheit", "celsius") == pytest.approx(100.0)

    def test_length_meter_to_kilometer(self):
        """Known conversion: 1000m = 1km."""
        assert convert(1000, "meter", "kilometer") == pytest.approx(1.0)

    def test_length_mile_to_meter(self):
        """Known conversion: 1 mile = 1609.344 meters."""
        assert convert(1, "mile", "meter") == pytest.approx(1609.344)

    def test_length_foot_to_meter(self):
        """Known conversion: 1 foot = 0.3048 meters."""
        assert convert(1, "foot", "meter") == pytest.approx(0.3048)

    def test_mass_gram_to_kilogram(self):
        """Known conversion: 1000g = 1kg."""
        assert convert(1000, "gram", "kilogram") == pytest.approx(1.0)

    def test_mass_pound_to_gram(self):
        """Known conversion: 1 lb = 453.59237g."""
        assert convert(1, "pound", "gram") == pytest.approx(453.59237)


class TestRoundTripConversions:
    """Test that converting forward and back returns approximately the original value."""

    TOLERANCE = 1e-9

    def test_temperature_roundtrip_celsius_fahrenheit(self):
        """Round-trip: celsius -> fahrenheit -> celsius."""
        original = 25.0
        intermediate = convert(original, "celsius", "fahrenheit")
        result = convert(intermediate, "fahrenheit", "celsius")
        assert result == pytest.approx(original, abs=self.TOLERANCE)

    def test_temperature_roundtrip_celsius_kelvin(self):
        """Round-trip: celsius -> kelvin -> celsius."""
        original = 25.0
        intermediate = convert(original, "celsius", "kelvin")
        result = convert(intermediate, "kelvin", "celsius")
        assert result == pytest.approx(original, abs=self.TOLERANCE)

    def test_temperature_roundtrip_fahrenheit_kelvin(self):
        """Round-trip: fahrenheit -> kelvin -> fahrenheit."""
        original = 77.0
        intermediate = convert(original, "fahrenheit", "kelvin")
        result = convert(intermediate, "kelvin", "fahrenheit")
        assert result == pytest.approx(original, abs=self.TOLERANCE)

    def test_length_roundtrip_meter_mile(self):
        """Round-trip: meter -> mile -> meter."""
        original = 1609.344
        intermediate = convert(original, "meter", "mile")
        result = convert(intermediate, "mile", "meter")
        assert result == pytest.approx(original, abs=self.TOLERANCE)

    def test_length_roundtrip_kilometer_foot(self):
        """Round-trip: kilometer -> foot -> kilometer."""
        original = 1.0
        intermediate = convert(original, "kilometer", "foot")
        result = convert(intermediate, "foot", "kilometer")
        assert result == pytest.approx(original, abs=self.TOLERANCE)

    def test_mass_roundtrip_gram_pound(self):
        """Round-trip: gram -> pound -> gram."""
        original = 453.59237
        intermediate = convert(original, "gram", "pound")
        result = convert(intermediate, "pound", "gram")
        assert result == pytest.approx(original, abs=self.TOLERANCE)

    def test_mass_roundtrip_kilogram_gram(self):
        """Round-trip: kilogram -> gram -> kilogram."""
        original = 1.0
        intermediate = convert(original, "kilogram", "gram")
        result = convert(intermediate, "gram", "kilogram")
        assert result == pytest.approx(original, abs=self.TOLERANCE)


class TestCrossCategoryErrors:
    """Test that converting between different categories raises ValueError."""

    def test_temperature_to_length_raises(self):
        """Cannot convert temperature to length."""
        with pytest.raises(ValueError, match="Cannot convert between temperature and length"):
            convert(100, "celsius", "meter")

    def test_temperature_to_mass_raises(self):
        """Cannot convert temperature to mass."""
        with pytest.raises(ValueError, match="Cannot convert between temperature and mass"):
            convert(100, "kelvin", "gram")

    def test_length_to_temperature_raises(self):
        """Cannot convert length to temperature."""
        with pytest.raises(ValueError, match="Cannot convert between length and temperature"):
            convert(1, "meter", "celsius")

    def test_length_to_mass_raises(self):
        """Cannot convert length to mass."""
        with pytest.raises(ValueError, match="Cannot convert between length and mass"):
            convert(1, "mile", "kilogram")

    def test_mass_to_temperature_raises(self):
        """Cannot convert mass to temperature."""
        with pytest.raises(ValueError, match="Cannot convert between mass and temperature"):
            convert(1, "pound", "fahrenheit")

    def test_mass_to_length_raises(self):
        """Cannot convert mass to length."""
        with pytest.raises(ValueError, match="Cannot convert between mass and length"):
            convert(1, "gram", "foot")


class TestUnknownUnitErrors:
    """Test that unknown units raise ValueError."""

    def test_unknown_from_unit_raises(self):
        """Unknown source unit raises ValueError."""
        with pytest.raises(ValueError, match="Unknown unit: stone"):
            convert(1, "stone", "kilogram")

    def test_unknown_to_unit_raises(self):
        """Unknown target unit raises ValueError."""
        with pytest.raises(ValueError, match="Unknown unit: league"):
            convert(1, "meter", "league")

    def test_unknown_both_units_raises(self):
        """Both units unknown raises ValueError for from_unit first."""
        with pytest.raises(ValueError, match="Unknown unit: foo"):
            convert(1, "foo", "bar")

    def test_case_insensitive_unknown_unit(self):
        """Unknown units are case-insensitive."""
        with pytest.raises(ValueError, match="Unknown unit: CELSIUSS"):
            convert(1, "CELSIUSS", "meter")