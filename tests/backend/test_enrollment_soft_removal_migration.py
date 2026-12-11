"""Tests for the additive nullable enrollment soft-removal migration."""

from sqlalchemy import create_engine, inspect, text

from scripts.migrate_enrollment_removed_at import upgrade


def test_migration_adds_nullable_column_idempotently_and_preserves_enrollments():
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE TABLE enrollments ("
                    "id VARCHAR(32) PRIMARY KEY, course_id VARCHAR(32) NOT NULL, "
                    "student_id VARCHAR(32) NOT NULL, created_at DATETIME NOT NULL, "
                    "CONSTRAINT uq_enrollment_course_student UNIQUE (course_id, student_id))"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO enrollments (id, course_id, student_id, created_at) "
                    "VALUES ('enrollment-one', 'course-one', 'student-one', '2026-01-01')"
                )
            )

            assert upgrade(connection) is True
            assert upgrade(connection) is False
            columns = {
                column["name"]: column
                for column in inspect(connection).get_columns("enrollments")
            }
            rows = connection.execute(
                text("SELECT id, course_id, student_id, created_at, removed_at FROM enrollments")
            ).all()
            unique_constraints = inspect(connection).get_unique_constraints("enrollments")

        assert columns["removed_at"]["nullable"] is True
        assert len(rows) == 1
        assert rows[0].removed_at is None
        assert any(
            constraint["column_names"] == ["course_id", "student_id"]
            for constraint in unique_constraints
        )
    finally:
        engine.dispose()
