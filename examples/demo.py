import marimo

__generated_with = "0.20.4"
app = marimo.App(width="columns")


@app.cell
def _():
    from datetime import date, datetime, timedelta

    import polars as pl
    import tablescope

    row_count = 2_000
    sectors = ["energy", "tech", "finance", "healthcare", "retail", "industrial"]
    regions = ["na", "emea", "apac", "latam"]
    statuses = ["draft", "active", "paused", "archived"]
    priorities = ["low", "medium", "high", "critical"]
    owners = ["alex", "blair", "casey", "devon", "eli", "fran"]
    tags = ["alpha", "beta", "gamma", "delta", "omega"]

    long_paragraph = (
        "This is intentionally verbose demo content for tablescope. "
        "It is here to stress long-text rendering, row preview scrolling, "
        "and the general ergonomics of browsing records that contain more "
        "than a short label or enum-like value. "
    )
    notes = [
        "".join(
            f"[note {index:04d} section {section}] {long_paragraph}"
            for section in range(18)
        )
        for index in range(row_count)
    ]
    descriptions = [
        "".join(
            f"[description {index:04d} paragraph {paragraph}] "
            "A second oversized field gives the preview mode something closer "
            "to realistic narrative data, with repeated prose, identifiers, "
            "and enough length to require independent scrolling. "
            for paragraph in range(14)
        )
        for index in range(row_count)
    ]

    frame = pl.DataFrame(
        {
            "id": list(range(row_count)),
            "sector": [sectors[index % len(sectors)] for index in range(row_count)],
            "region": [regions[(index // 3) % len(regions)] for index in range(row_count)],
            "status": [statuses[(index // 7) % len(statuses)] for index in range(row_count)],
            "priority": [priorities[(index // 11) % len(priorities)] for index in range(row_count)],
            "owner": [owners[(index // 5) % len(owners)] for index in range(row_count)],
            "tag": [tags[(index * 3) % len(tags)] for index in range(row_count)],
            "price": [round(((index * 17) % 113) + index / 1000, 2) for index in range(row_count)],
            "volume": [(index * 137) % 10_000 for index in range(row_count)],
            "cost": [round(((index * 29) % 157) + index / 850, 2) for index in range(row_count)],
            "margin_pct": [round((((index * 13) % 45) + 5) / 100, 4) for index in range(row_count)],
            "score": [round(((index * 19) % 1000) / 10, 1) for index in range(row_count)],
            "rank": [(index * 23) % 500 for index in range(row_count)],
            "is_active": [index % 9 != 0 for index in range(row_count)],
            "is_flagged": [index % 17 == 0 for index in range(row_count)],
            "created_date": [date(2024, 1, 1) + timedelta(days=index % 365) for index in range(row_count)],
            "event_time": [
                datetime(2024, 1, 1, 8, 0) + timedelta(minutes=index * 17)
                for index in range(row_count)
            ],
            "batch": [f"batch-{(index // 25):03d}" for index in range(row_count)],
            "reference_code": [f"REF-{index:05d}-{(index * 37) % 97:02d}" for index in range(row_count)],
            "city": [f"city-{(index * 5) % 41:02d}" for index in range(row_count)],
            "country": [f"country-{(index * 7) % 19:02d}" for index in range(row_count)],
            "notes": notes,
            "description": descriptions,
        }
    ).lazy()

    viewer = tablescope.view(frame, page_size=120)
    return (viewer,)


@app.cell
def _(viewer):
    viewer
    return


@app.cell
def _():
    return


if __name__ == "__main__":
    app.run()
