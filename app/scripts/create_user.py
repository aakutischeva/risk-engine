"""Interactively create a Risk Engine user."""

import asyncio
import getpass
import re
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.security import hash_password
from app.infra.database.connection import AsyncSessionFactory
from app.infra.database.models import UserRecord


async def main():
    print("=== Risk Engine: Create User ===")

    username = input("Username: ").strip().lower()

    if not re.fullmatch(r"[a-z0-9._-]{3,64}", username):
        raise SystemExit("Invalid username (3-64 characters).")

    role = input("Role (admin/analyst/user): ").strip().lower()

    if role not in ("admin", "analyst", "user"):
        raise SystemExit("Role must be admin, analyst or user.")

    payer_key = None

    if role == "user":
        payer_key = input("Payer key: ").strip()
        if not payer_key or len(payer_key) > 256:
            raise SystemExit("A valid payer key is required.")

    password = getpass.getpass("Password: ")
    confirm = getpass.getpass("Confirm password: ")

    if password != confirm:
        raise SystemExit("Passwords do not match.")

    if len(password) < 12:
        raise SystemExit("Password must contain at least 12 characters.")

    async with AsyncSessionFactory() as session:
        existing = await session.scalar(
            select(UserRecord).where(
                UserRecord.username == username
            )
        )

        if existing:
            raise SystemExit("Username already exists.")

        user = UserRecord(
            user_id=str(uuid4()),
            username=username,
            password_hash=hash_password(password),
            payer_key=payer_key,
            role=role,
            is_active=True,
        )

        session.add(user)

        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise SystemExit(
                "Username or payer key already exists."
            )

    print(f"User '{username}' created with role '{role}'.")


if __name__ == "__main__":
    asyncio.run(main())
