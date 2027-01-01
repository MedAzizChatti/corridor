"""Login, logout, and the checks that every other endpoint uses."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import SESSION_S, Role, make_token, read_token, verify_password
from app.db import get_db
from app.models import User
from app.settings import get_settings

router = APIRouter(prefix="/auth")

COOKIE = "corridor_session"
Db = Annotated[AsyncSession, Depends(get_db)]
SessionCookie = Annotated[str | None, Cookie(alias=COOKIE)]


async def require_csrf(
    request: Request, x_corridor_csrf: Annotated[str | None, Header()] = None
) -> None:
    """Another website can make the browser send our cookie, but not this header (ADR 0017)."""
    if request.method not in ("GET", "HEAD", "OPTIONS") and x_corridor_csrf != "1":
        raise HTTPException(403, "missing X-Corridor-CSRF header")


async def find_user(db: AsyncSession, cookie: str | None) -> User | None:
    user_id = read_token(cookie) if cookie else None
    user = await db.get(User, user_id) if user_id is not None else None
    await db.commit()  # give the connection back: a live stream can stay open for hours
    return user


async def current_user(db: Db, cookie: SessionCookie = None) -> User:
    user = await find_user(db, cookie)
    if user is None:
        raise HTTPException(401, "please log in")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


async def require_manager(user: CurrentUser) -> User:
    if user.role != "manager":
        raise HTTPException(403, "only a manager can do this")
    return user


Manager = Annotated[User, Depends(require_manager)]


class UserOut(BaseModel):
    username: str
    role: str


class SessionOut(BaseModel):
    user: UserOut | None  # None = nobody is logged in
    demo_login: bool  # whether the page may offer the demo buttons


class Login(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=200)


class DemoLogin(BaseModel):
    role: Role


@router.get("/session")
async def read_session(db: Db, cookie: SessionCookie = None) -> SessionOut:
    user = await find_user(db, cookie)
    return _session(user)


@router.post("/login")
async def login(form: Login, db: Db, response: Response) -> SessionOut:
    user = await db.scalar(select(User).where(User.username == form.username))
    await db.commit()
    stored = user.password_hash if user else None
    if not await asyncio.to_thread(verify_password, form.password, stored) or user is None:
        raise HTTPException(401, "Wrong username or password.")
    return _start(response, user)


@router.post("/demo")
async def demo_login(form: DemoLogin, db: Db, response: Response) -> SessionOut:
    """One click, no password. Only when DEMO_LOGIN is on."""
    if not get_settings().demo_login:
        raise HTTPException(404, "demo login is off")
    username = f"demo-{form.role}"
    await db.execute(
        insert(User).values(username=username, role=form.role).on_conflict_do_nothing()
    )
    await db.commit()
    user = await db.scalar(
        select(User).where(
            User.username == username, User.role == form.role, User.password_hash.is_(None)
        )
    )
    if user is None:  # a real account has this name: never open it without its password
        raise HTTPException(409, "this demo account is not available")
    return _start(response, user)


@router.post("/logout", status_code=204)
async def logout(response: Response) -> None:
    response.delete_cookie(COOKIE, httponly=True, secure=True, samesite="lax")


def _start(response: Response, user: User) -> SessionOut:
    # HttpOnly: scripts cannot read it. Secure: HTTPS only (browsers also accept localhost).
    response.set_cookie(
        COOKIE, make_token(user.id), max_age=SESSION_S, httponly=True, secure=True, samesite="lax"
    )
    return _session(user)


def _session(user: User | None) -> SessionOut:
    return SessionOut(
        user=user and UserOut(username=user.username, role=user.role),
        demo_login=get_settings().demo_login,
    )
