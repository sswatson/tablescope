from __future__ import annotations

from pathlib import Path

import pytest

import narwhals as nw

from tablescope._cli import (
    DATABRICKS_PROFILE_ENV,
    DATABRICKS_QUERY_ENV,
    DATABRICKS_TABLE_ENV,
    SOURCE_ENV,
    _parse_source,
    load_databricks_source,
    load_source,
    resolve_source,
)


def _column_names(source) -> list[str]:
    frame = nw.from_native(source, eager_only=False)
    if isinstance(frame, nw.LazyFrame):
        return list(frame.collect_schema().names())
    return list(frame.schema.names())


def _collect_rows(source) -> list[dict]:
    frame = nw.from_native(source, eager_only=False)
    if isinstance(frame, nw.LazyFrame):
        frame = frame.collect()
    return frame.rows(named=True)


@pytest.fixture
def tsv_file(tmp_path: Path) -> Path:
    path = tmp_path / "data.tsv"
    path.write_text("a\tb\n1\tx\n2\ty\n")
    return path


@pytest.fixture
def csv_file(tmp_path: Path) -> Path:
    path = tmp_path / "data.csv"
    path.write_text("a,b\n1,x\n2,y\n")
    return path


def test_load_source_reads_tsv_with_polars(tsv_file: Path) -> None:
    source = load_source(str(tsv_file))

    assert _column_names(source) == ["a", "b"]
    assert _collect_rows(source) == [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]


def test_load_source_reads_csv(csv_file: Path) -> None:
    source = load_source(str(csv_file))

    assert _column_names(source) == ["a", "b"]
    assert _collect_rows(source) == [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]


def test_load_source_rejects_unknown_extension(tmp_path: Path) -> None:
    path = tmp_path / "data.xyz"
    path.write_text("nope")

    with pytest.raises(ValueError, match="Unsupported file type"):
        load_source(str(path))


def test_load_source_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_source(str(tmp_path / "missing.parquet"))


def test_parse_source_extracts_databricks_profile() -> None:
    assert _parse_source("databricks:dev") == "dev"
    # 'databricks' alone selects the default profile (empty name).
    assert _parse_source("databricks") == ""


def test_parse_source_rejects_unknown_backend() -> None:
    with pytest.raises(ValueError, match="Unsupported source backend"):
        _parse_source("snowflake:dev")


def test_resolve_source_reads_file_from_env(csv_file: Path) -> None:
    source = resolve_source({SOURCE_ENV: str(csv_file)})

    assert _column_names(source) == ["a", "b"]


def test_resolve_source_dispatches_to_databricks(monkeypatch) -> None:
    captured = {}

    def fake_loader(*, profile, table, query):
        captured.update(profile=profile, table=table, query=query)
        return "spark-frame"

    monkeypatch.setattr("tablescope._cli.load_databricks_source", fake_loader)

    result = resolve_source(
        {
            DATABRICKS_PROFILE_ENV: "dev",
            DATABRICKS_TABLE_ENV: "catalog.schema.table",
        }
    )

    assert result == "spark-frame"
    assert captured == {
        "profile": "dev",
        "table": "catalog.schema.table",
        "query": None,
    }


def test_resolve_source_passes_query_without_profile(monkeypatch) -> None:
    captured = {}

    def fake_loader(*, profile, table, query):
        captured.update(profile=profile, table=table, query=query)
        return "spark-frame"

    monkeypatch.setattr("tablescope._cli.load_databricks_source", fake_loader)

    resolve_source({DATABRICKS_QUERY_ENV: "SELECT 1"})

    # No profile env -> default profile (None), query path, no table.
    assert captured == {"profile": None, "table": None, "query": "SELECT 1"}


def test_load_databricks_source_requires_exactly_one_of_table_query() -> None:
    with pytest.raises(ValueError, match="exactly one of table"):
        load_databricks_source(profile="dev")
    with pytest.raises(ValueError, match="exactly one of table"):
        load_databricks_source(profile="dev", table="t", query="SELECT 1")


def test_bind_socket_counts_upward_when_port_taken() -> None:
    import socket

    from tablescope._cli import _bind_socket

    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        taken = blocker.getsockname()[1]

        bound = _bind_socket("127.0.0.1", taken)
        try:
            assert bound.getsockname()[1] == taken + 1
        finally:
            bound.close()
    finally:
        blocker.close()


def test_bind_socket_returns_requested_port_when_free() -> None:
    import socket

    from tablescope._cli import _bind_socket

    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    free_port = probe.getsockname()[1]
    probe.close()

    bound = _bind_socket("127.0.0.1", free_port)
    try:
        assert bound.getsockname()[1] == free_port
    finally:
        bound.close()
