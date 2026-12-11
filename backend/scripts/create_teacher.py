"""Provision a teacher account from the local command line."""

from getpass import getpass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.security import hash_password
from app.database.session import SessionLocal
from app.models.entities import User


def main() -> int:
    email = input("Teacher email: ").strip().lower()
    if not email:
        print("Email is required.")
        return 1

    password = getpass("Password: ")
    if not password:
        print("Password is required.")
        return 1

    db = SessionLocal()
    try:
        existing_user = db.scalar(select(User).where(User.email == email))
        if existing_user is not None:
            print("An account with this email already exists. No changes were made.")
            return 1

        db.add(User(email=email, password_hash=hash_password(password), role="teacher"))
        try:
            db.commit()
        except IntegrityError:
            # Protect against another process creating the same email after our check.
            db.rollback()
            print("An account with this email already exists. No changes were made.")
            return 1

        print("Teacher account created.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
