"""Verify a name and digits pair against the roster and existing claims.

Verification is pure: it reads the roster and the store but never
writes a claim. Callers decide what to persist from the returned result.
"""

from dataclasses import dataclass

from verificador_bot.normalize import canonical_key
from verificador_bot.normalize import token as make_token
from verificador_bot.store import Store


@dataclass(slots=True, frozen=True)
class Ok:
    """A roster entry that is unclaimed or claimed by the same user.

    Attributes:
        token: HMAC token identifying the roster entry.
    """

    token: str


@dataclass(slots=True, frozen=True)
class NotFound:
    """No roster entry matches the name and digits.

    Attributes:
        None.
    """


@dataclass(slots=True, frozen=True)
class Duplicate:
    """A roster entry already claimed by a different user.

    Attributes:
        token: HMAC token identifying the roster entry.
        owner_id: Telegram user identifier that holds the claim.
    """

    token: str
    owner_id: int


type Result = Ok | NotFound | Duplicate


@dataclass(slots=True, frozen=True)
class Verifier:
    """Check name and digits pairs against the roster and stored claims.

    Attributes:
        roster: Set of valid roster tokens.
        store: Store holding the existing claims.
        pepper: Secret value used as the HMAC key.
    """

    roster: frozenset[str]
    store: Store
    pepper: str

    def check(self, name: str, digits: str, user_id: int) -> Result:
        """Check whether a user may claim the roster entry for a name.

        Builds the canonical key and its token, then compares the token
        with the roster and the claims already stored.

        Args:
            name: The full name typed by the user.
            digits: The four digits typed by the user.
            user_id: Telegram user identifier making the attempt.

        Returns:
            Ok if the entry exists and is free or owned by user_id,
            Duplicate if it is owned by another user, and NotFound
            otherwise, including when the digits are malformed.
        """
        try:
            key = canonical_key(name, digits)
        except ValueError:
            return NotFound()
        tok = make_token(self.pepper, key)
        if tok not in self.roster:
            return NotFound()
        claim = self.store.get_claim(tok)
        if claim is None or claim.user_id == user_id:
            return Ok(token=tok)
        return Duplicate(token=tok, owner_id=claim.user_id)
