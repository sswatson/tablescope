from __future__ import annotations

import argparse
import os
import socket
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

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
    """Load a file into a frame that narwhals can normalize.

    Prefers polars `scan_*` for lazy pushdown when polars is installed; falls
    back to pyarrow (a hard dependency) otherwise. The chosen reader is decided
    by the file extension.
    """
    path = Path(path_str)
    if not path.exists():
        raise FileNotFoundError(f"No such file: {path}")

    suffix = path.suffix.lower()
    try:
        import polars as pl
    except ImportError:
        pl = None

    if suffix == ".parquet":
        if pl is not None:
            return pl.scan_parquet(path)
        import pyarrow.parquet as pq

        return pq.read_table(path)

    if suffix in {".csv", ".tsv"}:
        separator = "\t" if suffix == ".tsv" else ","
        if pl is not None:
            return pl.scan_csv(path, separator=separator)
        import pyarrow.csv as pacsv

        opts = pacsv.ParseOptions(delimiter=separator)
        return pacsv.read_csv(path, parse_options=opts)

    if suffix in {".arrow", ".feather", ".ipc"}:
        if pl is not None:
            return pl.read_ipc(path)
        import pyarrow.feather as feather

        return feather.read_table(path)

    if suffix in {".json", ".ndjson", ".jsonl"}:
        if pl is not None:
            if suffix == ".json":
                return pl.read_json(path)
            return pl.scan_ndjson(path)
        import pyarrow.json as pajson

        return pajson.read_json(path)

    raise ValueError(
        f"Unsupported file type {suffix!r}. Supported: .parquet, .csv, .tsv, "
        ".arrow/.feather/.ipc, .json/.ndjson/.jsonl."
    )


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
        help="Path to a data file (.parquet, .csv, .tsv, .arrow, .json, ...).",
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

    notebook_dir = Path(tempfile.mkdtemp(prefix="tablescope-"))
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
