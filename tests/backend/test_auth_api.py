"""Registration and login compatibility tests for student profiles."""

from collections.abc import Generator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from app.api.routes.auth import router as auth_router
from app.core.security import hash_password
from app.database.session import get_db
from app.models.entities import User, new_id


@pytest.fixture
def auth_client(db_factory) -> Generator[TestClient, None, None]:
    app = FastAPI()
    app.include_router(auth_router, prefix="/api/v1")

    def override_get_db():
        with db_factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client


def test_register_student_with_trimmed_full_name(auth_client, db_factory):
    response = auth_client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "  Ada Lovelace  ",
            "email": "ADA@example.com",
            "password": "synthetic-registration-password",
        },
    )

    assert response.status_code == 201
    assert response.json()["full_name"] == "Ada Lovelace"
    assert response.json()["email"] == "ada@example.com"
    assert "password" not in response.json()
    assert "password_hash" not in response.json()
    with db_factory() as db:
        user = db.scalar(select(User).where(User.email == "ada@example.com"))
        assert user.full_name == "Ada Lovelace"


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "missing-name@example.test", "password": "synthetic-password"},
        {"full_name": "   \t  ", "email": "blank-name@example.test", "password": "synthetic-password"},
        {"full_name": "A", "email": "short-name@example.test", "password": "synthetic-password"},
        {"full_name": "N" * 201, "email": "long-name@example.test", "password": "synthetic-password"},
    ],
)
def test_registration_rejects_missing_blank_or_out_of_range_names(auth_client, payload):
    assert auth_client.post("/api/v1/auth/register", json=payload).status_code == 422


def test_existing_account_without_full_name_can_still_log_in(auth_client, db_factory):
    email = "legacy-student@example.com"
    password = "synthetic-existing-account-password"
    with db_factory() as db:
        db.add(
            User(
                id=new_id(),
                full_name=None,
                email=email,
                password_hash=hash_password(password),
                role="student",
            )
        )
        db.commit()

    login = auth_client.post(
        "/api/v1/auth/login",
        data={"username": email.upper(), "password": password},
    )

    assert login.status_code == 200
    profile = auth_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {login.json()['access_token']}"},
    )
    assert profile.status_code == 200
    assert profile.json()["full_name"] is None
    assert profile.json()["email"] == email
