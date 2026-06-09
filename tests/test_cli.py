from __future__ import annotations

import sys
from pathlib import Path

import pytest

import narwhals as nw

from tablescope._cli import load_source


def _column_names(source) -> list[str]:
    frame = nw.from_native(source, eager_only=False)
    if isinstance(frame, nw.LazyFrame):
        return list(frame.collect_schema().names())
    return list(frame.schema.names())


def _collect_rows(source) -> list[dict]:
    frame = nw.from_native(source, eager_only=False)
    if isinstance(frame, nw.LazyFrame):
        frame = frame.collect()
    return frame.to_arrow().to_pylist()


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


def test_load_source_reads_tsv_with_pyarrow(
    tsv_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Setting a module's sys.modules entry to None makes `import polars`
    # raise ImportError, exercising the pyarrow fallback path.
    monkeypatch.setitem(sys.modules, "polars", None)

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
