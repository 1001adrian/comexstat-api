import base64
import hashlib
import hmac
import os
from datetime import UTC, datetime, timedelta

import jwt


class PasswordHasher:
    ITERATIONS = 600_000
    SALT_BYTES = 16

    def hash(self, password: str) -> str:
        salt = os.urandom(self.SALT_BYTES)
        digest = self._derive(password, salt)
        return ":".join(
            [
                "pbkdf2_sha256",
                str(self.ITERATIONS),
                base64.b64encode(salt).decode(),
                base64.b64encode(digest).decode(),
            ]
        )

    def verify(self, password: str, stored_hash: str) -> bool:
        parts = stored_hash.split(":")
        if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(parts[2])
        expected = base64.b64decode(parts[3])
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(parts[1]))
        return hmac.compare_digest(candidate, expected)

    def _derive(self, password: str, salt: bytes) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, self.ITERATIONS)


class TokenService:
    def __init__(self, secret: str, algorithm: str, expires_in_minutes: int):
        self._secret = secret
        self._algorithm = algorithm
        self._expires_in = timedelta(minutes=expires_in_minutes)

    def issue(self, user_id: int, email: str) -> str:
        issued_at = datetime.now(UTC)
        payload = {
            "sub": str(user_id),
            "email": email,
            "iat": issued_at,
            "exp": issued_at + self._expires_in,
        }
        return jwt.encode(payload, self._secret, algorithm=self._algorithm)

    def subject(self, token: str) -> int | None:
        try:
            payload = jwt.decode(token, self._secret, algorithms=[self._algorithm])
        except jwt.PyJWTError:
            return None
        subject = payload.get("sub")
        if subject is None:
            return None
        return int(subject)
