"""Companies, sign-in sessions and users."""
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.errors import ApiError
from ..core.permissions import OWNER, ROLES
from ..core.security import hash_password, new_refresh_token, token_digest, verify_password
from ..models import Company, Permission, RefreshToken, Role, User

RACE_SECONDS = 10        # two tabs may refresh at the same moment; that is not theft


def create_company(db: Session, name: str, owner_name: str, email: str, password: str,
                   data_class: str = "actual") -> User:
    company = Company(name=name, data_class=data_class)
    db.add(company)
    db.flush()
    known = {p.code: p for p in db.scalars(select(Permission))}
    roles = {r: Role(company_id=company.id, name=r, is_system=True, permissions=[known[c] for c in sorted(codes)])
             for r, codes in ROLES.items()}
    db.add_all(roles.values())
    db.flush()
    return create_user(db, company.id, roles[OWNER].id, owner_name, email, password)


def create_user(db: Session, company_id: int, role_id: int, name: str, email: str, password: str,
                supplier_id: int | None = None) -> User:
    user = User(company_id=company_id, role_id=role_id, supplier_id=supplier_id, full_name=name, email=email.lower(),
                password_hash=hash_password(password))
    db.add(user)
    db.flush()
    return user


def authenticate(db: Session, email: str, password: str) -> User:
    """Commits the failure counter itself, because the error rolls the request back."""
    now = datetime.now(UTC)
    wrong = ApiError(401, "invalid_credentials", "Email or password is wrong.")
    user = db.scalar(select(User).where(func.lower(User.email) == email.lower()).with_for_update(of=User))
    ok = verify_password(password, user.password_hash if user else None)
    if user is None:
        raise wrong
    if user.locked_until and user.locked_until > now:
        raise ApiError(429, "account_locked", "Too many failed attempts. Try again later.",
                       {"Retry-After": str(int((user.locked_until - now).total_seconds()) + 1)})
    if not ok:
        user.failed_logins += 1
        if user.failed_logins >= settings.max_failed_logins:
            user.failed_logins, user.locked_until = 0, now + timedelta(minutes=settings.lockout_minutes)
        db.commit()
        raise wrong
    if not user.is_active:
        raise ApiError(403, "account_disabled", "This account is disabled. Ask your administrator.")
    user.failed_logins, user.locked_until, user.last_login_at = 0, None, now
    return user


def issue_refresh(db: Session, user_id: int, family: str | None = None) -> str:
    token = new_refresh_token()
    db.add(RefreshToken(user_id=user_id, family=family or secrets.token_hex(16), token_hash=token_digest(token),
                        expires_at=datetime.now(UTC) + timedelta(days=settings.refresh_token_days)))
    return token


def rotate_refresh(db: Session, token: str) -> tuple[User, str]:
    """Each refresh token works once. Reuse means a copy was stolen, so the whole login is ended."""
    now = datetime.now(UTC)
    bad = ApiError(401, "session_expired", "Please sign in again.")
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_digest(token)).with_for_update())
    if row is None or row.revoked_at or row.expires_at <= now:
        raise bad
    if row.used_at and now - row.used_at > timedelta(seconds=RACE_SECONDS):
        db.execute(update(RefreshToken).where(RefreshToken.family == row.family).values(revoked_at=now))
        db.commit()
        raise bad
    user = db.get(User, row.user_id)
    if not user.is_active:
        raise bad
    row.used_at = row.used_at or now
    return user, issue_refresh(db, user.id, row.family)


def end_session(db: Session, token: str) -> None:
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_digest(token)))
    if row:
        db.execute(update(RefreshToken).where(RefreshToken.family == row.family).values(revoked_at=datetime.now(UTC)))


def end_all_sessions(db: Session, user: User) -> None:
    user.token_version += 1
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
               .values(revoked_at=datetime.now(UTC)))


def ensure_an_owner_remains(db: Session, user: User) -> None:
    """Call before demoting or disabling `user`. Locks the company so two owners cannot remove each other at once."""
    db.execute(select(Company.id).where(Company.id == user.company_id).with_for_update())
    others = db.scalar(select(func.count()).select_from(User).join(Role, Role.id == User.role_id).where(
        User.company_id == user.company_id, User.id != user.id, User.is_active, Role.name == OWNER))
    if user.role.name == OWNER and not others:
        raise ApiError(409, "last_owner", "The company needs at least one active owner.")
