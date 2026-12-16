"""Tests for the normalize module."""

import pytest

from verificador_bot.normalize import canonical_key, parse_digits, token


def test_canonical_key_strips_tildes() -> None:
    """Remove accents from vowels in the canonical key."""
    assert canonical_key("GARCÍA", "1234") == "GARCIA|1234"


def test_canonical_key_maps_enye_to_n() -> None:
    """Map the letter Ñ to N in the canonical key."""
    assert canonical_key("NUÑEZ", "1234") == "NUNEZ|1234"


def test_canonical_key_splits_apostrophe() -> None:
    """Split on apostrophes into separate tokens."""
    assert canonical_key("D'EGMONT", "1234") == "D EGMONT|1234"


def test_canonical_key_ignores_comma_and_spacing() -> None:
    """Ignore commas and extra spaces around names."""
    assert (
        canonical_key("ALFARANO , ANNALISA", "1234")
        == "ALFARANO ANNALISA|1234"
    )


def test_canonical_key_ignores_word_order() -> None:
    """Produce the same key regardless of surname and name order."""
    assert canonical_key("Ana Lopez", "5678") == canonical_key(
        "LOPEZ, ANA",
        "5678",
    )


def test_canonical_key_drops_particles_and_sorts() -> None:
    """Drop particles and sort tokens for an out-of-order name."""
    assert canonical_key(
        "BANDA LEDRADO, MARIA SONIA DE LA",
        "1234",
    ) == canonical_key("Maria Sonia de la Banda Ledrado", "1234")
    assert (
        canonical_key("BANDA LEDRADO, MARIA SONIA DE LA", "1234")
        == "BANDA LEDRADO MARIA SONIA|1234"
    )


@pytest.mark.parametrize(
    "digits",
    ["", "123", "12345", "12a4", "१२३४", " 123", "1 23"],
)
def test_canonical_key_rejects_invalid_digits(digits: str) -> None:
    """Raise ValueError when digits are not exactly four 0-9 chars."""
    with pytest.raises(ValueError, match="exactly 4 digits"):
        _ = canonical_key("ANA", digits)


_HMAC_SHA256_HEX_LENGTH = 64


def test_token_is_hmac_sha256_hexdigest() -> None:
    """Return a 64-char hex HMAC-SHA256 digest of the key."""
    result = token("pepper", "ANA|1234")
    assert len(result) == _HMAC_SHA256_HEX_LENGTH
    assert all(char in "0123456789abcdef" for char in result)
    assert result == token("pepper", "ANA|1234")
    assert result != token("other", "ANA|1234")


def test_parse_digits_finds_single_number() -> None:
    """Return the only four-digit number in the text."""
    assert parse_digits("mi numero es 4821, gracias") == "4821"


def test_parse_digits_returns_none_without_number() -> None:
    """Return None when the text has no four-digit number."""
    assert parse_digits("hola, no tengo numero") is None


def test_parse_digits_returns_none_for_multiple_numbers() -> None:
    """Return None when more than one four-digit number is present."""
    assert parse_digits("1234 o 5678") is None


def test_parse_digits_ignores_longer_numbers() -> None:
    """Ignore digit runs longer than four characters."""
    assert parse_digits("ref 12345") is None
