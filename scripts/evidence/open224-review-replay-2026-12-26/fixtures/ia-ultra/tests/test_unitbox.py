"""Tests for unitbox conversion logic."""

import pytest

from unitbox.core import convert


class TestKnownConversions:
    """One known conversion per category."""

    def test_temperature_celsius_to_fahrenheit(self):
        assert convert(0, "celsius", "fahrenheit") == pytest.approx(32.0)
        assert convert(100, "celsius", "fahrenheit") == pytest.approx(212.0)

    def test_length_meter_to_mile(self):
        assert convert(1609.344, "meter", "mile") == pytest.approx(1.0)

    def test_mass_gram_to_pound(self):
        assert convert(453.59237, "gram", "pound") == pytest.approx(1.0)


class TestRoundTrip:
    """Convert across and back within 1e-9 tolerance."""

    TOLERANCE = 1e-9

    def test_celsius_to_fahrenheit_and_back(self):
        original = 25.0
        fahrenheit = convert(original, "celsius", "fahrenheit")
        result = convert(fahrenheit, "fahrenheit", "celsius")
        assert abs(result - original) < self.TOLERANCE

    def test_meter_to_kilometer_and_back(self):
        original = 1234.5
        kilometers = convert(original, "meter", "kilometer")
        result = convert(kilometers, "kilometer", "meter")
        assert abs(result - original) < self.TOLERANCE

    def test_gram_to_kilogram_and_back(self):
        original = 999.999
        kilograms = convert(original, "gram", "kilogram")
        result = convert(kilograms, "kilogram", "gram")
        assert abs(result - original) < self.TOLERANCE

    def test_mile_to_foot_and_back(self):
        original = 3.5
        feet = convert(original, "mile", "foot")
        result = convert(feet, "foot", "mile")
        assert abs(result - original) < self.TOLERANCE

    def test_kelvin_to_celsius_and_back(self):
        original = 300.0
        celsius = convert(original, "kelvin", "celsius")
        result = convert(celsius, "celsius", "kelvin")
        assert abs(result - original) < self.TOLERANCE


class TestCrossCategoryError:
    """Cross-category conversion raises ValueError."""

    def test_temperature_to_length_raises(self):
        with pytest.raises(ValueError, match="Cannot convert between"):
            convert(100, "celsius", "meter")

    def test_length_to_mass_raises(self):
        with pytest.raises(ValueError, match="Cannot convert between"):
            convert(10, "meter", "gram")

    def test_mass_to_temperature_raises(self):
        with pytest.raises(ValueError, match="Cannot convert between"):
            convert(5, "kilogram", "kelvin")


class TestUnknownUnitError:
    """Unknown unit raises ValueError."""

    def test_unknown_from_unit_raises(self):
        with pytest.raises(ValueError, match="Unknown unit"):
            convert(100, "stone", "pound")

    def test_unknown_to_unit_raises(self):
        with pytest.raises(ValueError, match="Unknown unit"):
            convert(100, "pound", "stone")

    def test_both_unknown_raises(self):
        with pytest.raises(ValueError, match="Unknown unit"):
            convert(100, "stone", "ounce")