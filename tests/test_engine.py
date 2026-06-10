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


def test_rows_serialize_non_finite_floats_to_strings() -> None:
    import json

    frame = pl.DataFrame(
        {"x": [1.0, float("nan"), float("inf"), float("-inf"), None]}
    ).lazy()
    engine = TableEngine(frame)

    rows = engine.fetch_rows(offset=0, limit=10)["rows"]

    assert [row["x"] for row in rows] == [1.0, "NaN", "Infinity", "-Infinity", None]
    # The payload must be strict JSON; json.dumps(allow_nan=False) enforces it.
    json.dumps(rows, allow_nan=False)


def test_describe_column_serializes_non_finite_stats() -> None:
    import json

    frame = pl.DataFrame({"x": [float("nan"), float("nan")]}).lazy()
    engine = TableEngine(frame)

    result = engine.describe_column("x")

    json.dumps(result, allow_nan=False)


def test_slice_native_fallback_preserves_transformed_frame() -> None:
    engine = make_engine()

    class HeadOnlyFrame:
        """Backend frame exposing neither slice nor limit, only head."""

        def __init__(self) -> None:
            self.head_args: list[int] = []

        def head(self, n: int):
            self.head_args.append(n)
            return ("head-result", n)

    native = HeadOnlyFrame()
    result = engine._slice_native(native, offset=0, limit=3)

    # The fallback must page the frame it was given (which carries any
    # filters/sort), not the engine's original unfiltered frame.
    assert result == ("head-result", 3)
    assert native.head_args == [3]


def test_slice_native_fallback_rejects_nonzero_offset() -> None:
    import pytest

    engine = make_engine()

    class HeadOnlyFrame:
        def head(self, n: int):
            return ("head-result", n)

    with pytest.raises(NotImplementedError):
        engine._slice_native(HeadOnlyFrame(), offset=2, limit=3)


def test_filtered_total_rows_is_cached_across_page_fetches() -> None:
    engine = make_engine()
    filters = [FilterSpec(column="group", operator="eq", value="a")]

    count_queries = 0
    original = engine._frame_total_rows

    def counting_frame_total_rows(frame):
        nonlocal count_queries
        count_queries += 1
        return original(frame)

    engine._frame_total_rows = counting_frame_total_rows  # type: ignore[method-assign]

    first = engine.fetch_rows(offset=0, limit=2, filters=filters)
    second = engine.fetch_rows(offset=2, limit=2, filters=filters)

    assert first["total_rows"] == 3
    assert second["total_rows"] == 3
    assert count_queries == 1


def test_fetch_rows_pages_eager_frames() -> None:
    # Cover both the eager DataFrame and lazy LazyFrame source paths.
    frame = pl.DataFrame({"id": [0, 1, 2, 3, 4, 5]})
    for source in (frame, frame.lazy()):
        engine = TableEngine(source, page_size=2)

        result = engine.fetch_rows(offset=2, limit=2)

        assert result["offset"] == 2
        assert [row["id"] for row in result["rows"]] == [2, 3]

        sorted_result = engine.fetch_rows(
            offset=0,
            limit=3,
            sort=[SortSpec(column="id", direction="desc")],
        )
        assert [row["id"] for row in sorted_result["rows"]] == [5, 4, 3]


def test_fetch_rows_applies_boolean_filters() -> None:
    import pytest

    frame = pl.DataFrame(
        {"id": [0, 1, 2, 3], "flag": [True, False, True, False]}
    ).lazy()
    engine = TableEngine(frame)

    result = engine.fetch_rows(
        offset=0,
        limit=10,
        filters=[FilterSpec(column="flag", operator="eq", value="true")],
    )
    assert [row["id"] for row in result["rows"]] == [0, 2]

    result = engine.fetch_rows(
        offset=0,
        limit=10,
        filters=[FilterSpec(column="flag", operator="neq", value="True")],
    )
    assert [row["id"] for row in result["rows"]] == [1, 3]

    with pytest.raises(ValueError, match="boolean value"):
        engine.fetch_rows(
            offset=0,
            limit=10,
            filters=[FilterSpec(column="flag", operator="eq", value="maybe")],
        )
