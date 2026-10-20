from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

import duckdb
import pytest

from tablescope._cli import (
    MAX_CELL_BYTES_ENV,
    NOTEBOOK_TEMPLATE,
    PAGE_SIZE_ENV,
    SOURCE_ENV,
    load_source,
    resolve_source,
)
from tablescope._database import DatabaseSource
from tablescope.engine import FilterSpec, SortSpec, TableEngine


@pytest.fixture(params=["sqlite", "duckdb"])
def database(request, tmp_path):
    path = tmp_path / f"data.{request.param}"
    connect = sqlite3.connect if request.param == "sqlite" else duckdb.connect
    connection = connect(str(path))
    connection.execute('CREATE TABLE "a table" (id INTEGER, label VARCHAR)')
    connection.execute("INSERT INTO \"a table\" VALUES (3, 'three'), (1, 'one'), (2, 'two')")
    connection.execute('CREATE TABLE "b""table" (other INTEGER)')
    connection.execute('INSERT INTO "b""table" VALUES (42)')
    connection.execute('CREATE VIEW "c view" AS SELECT * FROM "a table"')
    connection.commit()
    connection.close()
    return path


def test_database_catalog_and_table_queries(database):
    source = load_source(str(database))
    try:
        assert isinstance(source, DatabaseSource)
        assert len(source.tables) == 3
        engine = TableEngine(source.open_table(source.tables[0]), page_size=1)
        assert engine.total_rows == 3
        page = engine.fetch_rows(
            offset=1,
            sort=[SortSpec("id")],
            filters=[FilterSpec("id", "gt", 1)],
        )
        assert page["total_rows"] == 2
        assert page["rows"][0]["label"] == "three"
        assert TableEngine(source.open_table(source.tables[1])).columns == ["other"]
        assert TableEngine(source.open_table(source.tables[2])).total_rows == 3
        with pytest.raises(ValueError, match="Unknown database table"):
            source.open_table('a table; DROP TABLE "a table"')
    finally:
        source.close()


def test_database_opened_read_only(database):
    source = DatabaseSource(database)
    try:
        if source.is_sqlite:
            connection = source._sqlite_connection()
            try:
                with pytest.raises(sqlite3.OperationalError, match="readonly"):
                    connection.execute("CREATE TABLE forbidden (id INTEGER)")
            finally:
                connection.close()
        else:
            with pytest.raises(duckdb.InvalidInputException, match="read-only"):
                source._connection.execute("CREATE TABLE forbidden (id INTEGER)")
    finally:
        source.close()


def test_db_extension_detects_engine(database):
    renamed = database.with_suffix(".db")
    database.rename(renamed)
    source = resolve_source({SOURCE_ENV: str(renamed)})
    try:
        assert len(source.tables) == 3
        assert source.is_sqlite == (database.suffix == ".sqlite")
    finally:
        source.close()


@pytest.mark.parametrize("suffix", ["sqlite", "duckdb"])
def test_empty_database_error(tmp_path, suffix):
    path = tmp_path / f"empty.{suffix}"
    connection = (sqlite3.connect if suffix == "sqlite" else duckdb.connect)(str(path))
    # Ensure SQLite writes a header even though there are no user tables.
    connection.execute("CREATE TABLE gone (id INTEGER)")
    connection.execute("DROP TABLE gone")
    connection.commit()
    connection.close()
    with pytest.raises(ValueError, match="no tables or views"):
        load_source(str(path))


def test_notebook_table_selector_switches_viewer(database, tmp_path, monkeypatch):
    notebook = tmp_path / "app.py"
    notebook.write_text(NOTEBOOK_TEMPLATE.format(
        page_size_env=PAGE_SIZE_ENV, max_cell_bytes_env=MAX_CELL_BYTES_ENV,
    ))
    monkeypatch.setenv(SOURCE_ENV, str(database))
    import tablescope
    captured = []
    monkeypatch.setattr(tablescope, "view", lambda source, **kwargs: captured.append(TableEngine(source)))
    spec = importlib.util.spec_from_file_location("database_notebook", notebook)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _, definitions = module.app.run()
    selector = definitions["table_selector"]
    assert list(selector.options) == definitions["source"].tables
    assert captured[-1].columns == ["id", "label"]
    selector._update([definitions["source"].tables[1]])
    # app.run can supply updated definitions to dependent cells.
    module.app.run(defs={key: definitions[key] for key in (
        "DatabaseSource", "mo", "os", "source", "tablescope", "resolve_source", "table_selector",
    )})
    assert captured[-1].columns == ["other"]
    definitions["source"].close()


def test_duckdb_distinguishes_schemas(tmp_path):
    path = tmp_path / "schemas.duckdb"
    with duckdb.connect(str(path)) as connection:
        connection.execute('CREATE SCHEMA "other.schema"')
        connection.execute("CREATE TABLE main.items AS SELECT 1 AS id")
        connection.execute('CREATE TABLE "other.schema".items AS SELECT 2 AS id')
    source = DatabaseSource(path)
    try:
        assert len(source.tables) == 2
        values = [
            TableEngine(source.open_table(name)).fetch_rows(offset=0)["rows"][0]["id"]
            for name in source.tables
        ]
        assert values == [1, 2]
    finally:
        source.close()


def test_notebook_plain_file_has_no_selector(tmp_path, monkeypatch):
    csv = tmp_path / "data.csv"
    csv.write_text("id\n1\n")
    notebook = tmp_path / "plain_app.py"
    notebook.write_text(NOTEBOOK_TEMPLATE.format(
        page_size_env=PAGE_SIZE_ENV, max_cell_bytes_env=MAX_CELL_BYTES_ENV,
    ))
    monkeypatch.setenv(SOURCE_ENV, str(csv))
    spec = importlib.util.spec_from_file_location("plain_notebook", notebook)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _, definitions = module.app.run()
    assert definitions["table_selector"] is None
