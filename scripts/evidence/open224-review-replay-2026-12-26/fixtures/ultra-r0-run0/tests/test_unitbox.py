"""Tests for unitbox core conversion functionality."""

import pytest

from unitbox.core import (
    CategoryMismatchError,
    UnitNotFoundError,
    convert,
)


class TestKnownConversions:
    """Test one known conversion per category."""

    def test_temperature_celsius_to_fahrenheit(self):
        """100°C should equal 212°F."""
        result = convert(100, "celsius", "fahrenheit")
        assert result == 212.0

    def test_length_meter_to_mile(self):
        """1609.344 meters should equal 1 mile."""
        result = convert(1609.344, "meter", "mile")
        assert result == pytest.approx(1.0)

    def test_mass_gram_to_pound(self):
        """453.59237 grams should equal 1 pound."""
        result = convert(453.59237, "gram", "pound")
        assert result == pytest.approx(1.0)


class TestRoundTrip:
    """Test that converting and converting back gives approximately the original value."""

    def test_temperature_round_trip(self):
        """Converting 25°C to Fahrenheit and back should give ~25°C."""
        fahrenheit = convert(25, "celsius", "fahrenheit")
        back = convert(fahrenheit, "fahrenheit", "celsius")
        assert back == pytest.approx(25.0, rel=1e-9)

    def test_length_round_trip(self):
        """Converting 5 km to miles and back should give ~5 km."""
        miles = convert(5, "kilometer", "mile")
        back = convert(miles, "mile", "kilometer")
        assert back == pytest.approx(5.0, rel=1e-9)

    def test_mass_round_trip(self):
        """Converting 2 kg to pounds and back should give ~2 kg."""
        pounds = convert(2, "kilogram", "pound")
        back = convert(pounds, "pound", "kilogram")
        assert back == pytest.approx(2.0, rel=1e-9)


class TestCrossCategoryError:
    """Test that converting between different categories raises an error."""

    def test_cannot_convert_temperature_to_length(self):
        """Converting celsius to meter should raise CategoryMismatchError."""
        with pytest.raises(CategoryMismatchError):
            convert(100, "celsius", "meter")

    def test_cannot_convert_length_to_mass(self):
        """Converting meter to gram should raise CategoryMismatchError."""
        with pytest.raises(CategoryMismatchError):
            convert(1, "meter", "gram")


class TestUnknownUnitError:
    """Test that unknown units raise an error."""

    def test_unknown_from_unit(self):
        """Converting from an unknown unit should raise UnitNotFoundError."""
        with pytest.raises(UnitNotFoundError):
            convert(100, "stone", "kilogram")

    def test_unknown_to_unit(self):
        """Converting to an unknown unit should raise UnitNotFoundError."""
        with pytest.raises(UnitNotFoundError):
            convert(100, "kilogram", "ounce")

    def test_both_units_unknown(self):
        """Converting between two unknown units should raise UnitNotFoundError."""
        with pytest.raises(UnitNotFoundError):
            convert(100, "stone", "ounce")