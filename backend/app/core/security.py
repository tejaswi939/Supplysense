import hashlib
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from .config import settings

_hasher = PasswordHasher()                                  # Argon2id
_DUMMY = _hasher.hash(secrets.token_urlsafe(16))
ALGORITHM, ISSUER = "HS256", "supplysense"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, stored: str | None) -> bool:
    """Takes the same time for an unknown account, so timing does not reveal which emails exist."""
    try:
        return _hasher.verify(stored or _DUMMY, password) and stored is not None
    except (VerificationError, InvalidHashError):
        return False


def create_access_token(user_id: int, token_version: int) -> str:
    now = datetime.now(UTC)
    return jwt.encode({"sub": str(user_id), "ver": token_version, "iss": ISSUER, "iat": now,
                       "exp": now + timedelta(minutes=settings.access_token_minutes)},
                      settings.jwt_secret.get_secret_value(), algorithm=ALGORITHM)


def read_access_token(token: str) -> tuple[int, int]:
    """Raises jwt.InvalidTokenError when the token is wrong, altered or expired."""
    c = jwt.decode(token, settings.jwt_secret.get_secret_value(), algorithms=[ALGORITHM], issuer=ISSUER,
                   options={"require": ["exp", "sub", "ver", "iss"]})
    return int(c["sub"]), int(c["ver"])


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
