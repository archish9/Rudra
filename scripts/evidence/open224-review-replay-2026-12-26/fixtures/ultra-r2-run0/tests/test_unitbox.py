"""Tests for unitbox unit conversion library."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import pytest
from unitbox import convert, UnitError


class TestKnownConversions:
    """Test one known conversion per category."""

    def test_celsius_to_fahrenheit(self):
        """100°C should equal 212°F."""
        result = convert(100, "celsius", "fahrenheit")
        assert result == pytest.approx(212.0)

    def test_meter_to_kilometer(self):
        """1000 meters should equal 1 kilometer."""
        result = convert(1000, "meter", "kilometer")
        assert result == 1.0

    def test_gram_to_pound(self):
        """453.59237 grams should equal 1 pound."""
        result = convert(453.59237, "gram", "pound")
        assert result == pytest.approx(1.0)


class TestRoundTripConversions:
    """Test that converting A->B->A returns approximately the original value."""

    def test_temperature_round_trip(self):
        """Converting celsius->fahrenheit->celsius should preserve value."""
        original = 25.0
        intermediate = convert(original, "celsius", "fahrenheit")
        final = convert(intermediate, "fahrenheit", "celsius")
        assert final == pytest.approx(original)

    def test_length_round_trip(self):
        """Converting meter->mile->meter should preserve value."""
        original = 100.0
        intermediate = convert(original, "meter", "mile")
        final = convert(intermediate, "mile", "meter")
        assert final == pytest.approx(original)

    def test_mass_round_trip(self):
        """Converting gram->kilogram->gram should preserve value."""
        original = 500.0
        intermediate = convert(original, "gram", "kilogram")
        final = convert(intermediate, "kilogram", "gram")
        assert final == pytest.approx(original)


class TestCrossCategoryError:
    """Test that converting between different categories raises UnitError."""

    def test_temperature_to_length_raises_error(self):
        """Converting celsius to meter should raise UnitError."""
        with pytest.raises(UnitError) as exc_info:
            convert(100, "celsius", "meter")
        assert "Cannot convert between temperature and length" in str(exc_info.value)

    def test_length_to_mass_raises_error(self):
        """Converting meter to gram should raise UnitError."""
        with pytest.raises(UnitError) as exc_info:
            convert(100, "meter", "gram")
        assert "Cannot convert between length and mass" in str(exc_info.value)


class TestUnknownUnitError:
    """Test that unknown units raise UnitError."""

    def test_unknown_from_unit_raises_error(self):
        """Converting from an unknown unit should raise UnitError."""
        with pytest.raises(UnitError) as exc_info:
            convert(100, "parsec", "meter")
        assert "Unknown unit: parsec" in str(exc_info.value)

    def test_unknown_to_unit_raises_error(self):
        """Converting to an unknown unit should raise UnitError."""
        with pytest.raises(UnitError) as exc_info:
            convert(100, "meter", "lightyear")
        assert "Unknown unit: lightyear" in str(exc_info.value)