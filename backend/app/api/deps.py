from typing import Annotated

import jwt
from fastapi import Depends, Path, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from ..core.db import get_db, session_factory
from ..core.errors import ApiError
from ..core.permissions import PERMISSIONS
from ..core.security import read_access_token
from ..models import User

PathId = Annotated[int, Path(ge=1, le=2**63 - 1)]

# scope="function": commit before the response is sent, so "saved" is never reported for a failed commit
Db = Annotated[Session, Depends(get_db, scope="function")]
Sessions = Annotated[object, Depends(session_factory)]
_bearer = HTTPBearer(auto_error=False)


def current_user(db: Db, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> User:
    error = ApiError(401, "not_authenticated", "Please sign in.", {"WWW-Authenticate": "Bearer"})
    if credentials is None:
        raise error
    try:
        user_id, version = read_access_token(credentials.credentials)
    except (jwt.InvalidTokenError, ValueError):
        raise error from None
    user = db.get(User, user_id)
    if user is None or not user.is_active or user.token_version != version:
        raise error
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def permissions_of(user: User) -> list[str]:
    return [p.code for p in user.role.permissions]


def require(code: str):
    """Dependency: the signed-in user, if their role has this permission."""
    if code not in PERMISSIONS:
        raise RuntimeError(f"unknown permission {code}")

    def check(user: CurrentUser) -> User:
        if code not in permissions_of(user):
            raise ApiError(403, "forbidden", "Your role does not allow this.")
        return user

    return Depends(check)


class Page:
    def __init__(self, page: Annotated[int, Query(ge=1, le=100_000)] = 1,
                 size: Annotated[int, Query(ge=1, le=200)] = 25):
        self.page, self.size, self.offset = page, size, (page - 1) * size


Paging = Annotated[Page, Depends()]


def given(*pairs) -> list:
    """Query conditions for the filters that were actually used: (value, function that builds the condition)."""
    return [build(value) for value, build in pairs if value is not None]
