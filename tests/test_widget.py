from __future__ import annotations

from typing import Any

import polars as pl

from tablescope.widget import TableScopeWidget


def _capture(widget: TableScopeWidget) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []
    widget.send = lambda payload, *args, **kwargs: sent.append(payload)  # type: ignore[method-assign]
    return sent


def test_histogram_message_returns_bins() -> None:
    widget = TableScopeWidget(pl.DataFrame({"a": [1, 2, 3, 4, 5, 6]}), page_size=10)
    sent = _capture(widget)

    widget._handle_frontend_message(
        widget,
        {
            "type": "histogram",
            "request_id": 3,
            "payload": {"column": "a", "bin_count": 3},
        },
        None,
    )

    response = sent[-1]
    assert response["ok"] is True
    assert response["payload"]["column"] == "a"
    assert len(response["payload"]["bins"]) == 3
    assert sum(b["count"] for b in response["payload"]["bins"]) == 6


def test_add_column_message_refreshes_initial_payload() -> None:
    widget = TableScopeWidget(pl.DataFrame({"a": [1, 2, 3]}), page_size=10)
    sent = _capture(widget)

    widget._handle_frontend_message(
        widget,
        {
            "type": "add_column",
            "request_id": 7,
            "payload": {"name": "b", "expr": 'nw.col("a") + 10'},
        },
        None,
    )

    response = sent[-1]
    assert response["ok"] is True
    assert response["request_id"] == 7
    assert response["payload"]["column"]["name"] == "b"
    # The synced payload must reflect the new column so a re-render sees it.
    assert [column["name"] for column in widget.initial_payload["columns"]] == ["a", "b"]


def _add(widget: TableScopeWidget, name: str, expr: str, request_id: int) -> dict[str, Any]:
    sent: list[dict[str, Any]] = []
    widget.send = lambda payload, *args, **kwargs: sent.append(payload)  # type: ignore[method-assign]
    widget._handle_frontend_message(
        widget,
        {"type": "add_column", "request_id": request_id, "payload": {"name": name, "expr": expr}},
        None,
    )
    return sent[-1]


def test_update_column_message_refreshes_payload() -> None:
    widget = TableScopeWidget(pl.DataFrame({"a": [1, 2, 3]}), page_size=10)
    _add(widget, "b", 'nw.col("a") + 1', 1)
    sent = _capture(widget)

    widget._handle_frontend_message(
        widget,
        {
            "type": "update_column",
            "request_id": 2,
            "payload": {"name": "b", "expr": 'nw.col("a") + 100'},
        },
        None,
    )

    response = sent[-1]
    assert response["ok"] is True
    assert response["payload"]["column"]["expr"] == 'nw.col("a") + 100'
    columns = {c["name"]: c for c in widget.initial_payload["columns"]}
    assert columns["b"]["is_derived"] is True
    assert columns["b"]["expr"] == 'nw.col("a") + 100'


def test_remove_column_message_refreshes_payload() -> None:
    widget = TableScopeWidget(pl.DataFrame({"a": [1, 2, 3]}), page_size=10)
    _add(widget, "b", 'nw.col("a") + 1', 1)
    sent = _capture(widget)

    widget._handle_frontend_message(
        widget,
        {"type": "remove_column", "request_id": 2, "payload": {"name": "b"}},
        None,
    )

    response = sent[-1]
    assert response["ok"] is True
    assert response["payload"] == {"removed": "b"}
    assert [c["name"] for c in widget.initial_payload["columns"]] == ["a"]


def test_stop_server_message_acks_and_requests_shutdown() -> None:
    import time

    from tablescope import _server_control

    class FakeServer:
        def __init__(self) -> None:
            self.should_exit = False

    server = FakeServer()
    _server_control.register_server(server)
    try:
        widget = TableScopeWidget(pl.DataFrame({"a": [1, 2, 3]}), page_size=10)
        sent = _capture(widget)

        widget._handle_frontend_message(
            widget,
            {"type": "stop_server", "request_id": 9, "payload": {}},
            None,
        )

        # The handler acks immediately so the frontend can show its stopped
        # state before the connection drops.
        response = sent[-1]
        assert response["ok"] is True
        assert response["request_id"] == 9
        assert response["payload"] == {"stopped": True}

        # Shutdown is deferred on a short timer; wait for the flag uvicorn reads.
        for _ in range(100):
            if server.should_exit:
                break
            time.sleep(0.02)
        assert server.should_exit is True
    finally:
        _server_control.register_server(None)  # type: ignore[arg-type]


def test_request_shutdown_without_server_is_noop() -> None:
    from tablescope import _server_control

    _server_control.register_server(None)  # type: ignore[arg-type]
    assert _server_control.request_shutdown() is False


def test_add_column_message_reports_errors() -> None:
    widget = TableScopeWidget(pl.DataFrame({"a": [1, 2, 3]}), page_size=10)
    sent = _capture(widget)

    widget._handle_frontend_message(
        widget,
        {
            "type": "add_column",
            "request_id": 8,
            "payload": {"name": "a", "expr": 'nw.col("a")'},
        },
        None,
    )

    response = sent[-1]
    assert response["ok"] is False
    assert "already exists" in response["error"]
    # A failed add must not mutate the synced schema.
    assert [column["name"] for column in widget.initial_payload["columns"]] == ["a"]
