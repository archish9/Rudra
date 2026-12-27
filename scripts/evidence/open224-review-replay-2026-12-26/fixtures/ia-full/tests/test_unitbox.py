"""Tests for unitbox conversion library."""

import pytest

from unitbox import convert


class TestKnownConversions:
    """One known conversion per category."""

    def test_celsius_to_fahrenheit(self):
        assert convert(0, "celsius", "fahrenheit") == 32.0

    def test_meter_to_kilometer(self):
        assert convert(1000, "meter", "kilometer") == 1.0

    def test_gram_to_pound(self):
        assert convert(453.59237, "gram", "pound") == pytest.approx(1.0)


class TestRoundTrip:
    """Round-trip property: A -> B -> A should return the original value."""

    TOLERANCE = 1e-9

    def test_temperature_roundtrip(self):
        original = 25.0
        result = convert(convert(original, "celsius", "fahrenheit"), "fahrenheit", "celsius")
        assert result == pytest.approx(original, abs=self.TOLERANCE)

    def test_length_roundtrip(self):
        original = 42.5
        result = convert(convert(original, "meter", "mile"), "mile", "meter")
        assert result == pytest.approx(original, abs=self.TOLERANCE)

    def test_mass_roundtrip(self):
        original = 17.0
        result = convert(convert(original, "gram", "kilogram"), "kilogram", "gram")
        assert result == pytest.approx(original, abs=self.TOLERANCE)


class TestCrossCategoryError:
    """Cross-category conversion should raise ValueError."""

    def test_temperature_to_length(self):
        with pytest.raises(ValueError, match="Cannot convert between"):
            convert(100, "celsius", "meter")

    def test_length_to_mass(self):
        with pytest.raises(ValueError, match="Cannot convert between"):
            convert(10, "meter", "gram")


class TestUnknownUnitError:
    """Unknown unit should raise ValueError."""

    def test_unknown_from_unit(self):
        with pytest.raises(ValueError, match="Unknown unit"):
            convert(10, "stone", "kilogram")

    def test_unknown_to_unit(self):
        with pytest.raises(ValueError, match="Unknown unit"):
            convert(10, "kilogram", "ounce")