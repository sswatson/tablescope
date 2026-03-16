from __future__ import annotations

from datetime import date

import polars as pl

from tablescope.engine import FilterSpec, SortSpec, TableEngine


def make_engine() -> TableEngine:
    frame = pl.DataFrame(
        {
            "id": [0, 1, 2, 3, 4, 5],
            "group": ["a", "b", "a", "b", "a", "c"],
            "value": [10, 5, None, 2, 8, 8],
            "day": [
                date(2024, 1, 1),
                date(2024, 1, 2),
                date(2024, 1, 3),
                date(2024, 1, 4),
                date(2024, 1, 5),
                date(2024, 1, 6),
            ],
        }
    ).lazy()
    return TableEngine(frame, page_size=2, frequency_limit=5)


def test_fetch_rows_uses_offset_and_limit() -> None:
    engine = make_engine()

    result = engine.fetch_rows(offset=2, limit=2)

    assert result["offset"] == 2
    assert result["limit"] == 2
    assert [row["id"] for row in result["rows"]] == [2, 3]


def test_fetch_rows_applies_sort_pushdown() -> None:
    engine = make_engine()

    result = engine.fetch_rows(
        offset=0,
        limit=3,
        sort=[SortSpec(column="value", direction="desc")],
    )

    assert [row["id"] for row in result["rows"]] == [0, 4, 5]


def test_jump_to_fraction_returns_middle_page() -> None:
    engine = make_engine()

    result = engine.jump_to_fraction(0.5, limit=2)

    assert result["offset"] == 2
    assert [row["id"] for row in result["rows"]] == [2, 3]


def test_describe_column_reports_basic_stats() -> None:
    engine = make_engine()

    result = engine.describe_column("value")

    assert result["column"] == "value"
    assert result["stats"]["row_count"] == 6
    assert result["stats"]["null_count"] == 1
    assert result["stats"]["max"] == 10


def test_value_counts_groups_rows() -> None:
    engine = make_engine()

    result = engine.value_counts("group")

    assert result["column"] == "group"
    assert result["values"][0]["group"] == "a"
    assert result["values"][0]["count"] == 3


def test_fetch_rows_applies_numeric_filters() -> None:
    engine = make_engine()

    result = engine.fetch_rows(
        offset=0,
        limit=10,
        filters=[FilterSpec(column="value", operator="gte", value="8")],
    )

    assert [row["id"] for row in result["rows"]] == [0, 4, 5]


def test_fetch_rows_applies_string_filters() -> None:
    engine = make_engine()

    result = engine.fetch_rows(
        offset=0,
        limit=10,
        filters=[FilterSpec(column="group", operator="contains", value="b")],
    )

    assert [row["id"] for row in result["rows"]] == [1, 3]


def test_fetch_rows_applies_date_filters() -> None:
    engine = make_engine()

    result = engine.fetch_rows(
        offset=0,
        limit=10,
        filters=[
            FilterSpec(
                column="day",
                operator="between",
                value="2024-01-02",
                value_to="2024-01-04",
            )
        ],
    )

    assert [row["id"] for row in result["rows"]] == [1, 2, 3]
