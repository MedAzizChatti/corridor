"""Who is asking, and what they may do (ADR 0014, 0017). No HTTP here."""

import hashlib
import hmac
import logging
import secrets
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

import jwt

from app.settings import get_settings

log = logging.getLogger(__name__)

Role = Literal["dispatcher", "manager"]
RANK = {"dispatcher": 1, "manager": 2}  # a manager may do all that a dispatcher may do

SESSION_S = 12 * 3600
SCRYPT = {"n": 2**15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}


@dataclass(frozen=True)
class Actor:
    """The person behind a request or a run."""

    username: str
    role: str

    def may_act_as(self, required: Role) -> bool:
        return RANK.get(self.role, 0) >= RANK[required]


# --- Passwords. scrypt is slow and needs memory on purpose: guessing becomes expensive.


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, **SCRYPT).hex()}"


@lru_cache
def _nobody() -> str:
    return hash_password(secrets.token_urlsafe())


def verify_password(password: str, stored: str | None) -> bool:
    """Blocking: call it in a thread. An unknown user costs the same time as a known one."""
    salt, expected = (stored or _nobody()).split("$")
    found = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **SCRYPT).hex()
    return hmac.compare_digest(found, expected) and stored is not None


# --- The session token. It only says who you are: the role is read from the database each
#     time, so a changed role counts at once.


@lru_cache
def _key() -> str:
    secret = get_settings().jwt_secret
    if not secret:
        log.warning("JWT_SECRET is not set: everybody is logged out when the server restarts")
        secret = secrets.token_urlsafe(32)
    return secret


def make_token(user_id: int) -> str:
    # Real time, not the SimClock: a login session belongs to our world, not to the simulated one.
    expires = int(time.time()) + SESSION_S
    return jwt.encode({"sub": str(user_id), "exp": expires}, _key(), algorithm="HS256")


def read_token(token: str) -> int | None:
    try:
        # The algorithm is fixed here. Trusting the one in the token is a classic hole.
        claims = jwt.decode(
            token, _key(), algorithms=["HS256"], options={"require": ["sub", "exp"]}
        )
        return int(claims["sub"])
    except (jwt.InvalidTokenError, ValueError):
        return None
