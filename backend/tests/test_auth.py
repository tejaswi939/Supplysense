from datetime import UTC, datetime, timedelta

import jwt
import pytest
from conftest import PASSWORD
from sqlalchemy import select, update

from app.core.config import settings
from app.models import RefreshToken, User

A = "/api/v1/auth"
COOKIE = "supplysense_refresh"


def login(client, password=PASSWORD, email="owner@acme.example"):
    return client.post(f"{A}/login", json={"email": email, "password": password})


def code(r):
    return r.json()["error"]["code"]


def test_register_then_me(client, register):
    me = client.get(f"{A}/me", headers=register()).json()
    assert me["company"]["name"] == "Acme" and me["role"]["name"] == "Owner" and me["company"]["data_class"] == "actual"
    assert "users:manage" in me["permissions"] and "password_hash" not in me


def test_password_is_hashed_and_cookie_is_protected(client, register, db):
    register()
    stored = db.scalar(select(User.password_hash))
    assert stored.startswith("$argon2id$") and PASSWORD not in stored
    c = login(client).headers["set-cookie"].lower()
    assert "httponly" in c and "secure" in c and "samesite=strict" in c


def test_email_is_unique_in_any_case(client, register):
    register()
    r = client.post(f"{A}/register", json={"company_name": "B", "full_name": "B", "email": "OWNER@acme.example",
                                           "password": PASSWORD})
    assert (r.status_code, code(r)) == (409, "duplicate")
    assert login(client, email="Owner@Acme.example").status_code == 200


@pytest.mark.parametrize("password", ["short", "aaaaaaaaaaaaaaaa", "x" * 129])
def test_weak_password_is_refused_without_echoing_it(client, password):
    r = client.post(f"{A}/register", json={"company_name": "B", "full_name": "B", "email": "b@b.example", "password": password})
    assert r.status_code == 422 and "password" in r.json()["error"]["fields"] and password not in r.text


def test_wrong_password_and_unknown_email_look_the_same(client, register):
    register()
    a, b = login(client, "wrong password!"), login(client, email="nobody@acme.example")
    assert (a.status_code, code(a), a.json()["error"]["message"]) == (b.status_code, code(b), b.json()["error"]["message"])


def test_lockout_after_repeated_failures(client, register, db):
    register()
    for _ in range(settings.max_failed_logins):
        assert login(client, "wrong password!").status_code == 401
    r = login(client)
    assert (r.status_code, code(r)) == (429, "account_locked") and int(r.headers["retry-after"]) > 0
    db.execute(update(User).values(locked_until=datetime.now(UTC) - timedelta(seconds=1)))
    assert login(client).status_code == 200


def test_bad_tokens(client, register):
    good = register()["Authorization"].split()[1]
    claims = jwt.decode(good, options={"verify_signature": False})
    secret = settings.jwt_secret.get_secret_value()
    expired = jwt.encode({**claims, "exp": 1}, secret, "HS256")
    forged = jwt.encode(claims, "x" * 40, "HS256")
    unsigned = jwt.encode(claims, None, "none")
    for t in ("junk", expired, forged, unsigned):
        assert client.get(f"{A}/me", headers={"Authorization": f"Bearer {t}"}).status_code == 401
    assert client.get(f"{A}/me").status_code == 401


def test_refresh_rotates_and_reuse_ends_the_login(client, register, db):
    register()
    first = client.cookies[COOKIE]
    assert client.post(f"{A}/refresh").status_code == 200
    second = client.cookies[COOKIE]
    assert first != second
    db.execute(update(RefreshToken).where(RefreshToken.used_at.is_not(None)).values(
        used_at=datetime.now(UTC) - timedelta(minutes=1)))
    for token in (first, second):                       # the thief's copy, then the real one: both are dead
        client.cookies.clear()
        r = client.post(f"{A}/refresh", headers={"Cookie": f"{COOKIE}={token}"})
        assert (r.status_code, code(r)) == (401, "session_expired")


def test_logout_ends_the_session(client, register):
    register()
    token = client.cookies[COOKIE]
    assert client.post(f"{A}/logout").status_code == 204
    client.cookies.clear()
    assert client.post(f"{A}/refresh", headers={"Cookie": f"{COOKIE}={token}"}).status_code == 401


def test_password_change_ends_other_sessions(client, register):
    old = register()
    body = {"current_password": PASSWORD, "new_password": "another long secret"}
    assert client.post(f"{A}/password", headers=old, json=body | {"current_password": "nope"}).status_code == 400
    new = client.post(f"{A}/password", headers=old, json=body).json()["access_token"]
    assert client.get(f"{A}/me", headers=old).status_code == 401
    assert client.get(f"{A}/me", headers={"Authorization": f"Bearer {new}"}).status_code == 200
    assert login(client).status_code == 401 and login(client, "another long secret").status_code == 200
