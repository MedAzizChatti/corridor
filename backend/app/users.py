"""Create a user who logs in with a password: uv run python -m app.users NAME --role manager"""

import argparse
import asyncio
import getpass

from sqlalchemy.dialects.postgresql import insert

from app.auth import hash_password
from app.db import SessionLocal, engine
from app.models import User

MIN_LENGTH = 12


async def save_user(username: str, role: str, password: str) -> None:
    """Create the user, or change their role and password."""
    values = {"role": role, "password_hash": hash_password(password)}
    async with SessionLocal() as session:
        await session.execute(
            insert(User)
            .values(username=username, **values)
            .on_conflict_do_update(index_elements=[User.username], set_=values)
        )
        await session.commit()
    await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.users")
    parser.add_argument("username")
    parser.add_argument("--role", choices=["dispatcher", "manager"], required=True)
    args = parser.parse_args()
    password = getpass.getpass("Password: ")  # not an argument: those stay in the shell history
    if len(password) < MIN_LENGTH:
        parser.error(f"the password needs at least {MIN_LENGTH} characters")
    if password != getpass.getpass("Again: "):
        parser.error("the two passwords are different")
    asyncio.run(save_user(args.username, args.role, password))
    print(f"{args.username} can log in as a {args.role}.")


if __name__ == "__main__":
    main()
