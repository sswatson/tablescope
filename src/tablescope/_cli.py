from __future__ import annotations

import argparse
import os
import socket
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

# Maps a --format value to the file suffix load_source already understands.
# stdin has no extension to dispatch on, so we spill it to a temp file with the
# suffix the named format implies and let the existing readers take over.
STDIN_FORMAT_SUFFIXES = {
    "parquet": ".parquet",
    "csv": ".csv",
    "tsv": ".tsv",
    "arrow": ".arrow",
    "feather": ".feather",
    "ipc": ".ipc",
    "json": ".json",
    "ndjson": ".ndjson",
    "jsonl": ".jsonl",
}

# Environment variable the generated notebook reads to locate the data file.
SOURCE_ENV = "TABLESCOPE_SOURCE"
PAGE_SIZE_ENV = "TABLESCOPE_PAGE_SIZE"

# A self-contained marimo notebook. It is served in read-only ("run") mode, so
# the code is never shown; it only loads the file named by TABLESCOPE_SOURCE and
# hands it to tablescope.view. We keep the body tiny and defer all real work to
# the library so the notebook stays a thin shell.
NOTEBOOK_TEMPLATE = '''import marimo

# width="full" so the table uses the whole window instead of marimo's narrow
# default reading column.
app = marimo.App(width="full")


@app.cell
def _():
    import os

    import tablescope
    from tablescope._cli import load_source

    source = load_source(os.environ["{source_env}"])
    page_size = int(os.environ.get("{page_size_env}", "100"))
    tablescope.view(source, page_size=page_size)
    return


if __name__ == "__main__":
    app.run()
'''


def load_source(path_str: str):
    """Load a file into a polars frame that narwhals can normalize.

    Uses polars `scan_*` for lazy pushdown where the format supports it. The
    reader is chosen by the file extension.
    """
    path = Path(path_str)
    if not path.exists():
        raise FileNotFoundError(f"No such file: {path}")

    suffix = path.suffix.lower()
    import polars as pl

    if suffix == ".parquet":
        return pl.scan_parquet(path)

    if suffix in {".csv", ".tsv"}:
        separator = "\t" if suffix == ".tsv" else ","
        return pl.scan_csv(path, separator=separator)

    if suffix in {".arrow", ".feather", ".ipc"}:
        return pl.read_ipc(path)

    if suffix in {".json", ".ndjson", ".jsonl"}:
        if suffix == ".json":
            return pl.read_json(path)
        return pl.scan_ndjson(path)

    raise ValueError(
        f"Unsupported file type {suffix!r}. Supported: .parquet, .csv, .tsv, "
        ".arrow/.feather/.ipc, .json/.ndjson/.jsonl."
    )


def _spill_stdin(fmt: str, dest_dir: Path) -> Path:
    """Read piped stdin into a temp file named by the chosen format.

    stdin is read as raw bytes (parquet/arrow are binary), so the file lands
    byte-identical and load_source can open it by extension just like a path
    the user passed directly.
    """
    suffix = STDIN_FORMAT_SUFFIXES.get(fmt)
    if suffix is None:
        supported = ", ".join(sorted(STDIN_FORMAT_SUFFIXES))
        raise ValueError(f"Unsupported stdin format {fmt!r}. Supported: {supported}.")

    if sys.stdin is None or sys.stdin.isatty():
        raise ValueError(
            "Reading from '-' but stdin is a terminal; pipe data in, e.g. "
            "`... | tablescope -`."
        )

    data = sys.stdin.buffer.read()
    if not data:
        raise ValueError("Reading from '-' but stdin was empty.")

    dest = dest_dir / f"stdin{suffix}"
    dest.write_bytes(data)
    return dest


def _bind_socket(host: str, requested: int) -> socket.socket:
    """Bind `requested`, counting upward from it until a port is free.

    The bound socket is handed to uvicorn directly, avoiding the race where
    a probed port is released and grabbed by another process before the
    server binds it. Requesting port 0 yields an OS-assigned port.
    """
    last_error: OSError | None = None
    end = min(requested + 100, 65536)
    for port in range(requested, end):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError as exc:
            sock.close()
            last_error = exc
            continue
        sock.set_inheritable(True)
        return sock
    msg = f"No free port found in range {requested}-{end - 1}."
    raise OSError(msg) from last_error


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="tablescope",
        description=(
            "Serve an interactive table viewer for a data file in your browser."
        ),
    )
    parser.add_argument(
        "file",
        help=(
            "Path to a data file (.parquet, .csv, .tsv, .arrow, .json, ...), "
            "or '-' to read piped data from stdin (see --format)."
        ),
    )
    parser.add_argument(
        "--format",
        default="parquet",
        choices=sorted(STDIN_FORMAT_SUFFIXES),
        help=(
            "Format of data piped to stdin when file is '-' (default: parquet). "
            "Ignored when reading a real file, which dispatches on extension."
        ),
    )
    parser.add_argument(
        "-p",
        "--port",
        type=int,
        default=6767,
        help="Port to serve on (default: 6767; counts upward if taken).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host/interface to bind (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--page-size",
        type=int,
        default=100,
        help="Rows fetched per page (default: 100).",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not open a browser automatically (use over SSH).",
    )
    args = parser.parse_args()

    # The notebook runs in a separate marimo/uvicorn process and reopens the
    # source by path, so it can't see our stdin. Spill piped data to a temp file
    # up front and treat it exactly like a file the user named.
    notebook_dir = Path(tempfile.mkdtemp(prefix="tablescope-"))

    if args.file == "-":
        try:
            source_path = _spill_stdin(args.format, notebook_dir)
        except Exception as exc:  # noqa: BLE001 - surface any read error cleanly
            parser.error(str(exc))
    else:
        source_path = Path(args.file)
        if not source_path.exists():
            parser.error(f"No such file: {source_path}")

    # Fail fast on unreadable files / unsupported types before starting a server.
    try:
        load_source(str(source_path))
    except Exception as exc:  # noqa: BLE001 - surface any reader error cleanly
        parser.error(str(exc))

    import uvicorn
    from marimo import create_asgi_app

    notebook_path = notebook_dir / "app.py"
    notebook_path.write_text(
        NOTEBOOK_TEMPLATE.format(
            source_env=SOURCE_ENV,
            page_size_env=PAGE_SIZE_ENV,
        )
    )

    os.environ[SOURCE_ENV] = str(source_path.resolve())
    os.environ[PAGE_SIZE_ENV] = str(args.page_size)

    host = args.host
    sock = _bind_socket(host, args.port)
    port = sock.getsockname()[1]

    builder = create_asgi_app(quiet=True).with_app(path="", root=str(notebook_path))
    asgi_app = builder.build()

    display_host = "localhost" if host in {"127.0.0.1", "0.0.0.0"} else host
    url = f"http://{display_host}:{port}"

    # Flush immediately: when piped over SSH (no TTY) stdout is block-buffered,
    # and the URL is the whole point of the message, so it must not wait for exit.
    print(f"tablescope: serving {source_path} at {url}", flush=True)
    print("Press Ctrl+C to stop.", flush=True)

    if not args.no_open:
        def _open_when_ready() -> None:
            for _ in range(100):
                try:
                    with socket.create_connection((host, port), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.1)
            webbrowser.open(url)

        threading.Thread(target=_open_when_ready, daemon=True).start()

    config = uvicorn.Config(asgi_app, host=host, port=port, log_level="warning")
    server = uvicorn.Server(config)
    try:
        server.run(sockets=[sock])
    except KeyboardInterrupt:
        pass
