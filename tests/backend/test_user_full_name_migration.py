"""Tests for the additive nullable user full-name migration."""

from sqlalchemy import create_engine, inspect, text

from scripts.migrate_user_full_name import upgrade


def test_migration_adds_nullable_column_idempotently_and_preserves_legacy_rows():
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE TABLE users ("
                    "id VARCHAR(32) PRIMARY KEY, email VARCHAR(320) NOT NULL, "
                    "role VARCHAR(20) NOT NULL)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO users (id, email, role) VALUES "
                    "('legacy-student', 'student@example.test', 'student'), "
                    "('legacy-teacher', 'teacher@example.test', 'teacher')"
                )
            )

            assert upgrade(connection) is True
            assert upgrade(connection) is False
            columns = {column["name"]: column for column in inspect(connection).get_columns("users")}
            rows = connection.execute(
                text("SELECT id, email, role, full_name FROM users ORDER BY id")
            ).all()

        assert columns["full_name"]["nullable"] is True
        assert [(row.id, row.email, row.role, row.full_name) for row in rows] == [
            ("legacy-student", "student@example.test", "student", None),
            ("legacy-teacher", "teacher@example.test", "teacher", None),
        ]
    finally:
        engine.dispose()
