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


def test_slice_native_handles_spark_style_offset_limit() -> None:
    # Spark (and databricks-connect) expose limit(n) with no offset, plus a
    # separate offset(n). The engine must compose them rather than fail; this
    # mirrors that native API exactly.
    class FakeSpark:
        def __init__(self, data: list[int], start: int = 0) -> None:
            self._data = data
            self._start = start

        def offset(self, n: int) -> "FakeSpark":
            return FakeSpark(self._data, self._start + n)

        def limit(self, n: int, *args, **kwargs) -> list[int]:
            if args or kwargs:  # real Spark limit rejects an offset argument
                raise TypeError("limit() takes one positional argument")
            return self._data[self._start : self._start + n]

    engine = make_engine()
    native = FakeSpark(list(range(100)))

    assert engine._slice_native(native, offset=0, limit=3) == [0, 1, 2]
    assert engine._slice_native(native, offset=20, limit=3) == [20, 21, 22]
    assert engine._slice_native(native, offset=98, limit=10) == [98, 99]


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


def test_histogram_bins_numeric_column() -> None:
    engine = make_engine()

    result = engine.histogram("value", bin_count=4)

    assert result["column"] == "value"
    assert result["bin_count"] == 4
    assert result["is_temporal"] is False
    bins = result["bins"]
    assert len(bins) == 4
    # Every bin carries an explicit left/right span and a count; nulls are
    # excluded, so the counts sum to the non-null rows (5 of the 6 values).
    assert all({"left", "right", "count"} <= b.keys() for b in bins)
    # Numeric bins have no edge labels (those are temporal-only).
    assert all("left_label" not in b for b in bins)
    assert sum(b["count"] for b in bins) == 5
    # Bins tile the value range: each left edge meets the previous right edge,
    # and the first left edge is the column minimum (2).
    assert bins[0]["left"] == 2
    assert all(bins[i]["left"] == bins[i - 1]["right"] for i in range(1, len(bins)))
    assert bins[-1]["right"] == 10


def test_histogram_bins_temporal_column() -> None:
    engine = make_engine()

    result = engine.histogram("day", bin_count=3)

    assert result["is_temporal"] is True
    bins = result["bins"]
    assert len(bins) == 3
    assert sum(b["count"] for b in bins) == 6
    # Temporal bins carry ISO-string edge labels; geometry edges stay numeric.
    assert all(isinstance(b["left_label"], str) for b in bins)
    assert all(isinstance(b["left"], (int, float)) for b in bins)
    # The first left label is the column minimum date.
    assert bins[0]["left_label"] == "2024-01-01"
    # Labels tile contiguously like the numeric edges.
    assert all(
        bins[i]["left_label"] == bins[i - 1]["right_label"] for i in range(1, len(bins))
    )


def test_histogram_honors_filters() -> None:
    engine = make_engine()

    result = engine.histogram(
        "value",
        bin_count=3,
        filters=[FilterSpec(column="group", operator="eq", value="a")],
    )

    # group "a" rows are ids 0,2,4 with values 10, None, 8 -> two non-null.
    assert sum(b["count"] for b in result["bins"]) == 2


def test_histogram_rejects_non_numeric_non_temporal_column() -> None:
    import pytest

    engine = make_engine()

    with pytest.raises(TypeError, match="not numeric or temporal"):
        engine.histogram("group")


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


def test_add_column_derives_from_expression() -> None:
    engine = make_engine()

    payload = engine.add_column("doubled", 'nw.col("id") * 2')

    assert payload["name"] == "doubled"
    assert payload["is_numeric"] is True
    assert "doubled" in engine.columns

    rows = engine.fetch_rows(offset=0, limit=10)["rows"]
    assert [row["doubled"] for row in rows] == [0, 2, 4, 6, 8, 10]


def test_add_column_supports_filters_and_stats_on_new_column() -> None:
    engine = make_engine()
    engine.add_column("doubled", 'nw.col("id") * 2')

    result = engine.fetch_rows(
        offset=0,
        limit=10,
        filters=[FilterSpec(column="doubled", operator="gte", value="6")],
    )
    assert [row["id"] for row in result["rows"]] == [3, 4, 5]
    assert result["total_rows"] == 3

    assert engine.describe_column("doubled")["stats"]["max"] == 10


def test_add_column_accepts_bare_literal() -> None:
    engine = make_engine()

    engine.add_column("constant", "42")

    rows = engine.fetch_rows(offset=0, limit=10)["rows"]
    assert all(row["constant"] == 42 for row in rows)


def test_add_column_rejects_duplicate_and_empty_names() -> None:
    import pytest

    engine = make_engine()

    with pytest.raises(ValueError, match="already exists"):
        engine.add_column("id", 'nw.col("id")')

    with pytest.raises(ValueError, match="must not be empty"):
        engine.add_column("   ", 'nw.col("id")')


def test_add_column_wraps_eval_errors() -> None:
    import pytest

    engine = make_engine()

    # An undefined name is a clean evaluation error.
    with pytest.raises(ValueError, match="Could not evaluate expression"):
        engine.add_column("bad", "nonexistent_func()")


def test_add_column_accepts_col_pl_and_shortcut_namespaces() -> None:
    engine = make_engine()

    # Bare `col`, the `pl` alias, and `nw` all resolve to the same expression
    # API on any backend (the source here is polars, so `pl` is real polars).
    engine.add_column("via_col", 'col("id") + 1')
    engine.add_column("via_pl", 'pl.col("id") + 1')
    engine.add_column("via_nw", 'nw.col("id") + 1')

    rows = engine.fetch_rows(offset=0, limit=10)["rows"]
    for row in rows:
        assert row["via_col"] == row["id"] + 1
        assert row["via_pl"] == row["id"] + 1
        assert row["via_nw"] == row["id"] + 1


def test_add_column_uses_real_polars_on_polars_source() -> None:
    # cum_sum over the whole column is a polars expression; on a polars source
    # the `pl` namespace is genuine polars, so it must evaluate correctly.
    engine = make_engine()

    engine.add_column("running", 'pl.col("id").cum_sum()')

    running = [row["running"] for row in engine.fetch_rows(offset=0, limit=10)["rows"]]
    assert running == [0, 1, 3, 6, 10, 15]


def test_add_column_allows_multiline_method_chains() -> None:
    # The expression is paren-wrapped, so a chain split across lines parses as
    # one expression (implicit line continuation).
    engine = make_engine()

    engine.add_column(
        "running",
        'pl.col("id")\n.cum_sum()\n.cast(pl.Int64)',
    )

    running = [row["running"] for row in engine.fetch_rows(offset=0, limit=10)["rows"]]
    assert running == [0, 1, 3, 6, 10, 15]


def test_add_column_rejects_blank_expression() -> None:
    import pytest

    engine = make_engine()

    with pytest.raises(ValueError, match="must not be empty"):
        engine.add_column("blank", "  \n  ")


def test_add_column_failure_does_not_poison_the_frame() -> None:
    import pytest

    engine = make_engine()

    # A bad column reference resolves lazily, so the failure surfaces while the
    # candidate schema is resolved. The engine must stay on the previous good
    # frame: both the original columns and a subsequent corrected expression
    # must work, with no stale reference to the bad column.
    with pytest.raises(ValueError, match="Could not apply expression"):
        engine.add_column("neg", '-1 * nw.col("valeu")')

    assert "neg" not in engine.columns
    # The original frame is still queryable (would raise if poisoned).
    assert [row["id"] for row in engine.fetch_rows(offset=0, limit=10)["rows"]] == [
        0,
        1,
        2,
        3,
        4,
        5,
    ]

    # The corrected expression now succeeds.
    engine.add_column("neg", '-1 * nw.col("value")')
    rows = engine.fetch_rows(offset=0, limit=10)["rows"]
    assert rows[0]["neg"] == -10


def test_update_column_replaces_expression_and_dependents() -> None:
    engine = make_engine()
    engine.add_column("doubled", 'nw.col("id") * 2')
    engine.add_column("plus_one", 'nw.col("doubled") + 1')

    engine.update_column("doubled", 'nw.col("id") * 10')

    rows = engine.fetch_rows(offset=0, limit=10)["rows"]
    # The dependent column recomputes from the new expression via replay.
    assert [(row["doubled"], row["plus_one"]) for row in rows][:3] == [
        (0, 1),
        (10, 11),
        (20, 21),
    ]
    assert engine.derived_columns == [
        {"name": "doubled", "expr": 'nw.col("id") * 10'},
        {"name": "plus_one", "expr": 'nw.col("doubled") + 1'},
    ]


def test_update_column_bad_expression_keeps_previous_state() -> None:
    import pytest

    engine = make_engine()
    engine.add_column("doubled", 'nw.col("id") * 2')

    with pytest.raises(ValueError, match="Could not apply expression"):
        engine.update_column("doubled", 'nw.col("typo")')

    rows = engine.fetch_rows(offset=0, limit=10)["rows"]
    assert rows[1]["doubled"] == 2
    assert engine.derived_columns == [{"name": "doubled", "expr": 'nw.col("id") * 2'}]


def test_remove_column_drops_derived_column() -> None:
    engine = make_engine()
    engine.add_column("doubled", 'nw.col("id") * 2')

    engine.remove_column("doubled")

    assert "doubled" not in engine.columns
    assert engine.derived_columns == []


def test_remove_column_blocked_by_dependent() -> None:
    import pytest

    engine = make_engine()
    engine.add_column("doubled", 'nw.col("id") * 2')
    engine.add_column("plus_one", 'nw.col("doubled") + 1')

    with pytest.raises(ValueError, match="depend on it"):
        engine.remove_column("doubled")

    # Both columns survive the failed removal.
    assert "doubled" in engine.columns
    assert "plus_one" in engine.columns


def test_update_and_remove_reject_non_derived_columns() -> None:
    import pytest

    engine = make_engine()

    with pytest.raises(ValueError, match="not a derived column"):
        engine.update_column("id", 'nw.col("id")')
    with pytest.raises(ValueError, match="not a derived column"):
        engine.remove_column("id")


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


def test_fetch_rows_truncates_oversized_string_cells() -> None:
    big = "x" * 5000
    frame = pl.DataFrame({"id": [0, 1], "blob": [big, "small"]}).lazy()
    engine = TableEngine(frame, max_cell_bytes=1024)

    rows = engine.fetch_rows(offset=0, limit=10)["rows"]

    marker = rows[0]["blob"]
    assert marker["__tablescope_truncated__"] is True
    assert marker["kind"] == "str"
    assert marker["size"] == 5000
    assert marker["preview"] == "x" * 256
    # A small value in the same column is untouched.
    assert rows[1]["blob"] == "small"


def test_fetch_rows_truncates_oversized_bytes_cells() -> None:
    big = b"\x00" * 5000
    frame = pl.DataFrame({"id": [0], "blob": [big]}).lazy()
    engine = TableEngine(frame, max_cell_bytes=1024)

    marker = engine.fetch_rows(offset=0, limit=10)["rows"][0]["blob"]

    assert marker["__tablescope_truncated__"] is True
    assert marker["kind"] == "bytes"
    # size is the original byte count, not the doubled hex length.
    assert marker["size"] == 5000


def test_fetch_rows_truncates_oversized_list_cells() -> None:
    frame = pl.DataFrame({"id": [0], "vec": [list(range(5000))]}).lazy()
    engine = TableEngine(frame, max_cell_bytes=1024)

    marker = engine.fetch_rows(offset=0, limit=10)["rows"][0]["vec"]

    assert marker["__tablescope_truncated__"] is True
    assert marker["kind"] == "list"
    assert marker["size"] == 5000


def test_truncation_disabled_when_max_cell_bytes_zero() -> None:
    big = "x" * 5000
    frame = pl.DataFrame({"id": [0], "blob": [big]}).lazy()
    engine = TableEngine(frame, max_cell_bytes=0)

    assert engine.fetch_rows(offset=0, limit=10)["rows"][0]["blob"] == big


def test_fetch_cell_returns_full_untruncated_value() -> None:
    big = "x" * 5000
    frame = pl.DataFrame({"id": [0, 1], "blob": [big, "small"]}).lazy()
    engine = TableEngine(frame, max_cell_bytes=1024)

    result = engine.fetch_cell(offset=0, column="blob")

    assert result["column"] == "blob"
    assert result["offset"] == 0
    assert result["value"] == big


def test_fetch_cell_honors_sort_context() -> None:
    frame = pl.DataFrame({"id": [2, 0, 1], "label": ["c", "a", "b"]}).lazy()
    engine = TableEngine(frame)

    # Sorted by id ascending, row at offset 0 is id=0 / label "a".
    result = engine.fetch_cell(
        offset=0, column="label", sort=[SortSpec(column="id", direction="asc")]
    )
    assert result["value"] == "a"


def test_fetch_cell_rejects_unknown_column() -> None:
    import pytest

    engine = make_engine()
    with pytest.raises(KeyError):
        engine.fetch_cell(offset=0, column="nonexistent")
