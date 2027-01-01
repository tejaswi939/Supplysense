from typing import Annotated

from fastapi import APIRouter, Cookie, Request, Response

from ..core.config import settings
from ..core.errors import ApiError
from ..core.permissions import SUPPLIER
from ..core.security import create_access_token, hash_password, verify_password
from ..models import User
from ..services import accounts
from ..services.audit import record
from .deps import CurrentUser, Db, permissions_of
from .schemas import CompanyOut, LoginIn, MeOut, PasswordIn, RegisterIn, TokenOut, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])
COOKIE, COOKIE_PATH = "supplysense_refresh", "/api/v1/auth"
RefreshCookie = Annotated[str | None, Cookie(alias=COOKIE)]


def _session(response: Response, user: User, refresh: str) -> TokenOut:
    """The access token goes to memory in the page; the refresh token to a cookie that scripts cannot read."""
    response.set_cookie(COOKIE, refresh, max_age=settings.refresh_token_days * 86400, path=COOKIE_PATH, httponly=True,
                        secure=settings.cookie_secure, samesite="strict")
    return TokenOut(access_token=create_access_token(user.id, user.token_version),
                    expires_in=settings.access_token_minutes * 60)


@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, response: Response, db: Db) -> TokenOut:
    """Create a company with its default roles and first owner."""
    if not settings.allow_registration:
        raise ApiError(403, "registration_closed", "Registration is closed.")
    user = accounts.create_company(db, body.company_name, body.full_name, body.email, body.password.get_secret_value())
    record(db, request, user, "company.registered", "company", user.company_id)
    return _session(response, user, accounts.issue_refresh(db, user.id))


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Db) -> TokenOut:
    user = accounts.authenticate(db, body.email, body.password.get_secret_value())
    record(db, request, user, "user.signed_in", "user", user.id)
    return _session(response, user, accounts.issue_refresh(db, user.id))


@router.post("/refresh")
def refresh(response: Response, db: Db, token: RefreshCookie = None) -> TokenOut:
    if not token:
        raise ApiError(401, "session_expired", "Please sign in again.")
    user, new = accounts.rotate_refresh(db, token)
    return _session(response, user, new)


@router.post("/logout", status_code=204)
def logout(response: Response, db: Db, token: RefreshCookie = None) -> None:
    if token:
        accounts.end_session(db, token)
    response.delete_cookie(COOKIE, path=COOKIE_PATH, httponly=True, secure=settings.cookie_secure, samesite="strict")


@router.get("/me")
def me(user: CurrentUser) -> MeOut:
    company = CompanyOut.model_validate(user.company)
    if user.role.name == SUPPLIER:              # an outsider: no internal figures
        company = company.model_copy(update={"order_cost": None, "gstin": None, "phone": None, "address": None})
    return MeOut(**UserOut.model_validate(user).model_dump(), company=company, permissions=permissions_of(user))


@router.post("/password")
def change_password(body: PasswordIn, request: Request, response: Response, user: CurrentUser, db: Db) -> TokenOut:
    """Signs out every other session and returns a fresh one."""
    if not verify_password(body.current_password.get_secret_value(), user.password_hash):
        raise ApiError(400, "wrong_password", "The current password is wrong.")
    user.password_hash = hash_password(body.new_password.get_secret_value())
    accounts.end_all_sessions(db, user)
    record(db, request, user, "user.password_changed", "user", user.id)
    return _session(response, user, accounts.issue_refresh(db, user.id))
