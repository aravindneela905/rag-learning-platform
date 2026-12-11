"""Apply the additive quiz source-document provenance migration.

This script is intentionally not called by application startup. Back up the
configured SQLite database before running it explicitly.
"""

from sqlalchemy import Connection, inspect, text


TABLE_NAME = "quizzes"
COLUMN_NAME = "source_document_ids"


def upgrade(connection: Connection) -> bool:
    """Add the nullable provenance column if missing; return whether changed."""
    if connection.dialect.name != "sqlite":
        raise RuntimeError("This migration is intended for the SQLite database")

    inspector = inspect(connection)
    if TABLE_NAME not in inspector.get_table_names():
        raise RuntimeError("The quizzes table does not exist; no migration was applied")
    if COLUMN_NAME in {column["name"] for column in inspector.get_columns(TABLE_NAME)}:
        return False

    connection.execute(text("ALTER TABLE quizzes ADD COLUMN source_document_ids JSON"))
    return True


def main() -> None:
    from app.database.session import engine

    with engine.begin() as connection:
        changed = upgrade(connection)
    print("Added nullable quiz source-document provenance column." if changed else "Migration already applied.")


if __name__ == "__main__":
    main()
