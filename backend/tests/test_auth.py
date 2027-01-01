"""Who may do what. Each rule is tried from the outside, over HTTP or as the model (ADR 0014)."""

import re
import time
from collections.abc import AsyncIterator
from typing import Any

import jwt
import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import _key, hash_password, make_token, read_token, verify_password
from app.db import get_db
from app.main import app
from app.models import User
from app.routers.auth import COOKIE
from app.settings import get_settings
from tests.factories import log_in

PASSWORD = "correct horse battery"


@pytest.fixture
async def api(client: AsyncClient, db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    app.dependency_overrides[get_db] = lambda: db_session
    db_session.add(User(username="maya", role="manager", password_hash=hash_password(PASSWORD)))
    await db_session.commit()
    yield client


def every_route() -> list[tuple[str, str]]:
    # From the OpenAPI document: FastAPI no longer lists included routes in `app.routes`.
    return sorted(
        (method.upper(), re.sub(r"{\w+}", "1", path))
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    )


# --- Every endpoint


def test_the_route_list_is_not_empty() -> None:
    """Otherwise the two tests below would pass without checking anything."""
    assert ("POST", "/api/proposals/1/approve") in every_route()
    assert len(every_route()) >= 12


@pytest.mark.parametrize(("method", "path"), every_route())
async def test_everything_else_needs_a_login(api: AsyncClient, method: str, path: str) -> None:
    if path == "/api/health" or path.startswith("/api/auth/"):
        return
    assert (await api.request(method, path, json={})).status_code == 401


@pytest.mark.parametrize("path", [p for m, p in every_route() if m != "GET"])
async def test_another_website_cannot_post(api: AsyncClient, path: str) -> None:
    await log_in(api)
    del api.headers["X-Corridor-CSRF"]  # the browser would send the cookie, but not this
    assert (await api.post(path, json={})).status_code == 403


# --- Login


async def test_login_and_logout(api: AsyncClient) -> None:
    assert (await api.get("/api/auth/session")).json()["user"] is None
    form = {"username": "maya", "password": PASSWORD}
    response = await api.post("/api/auth/login", json=form)
    assert response.json()["user"] == {"username": "maya", "role": "manager"}
    cookie = response.headers["set-cookie"].lower()
    assert all(flag in cookie for flag in ("httponly", "secure", "samesite=lax"))
    assert (await api.get("/api/auth/session")).json()["user"]["username"] == "maya"

    await api.post("/api/auth/logout")
    assert (await api.get("/api/auth/session")).json()["user"] is None


async def test_the_same_answer_for_a_wrong_password_and_an_unknown_user(api: AsyncClient) -> None:
    await log_in(api, "manager")  # demo users have no password, so none can be right
    await api.post("/api/auth/logout")
    for username in ("maya", "nobody", "demo-manager"):
        form = {"username": username, "password": "wrong"}
        response = await api.post("/api/auth/login", json=form)
        assert (response.status_code, response.json()["detail"]) == (
            401,
            "Wrong username or password.",
        )


async def test_demo_login_can_be_off(api: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "demo_login", False)
    assert (await api.post("/api/auth/demo", json={"role": "manager"})).status_code == 404
    assert (await api.get("/api/auth/session")).json()["demo_login"] is False


async def test_demo_login_never_opens_a_real_account(
    api: AsyncClient, db_session: AsyncSession
) -> None:
    await db_session.execute(delete(User).where(User.username == "demo-manager"))
    db_session.add(User(username="demo-manager", role="manager", password_hash="a$b"))
    await db_session.commit()
    assert (await api.post("/api/auth/demo", json={"role": "manager"})).status_code == 409


def test_passwords_are_salted_and_checked() -> None:
    first, second = hash_password(PASSWORD), hash_password(PASSWORD)
    assert first != second and PASSWORD not in first
    assert verify_password(PASSWORD, first)
    assert not verify_password("wrong", first) and not verify_password(PASSWORD, None)


# --- Tokens


def forged(claims: dict[str, Any], key: str, algorithm: str = "HS256") -> str:
    return jwt.encode(claims, key, algorithm=algorithm)


def test_only_our_own_fresh_tokens_are_accepted() -> None:
    later = int(time.time()) + 60
    assert read_token(make_token(7)) == 7
    for bad in (
        "garbage",
        forged({"sub": "7", "exp": later}, "another key that is long enough, really"),
        forged({"sub": "7", "exp": later - 120}, _key()),  # expired
        forged({"sub": "7"}, _key()),  # never expires
        forged({"sub": "x", "exp": later}, _key()),
        forged({"sub": "7", "exp": later}, "", "none"),  # "I do not need a signature"
    ):
        assert read_token(bad) is None


async def test_a_lost_role_counts_at_once(api: AsyncClient, db_session: AsyncSession) -> None:
    await log_in(api, "manager")
    user = update(User).where(User.username == "demo-manager")
    await db_session.execute(user.values(role="dispatcher"))
    await db_session.commit()
    session = await api.get("/api/auth/session")
    assert session.json()["user"]["role"] == "dispatcher"  # the cookie is still the old one


async def test_a_deleted_user_is_logged_out(api: AsyncClient, db_session: AsyncSession) -> None:
    await log_in(api)
    assert api.cookies.get(COOKIE)
    await db_session.execute(delete(User).where(User.username == "demo-manager"))
    await db_session.commit()
    assert (await api.get("/api/sim")).status_code == 401
    assert await db_session.scalar(select(User.id).where(User.username == "demo-manager")) is None
