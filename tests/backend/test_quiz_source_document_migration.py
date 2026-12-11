"""Tests for the additive, explicitly-run quiz provenance migration."""

from sqlalchemy import create_engine, inspect, text

from scripts.migrate_quiz_source_document_ids import upgrade


def test_migration_adds_nullable_column_without_rewriting_legacy_rows():
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(
                text("CREATE TABLE quizzes (id VARCHAR(32) PRIMARY KEY, title TEXT NOT NULL)")
            )
            connection.execute(
                text("INSERT INTO quizzes (id, title) VALUES ('legacy', 'Legacy quiz')")
            )

            assert upgrade(connection) is True
            assert upgrade(connection) is False
            columns = {column["name"]: column for column in inspect(connection).get_columns("quizzes")}
            foreign_keys = inspect(connection).get_foreign_keys("quizzes")
            legacy_value = connection.execute(
                text("SELECT source_document_ids FROM quizzes WHERE id = 'legacy'")
            ).scalar_one()

        assert columns["source_document_ids"]["nullable"] is True
        assert legacy_value is None
        assert foreign_keys == []
    finally:
        engine.dispose()
