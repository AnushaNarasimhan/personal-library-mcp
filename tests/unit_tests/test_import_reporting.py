"""Tests for import reporting (fixes 3 and 8).

- Goodreads/StoryGraph: a row whose reading event is dropped (unknown shelf/status,
  unusable date) counts toward `skipped`, not only toward `skip_reasons`.
- Kindle: Kindle's "Added on" date is parsed without depending on the machine's
  locale, and an unparseable one is surfaced as a warning rather than silently
  replaced by the import-time timestamp.
"""

import csv
from pathlib import Path

import pytest

from library_mcp.db import connect
from library_mcp.importers.base import ImportSourceError
from library_mcp.importers.goodreads import GoodreadsImporter
from library_mcp.importers.kindle import KindleImporter, _parse_added_on
from library_mcp.importers.storygraph import StoryGraphImporter


def _write_csv(path: Path, headers: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


_GOODREADS_HEADERS = [
    "Title",
    "Author",
    "ISBN",
    "ISBN13",
    "My Rating",
    "Date Read",
    "Date Added",
    "Exclusive Shelf",
    "My Review",
]
_STORYGRAPH_HEADERS = [
    "Title",
    "Authors",
    "ISBN/UID",
    "Read Status",
    "Star Rating",
    "Last Date Read",
    "Date Added",
]


def test_goodreads_row_with_unknown_shelf_counts_as_skipped(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(
        csv_path,
        _GOODREADS_HEADERS,
        [
            {
                "Title": "Deep Work",
                "Author": "Cal Newport",
                "Exclusive Shelf": "my-custom-shelf",
            }
        ],
    )

    summary = GoodreadsImporter().import_file(csv_path, tmp_path / "library.db")

    assert summary.skipped == 1
    assert any("unknown exclusive shelf" in reason for reason in summary.skip_reasons)
    assert summary.imported == 1  # the book itself still imports


def test_goodreads_row_with_no_usable_date_counts_as_skipped(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(
        csv_path,
        _GOODREADS_HEADERS,
        [
            {
                "Title": "Deep Work",
                "Author": "Cal Newport",
                "Exclusive Shelf": "read",
                "Date Read": "garbage",
                "Date Added": "",
            }
        ],
    )

    summary = GoodreadsImporter().import_file(csv_path, tmp_path / "library.db")

    assert summary.skipped == 1


def test_storygraph_row_with_unknown_status_counts_as_skipped(tmp_path):
    csv_path = tmp_path / "storygraph.csv"
    _write_csv(
        csv_path,
        _STORYGRAPH_HEADERS,
        [
            {
                "Title": "Deep Work",
                "Authors": "Cal Newport",
                "Read Status": "wishlisted",
            }
        ],
    )

    summary = StoryGraphImporter().import_file(csv_path, tmp_path / "library.db")

    assert summary.skipped == 1
    assert summary.imported == 1


def test_storygraph_clean_row_is_not_counted_as_skipped(tmp_path):
    csv_path = tmp_path / "storygraph.csv"
    _write_csv(
        csv_path,
        _STORYGRAPH_HEADERS,
        [
            {
                "Title": "Deep Work",
                "Authors": "Cal Newport",
                "Read Status": "read",
                "Last Date Read": "2024/03/05",
            }
        ],
    )
    db_path = tmp_path / "library.db"

    summary = StoryGraphImporter().import_file(csv_path, db_path)

    assert summary.skipped == 0
    with connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM reading_events").fetchone()[0] == 1


@pytest.mark.parametrize(
    ("meta_line", "expected"),
    [
        (
            "- Your Highlight on page 5 | Added on Tuesday, March 5, 2024 9:07:03 AM",
            "2024-03-05 09:07:03",
        ),
        (
            "- Your Note on page 5 | Added on Sunday, December 1, 2024 12:30:00 PM",
            "2024-12-01 12:30:00",
        ),
        (
            "- Your Highlight | Added on Monday, January 15, 2024 12:05:09 AM",
            "2024-01-15 00:05:09",
        ),
        # The weekday is ignored, so a locale or export that changes it still parses.
        (
            "- Your Highlight | Added on Friday, March 5, 2024 9:07:03 AM",
            "2024-03-05 09:07:03",
        ),
    ],
)
def test_parse_added_on_reads_english_dates_regardless_of_locale(meta_line, expected):
    assert _parse_added_on(meta_line) == expected


@pytest.mark.parametrize(
    "meta_line",
    [
        "- Your Highlight | Added on Tuesday, Marchuary 5, 2024 9:07:03 AM",
        "- Your Highlight | Added on Tuesday, February 30, 2024 9:07:03 AM",
        "- Your Highlight | Added on Tuesday, March 5, 2024 13:07:03 AM",
        "- Your Highlight | Added on yesterday",
    ],
)
def test_parse_added_on_returns_none_for_unrecognized_dates(meta_line):
    assert _parse_added_on(meta_line) is None


def test_kindle_unparseable_added_on_is_reported_as_warning(tmp_path):
    clippings = tmp_path / "My Clippings.txt"
    clippings.write_text(
        "Deep Work (Cal Newport)\n"
        "- Your Highlight | Added on Tuesday, Marchuary 5, 2024 9:07:03 AM\n"
        "\n"
        "Focus is a skill.\n"
        "==========\n",
        encoding="utf-8",
    )
    db_path = tmp_path / "library.db"

    summary = KindleImporter().import_file(clippings, db_path)

    assert summary.imported == 1
    assert len(summary.warnings) == 1
    assert "Added on" in summary.warnings[0]


def test_kindle_rejects_symlinked_clippings_file(tmp_path):
    real = tmp_path / "real.txt"
    real.write_text("")
    link = tmp_path / "My Clippings.txt"
    link.symlink_to(real)

    with pytest.raises(ImportSourceError, match="symlink"):
        KindleImporter().import_file(link, tmp_path / "library.db")
