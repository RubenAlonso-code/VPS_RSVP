"""Password hashing with the standard library.

PBKDF2-HMAC-SHA256, chosen because it needs no dependency and this repository has no Python lock file
yet. Argon2id would be a better choice for memory hardness, and adopting it is a dependency decision
belonging to F1-02, when persistence and a lock file exist. The encoded format here carries its own
parameters, so raising the cost later does not invalidate existing hashes, and swapping the algorithm only
requires accepting both formats during a transition.

Encoded form: `pbkdf2_sha256$<iterations>$<salt base64>$<derived key base64>`
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets

ALGORITHM = "pbkdf2_sha256"

# OWASP's current floor for PBKDF2-HMAC-SHA256. Deliberately expensive: a login is the one place where
# spending a few hundred milliseconds is the point.
DEFAULT_ITERATIONS = 600_000

SALT_BYTES = 16
KEY_BYTES = 32

# A ceiling on the iteration count read back out of a stored hash. The value comes from our own storage
# rather than from a request, so this is defence against a corrupted or tampered record turning one login
# into a minute of CPU, not against an attacker-supplied parameter.
MAX_ACCEPTED_ITERATIONS = 5_000_000


class Pbkdf2PasswordHasher:
    """Hashes and verifies passwords."""

    def __init__(self, *, iterations: int = DEFAULT_ITERATIONS, salt_bytes: int = SALT_BYTES) -> None:
        if iterations < 1:
            raise ValueError("iterations must be at least 1")
        if salt_bytes < 8:
            raise ValueError("salt must be at least 8 bytes")
        self._iterations = iterations
        self._salt_bytes = salt_bytes

    def hash(self, password: str) -> str:
        """Return an encoded hash. A fresh random salt is used every time, so the same password hashes
        differently on every call and a stolen store cannot be attacked with one rainbow table."""
        salt = secrets.token_bytes(self._salt_bytes)
        derived = self._derive(password, salt, self._iterations, KEY_BYTES)
        return "$".join(
            (
                ALGORITHM,
                str(self._iterations),
                base64.b64encode(salt).decode("ascii"),
                base64.b64encode(derived).decode("ascii"),
            )
        )

    def verify(self, password: str, encoded: str) -> bool:
        """Return whether `password` matches `encoded`.

        Returns False for anything malformed instead of raising: this is called on the authentication path,
        where an exception would be a different failure from a wrong password, and that difference is
        observable.
        """
        parts = encoded.split("$")
        if len(parts) != 4:
            return False
        algorithm, iterations_text, salt_text, expected_text = parts
        if algorithm != ALGORITHM:
            return False

        try:
            iterations = int(iterations_text)
            salt = base64.b64decode(salt_text, validate=True)
            expected = base64.b64decode(expected_text, validate=True)
        except (binascii.Error, ValueError):
            return False

        if not salt or not expected or iterations < 1 or iterations > MAX_ACCEPTED_ITERATIONS:
            return False

        # The stored parameters are used, not this instance's, so a hash written with a lower cost still
        # verifies after the default is raised.
        derived = self._derive(password, salt, iterations, len(expected))
        return hmac.compare_digest(derived, expected)

    @staticmethod
    def _derive(password: str, salt: bytes, iterations: int, length: int) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=length)
