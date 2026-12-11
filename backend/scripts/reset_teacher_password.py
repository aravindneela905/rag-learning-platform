"""Reset an existing teacher's password from the local command line."""

from getpass import getpass

from sqlalchemy import select

from app.core.security import hash_password
from app.database.session import SessionLocal
from app.models.entities import User


def main() -> int:
    email = input("Teacher email: ").strip().lower()
    if not email:
        print("Email is required.")
        return 1

    db = SessionLocal()
    try:
        teacher = db.scalar(select(User).where(User.email == email))
        if teacher is None or teacher.role != "teacher":
            print("No teacher account found for that email. No changes were made.")
            return 1

        new_password = getpass("New password: ")
        password_confirmation = getpass("Confirm new password: ")
        if new_password != password_confirmation:
            print("Passwords do not match. No changes were made.")
            return 1
        if not 8 <= len(new_password) <= 128:
            print("Password must be between 8 and 128 characters. No changes were made.")
            return 1

        teacher.password_hash = hash_password(new_password)
        try:
            db.commit()
        except Exception:
            db.rollback()
            print("Password reset failed. No changes were committed.")
            return 1

        print("Teacher password reset successfully.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
