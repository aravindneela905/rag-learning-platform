"""Add nullable enrollment soft-removal metadata to the SQLite database.

Back up the configured database before running this migration explicitly.
"""

from sqlalchemy import Connection, inspect, text


TABLE_NAME = "enrollments"
COLUMN_NAME = "removed_at"


def upgrade(connection: Connection) -> bool:
    """Add the nullable column if missing; return whether the schema changed."""
    if connection.dialect.name != "sqlite":
        raise RuntimeError("This migration is intended for the SQLite database")

    inspector = inspect(connection)
    if TABLE_NAME not in inspector.get_table_names():
        raise RuntimeError("The enrollments table does not exist; no migration was applied")
    if COLUMN_NAME in {column["name"] for column in inspector.get_columns(TABLE_NAME)}:
        return False

    connection.execute(text("ALTER TABLE enrollments ADD COLUMN removed_at DATETIME"))
    return True


def main() -> None:
    from app.database.session import engine

    with engine.begin() as connection:
        changed = upgrade(connection)
    print("Added nullable enrollments.removed_at column." if changed else "Migration already applied.")


if __name__ == "__main__":
    main()
