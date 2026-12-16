"""Normalize names and digits into canonical keys and tokens.

Names are compared regardless of accents, punctuation, particles and
word order. The canonical key is combined with the four digits and
hashed with a pepper so that stored tokens do not expose raw names.
"""

import hashlib
import hmac
import re
import unicodedata

_PARTICLES: frozenset[str] = frozenset({"DE", "DEL", "LA", "LAS", "LOS", "Y"})
_PUNCTUATION: str = "-'\u2019,."
_PUNCTUATION_TABLE: dict[int, int] = {
    ord(char): ord(" ") for char in _PUNCTUATION
}
_DIGITS_PATTERN: re.Pattern[str] = re.compile(r"[0-9]{4}")
_TEXT_DIGITS_PATTERN: re.Pattern[str] = re.compile(
    r"(?<![0-9])[0-9]{4}(?![0-9])",
)


def canonical_key(name: str, digits: str) -> str:
    """Build the canonical key for a name and its four digits.

    Uppercases the name, strips accents (including Ñ to N), replaces
    punctuation with spaces, drops particles, sorts the remaining
    tokens so word order does not matter, and appends the digits.

    Args:
        name: The full name as written in the source document.
        digits: Exactly four digits identifying the record.

    Returns:
        The canonical key in the form 'TOKENS|DIGITS'.

    Raises:
        ValueError: If digits is not exactly four characters in 0-9.
    """
    if _DIGITS_PATTERN.fullmatch(digits) is None:
        msg = f"digits must be exactly 4 digits, got {digits!r}"
        raise ValueError(msg)

    upper = name.upper().translate(_PUNCTUATION_TABLE)
    decomposed = unicodedata.normalize("NFKD", upper)
    stripped = "".join(
        char for char in decomposed if not unicodedata.combining(char)
    )
    tokens = sorted(
        token for token in stripped.split() if token not in _PARTICLES
    )
    return f"{' '.join(tokens)}|{digits}"


def token(pepper: str, key: str) -> str:
    """Compute the HMAC-SHA256 token of a canonical key.

    Args:
        pepper: Secret value used as the HMAC key.
        key: The canonical key produced by 'canonical_key'.

    Returns:
        The hexadecimal HMAC-SHA256 digest of the key.
    """
    return hmac.new(
        pepper.encode("utf-8"),
        key.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def parse_digits(text: str) -> str | None:
    """Extract the single four-digit number from user text.

    Args:
        text: Free text sent by the user.

    Returns:
        The four-digit string if exactly one is found, otherwise None.
    """
    matches = [match.group() for match in _TEXT_DIGITS_PATTERN.finditer(text)]
    if len(matches) != 1:
        return None
    return matches[0]
