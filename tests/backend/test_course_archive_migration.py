"""Tests for the additive, explicitly-run course archive migration."""

import pytest
from sqlalchemy import create_engine, inspect, text

from scripts.migrate_course_archived_at import upgrade


def test_migration_adds_nullable_column_idempotently_and_preserves_courses():
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE TABLE courses ("
                    "id VARCHAR(32) PRIMARY KEY, title VARCHAR(200) NOT NULL, "
                    "description TEXT, teacher_id VARCHAR(32) NOT NULL, created_at DATETIME NOT NULL)"
                )
            )
            expected = [
                ("course-one", "Python Basics", "Intro to Python", "teacher-one", "2026-01-01 10:00:00"),
                ("course-two", "Data Systems", None, "teacher-two", "2026-02-02 11:30:00"),
            ]
            connection.execute(
                text(
                    "INSERT INTO courses (id, title, description, teacher_id, created_at) "
                    "VALUES (:id, :title, :description, :teacher_id, :created_at)"
                ),
                [
                    dict(zip(("id", "title", "description", "teacher_id", "created_at"), row))
                    for row in expected
                ],
            )

            assert upgrade(connection) is True
            assert upgrade(connection) is False
            columns = {column["name"]: column for column in inspect(connection).get_columns("courses")}
            rows = connection.execute(
                text(
                    "SELECT id, title, description, teacher_id, created_at, archived_at "
                    "FROM courses ORDER BY id"
                )
            ).all()

        assert columns["archived_at"]["nullable"] is True
        assert [tuple(row[:5]) for row in rows] == sorted(expected)
        assert all(row.archived_at is None for row in rows)
    finally:
        engine.dispose()


def test_migration_rejects_non_sqlite_database():
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE courses (id TEXT PRIMARY KEY)"))
            connection.dialect.name = "postgresql"
            with pytest.raises(RuntimeError, match="SQLite"):
                upgrade(connection)
    finally:
        engine.dispose()


def test_migration_rejects_missing_courses_table():
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            with pytest.raises(RuntimeError, match="courses table does not exist"):
                upgrade(connection)
    finally:
        engine.dispose()
