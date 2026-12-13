"""Add nullable course archive metadata to the configured SQLite database.

Back up the configured database before running this migration explicitly.
"""

from sqlalchemy import Connection, inspect, text


TABLE_NAME = "courses"
COLUMN_NAME = "archived_at"


def upgrade(connection: Connection) -> bool:
    """Add the nullable column if missing; return whether the schema changed."""
    if connection.dialect.name != "sqlite":
        raise RuntimeError("This migration is intended for the SQLite database")

    inspector = inspect(connection)
    if TABLE_NAME not in inspector.get_table_names():
        raise RuntimeError("The courses table does not exist; no migration was applied")
    if COLUMN_NAME in {column["name"] for column in inspector.get_columns(TABLE_NAME)}:
        return False

    connection.execute(text("ALTER TABLE courses ADD COLUMN archived_at DATETIME"))
    return True


def main() -> None:
    from app.database.session import engine

    with engine.begin() as connection:
        changed = upgrade(connection)
    print("Added nullable courses.archived_at column." if changed else "Migration already applied.")


if __name__ == "__main__":
    main()
