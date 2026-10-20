from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import duckdb
import polars as pl

DATABASE_SUFFIXES = {".sqlite", ".sqlite3", ".db", ".duckdb", ".ddb"}


def _quote_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class DatabaseSource:
    """A read-only database catalog; rows are read only after choosing a table."""

    def __init__(self, path: Path) -> None:
        self.path = path.resolve()
        # .db is used by both engines. SQLite's header is unambiguous; use it
        # rather than assuming every .db file is SQLite.
        with self.path.open("rb") as file:
            header = file.read(16)
        self.is_sqlite = (
            path.suffix.lower() in {".sqlite", ".sqlite3"}
            or header == b"SQLite format 3\x00"
            or (not header and path.suffix.lower() == ".db")
        )
        self._connection: duckdb.DuckDBPyConnection | None = None
        if self.is_sqlite:
            with closing(self._sqlite_connection()) as connection:
                names = connection.execute(
                    "SELECT name FROM sqlite_schema "
                    "WHERE type IN ('table', 'view') "
                    "AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name"
                ).fetchall()
            self._tables = {name: _quote_identifier(name) for (name,) in names}
        else:
            connection = duckdb.connect(str(self.path), read_only=True)
            try:
                names = connection.execute(
                    "SELECT table_catalog, table_schema, table_name "
                    "FROM information_schema.tables "
                    "ORDER BY table_catalog, table_schema, table_name"
                ).fetchall()
                # Quote each component in the label too: names containing dots
                # must remain distinguishable from qualified names.
                self._tables = {
                    ".".join(_quote_identifier(part) for part in parts):
                    ".".join(_quote_identifier(part) for part in parts)
                    for parts in names
                }
            except Exception:
                connection.close()
                raise
            self._connection = connection
        if not self._tables:
            self.close()
            raise ValueError(f"Database contains no tables or views: {path}")

    @property
    def tables(self) -> list[str]:
        return list(self._tables)

    def _sqlite_connection(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)

    def open_table(self, name: str):
        if name not in self._tables:
            raise ValueError(f"Unknown database table {name!r}.")
        query = f"SELECT * FROM {self._tables[name]}"
        if self.is_sqlite:
            with closing(self._sqlite_connection()) as connection:
                return pl.read_database(query, connection, infer_schema_length=None)
        if self._connection is None:
            raise ValueError("Database connection is closed.")
        return self._connection.sql(query)

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None
