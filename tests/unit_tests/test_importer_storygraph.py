"""Tests for StoryGraphImporter.import_file against StoryGraph export fixtures.

StoryGraph differs from Goodreads in three ways this importer has to handle:
star ratings can be half-stars (e.g. 3.5, not just whole numbers); "Read Status"
has a fourth value, "did-not-finish", that Goodreads' three exclusive shelves have
no equivalent for; and dates have appeared as both "YYYY/MM/DD" and "YYYY-MM-DD"
across different versions of its export, so both are accepted.
"""

import csv

import pytest

from library_mcp.db import connect
from library_mcp.importers.storygraph import StoryGraphImporter

_HEADERS = [
    "Title",
    "Authors",
    "Contributors",
    "ISBN/UID",
    "Format",
    "Read Status",
    "Date Added",
    "Last Date Read",
    "Dates Read",
    "Read Count",
    "Moods",
    "Pace",
    "Star Rating",
    "Review",
    "Content Warnings",
    "Content Warning Description",
    "Tags",
    "Owned?",
]


def _write_csv(path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=_HEADERS)
        writer.writeheader()
        for row in rows:
            full_row = dict.fromkeys(_HEADERS, "")
            full_row.update(row)
            writer.writerow(full_row)


def _deep_work_row(**overrides) -> dict:
    row = {
        "Title": "Deep Work",
        "Authors": "Cal Newport",
        "ISBN/UID": "9780349411903",
        "Star Rating": "4.5",
        "Last Date Read": "2023/05/12",
        "Date Added": "2023/01/01",
        "Read Status": "read",
    }
    row.update(overrides)
    return row


def test_import_file_creates_a_book_and_reading_event(tmp_path):
    csv_path = tmp_path / "storygraph.csv"
    _write_csv(csv_path, [_deep_work_row()])
    db_path = tmp_path / "library.db"

    summary = StoryGraphImporter().import_file(csv_path, db_path)

    assert summary.source == "storygraph"
    assert summary.imported == 1
    assert summary.updated == 0
    assert summary.skipped == 0

    with connect(db_path) as conn:
        book = conn.execute("SELECT title, author, isbn FROM books").fetchone()
        event = conn.execute("SELECT status, event_date, rating FROM reading_events").fetchone()

    assert book == ("Deep Work", "Cal Newport", "9780349411903")
    assert event == ("read", "2023-05-12", 4.5)


def test_import_file_accepts_half_star_ratings(tmp_path):
    csv_path = tmp_path / "storygraph.csv"
    _write_csv(csv_path, [_deep_work_row(**{"Star Rating": "3.5"})])
    db_path = tmp_path / "library.db"

    StoryGraphImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        rating = conn.execute("SELECT rating FROM reading_events").fetchone()[0]

    assert rating == 3.5


def test_import_file_treats_a_blank_rating_as_unrated(tmp_path):
    csv_path = tmp_path / "storygraph.csv"
    _write_csv(csv_path, [_deep_work_row(**{"Star Rating": ""})])
    db_path = tmp_path / "library.db"

    StoryGraphImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        rating = conn.execute("SELECT rating FROM reading_events").fetchone()[0]

    assert rating is None


def test_import_file_falls_back_to_title_author_identity_with_no_isbn(tmp_path):
    csv_path = tmp_path / "storygraph.csv"
    _write_csv(csv_path, [_deep_work_row(**{"ISBN/UID": ""})])
    db_path = tmp_path / "library.db"

    StoryGraphImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        book = conn.execute("SELECT title, author, isbn FROM books").fetchone()

    assert book == ("Deep Work", "Cal Newport", None)


@pytest.mark.parametrize(
    ("read_status", "expected_status"),
    [
        ("read", "read"),
        ("currently-reading", "reading"),
        ("to-read", "to_read"),
        ("did-not-finish", "dnf"),
    ],
)
def test_import_file_maps_read_status_to_status(tmp_path, read_status, expected_status):
    csv_path = tmp_path / "storygraph.csv"
    _write_csv(
        csv_path,
        [
            _deep_work_row(
                **{"Read Status": read_status, "Last Date Read": "", "Date Added": "2023/01/01"}
            )
        ],
    )
    db_path = tmp_path / "library.db"

    StoryGraphImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        status = conn.execute("SELECT status FROM reading_events").fetchone()[0]

    assert status == expected_status


def test_import_file_uses_date_added_when_last_date_read_is_blank(tmp_path):
    csv_path = tmp_path / "storygraph.csv"
    _write_csv(
        csv_path,
        [
            _deep_work_row(
                **{"Read Status": "to-read", "Last Date Read": "", "Date Added": "2022/11/03"}
            )
        ],
    )
    db_path = tmp_path / "library.db"

    StoryGraphImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        event_date = conn.execute("SELECT event_date FROM reading_events").fetchone()[0]

    assert event_date == "2022-11-03"


def test_import_file_accepts_iso_formatted_dates(tmp_path):
    csv_path = tmp_path / "storygraph.csv"
    _write_csv(csv_path, [_deep_work_row(**{"Last Date Read": "2023-05-12"})])
    db_path = tmp_path / "library.db"

    StoryGraphImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        event_date = conn.execute("SELECT event_date FROM reading_events").fetchone()[0]

    assert event_date == "2023-05-12"


def test_import_file_skips_the_event_but_keeps_the_book_for_unknown_read_status(tmp_path):
    csv_path = tmp_path / "storygraph.csv"
    _write_csv(csv_path, [_deep_work_row(**{"Read Status": "paused"})])
    db_path = tmp_path / "library.db"

    summary = StoryGraphImporter().import_file(csv_path, db_path)

    assert summary.imported == 1
    assert any("read status" in reason for reason in summary.skip_reasons)
    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        event_count = conn.execute("SELECT COUNT(*) FROM reading_events").fetchone()[0]

    assert book_count == 1
    assert event_count == 0


def test_import_file_skips_rows_missing_title_or_authors(tmp_path):
    csv_path = tmp_path / "storygraph.csv"
    _write_csv(csv_path, [_deep_work_row(Title=""), _deep_work_row(Authors="")])
    db_path = tmp_path / "library.db"

    summary = StoryGraphImporter().import_file(csv_path, db_path)

    assert summary.skipped == 2
    assert summary.imported == 0
    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]

    assert book_count == 0


def test_import_file_handles_an_empty_export_without_erroring(tmp_path):
    csv_path = tmp_path / "storygraph.csv"
    _write_csv(csv_path, [])
    db_path = tmp_path / "library.db"

    summary = StoryGraphImporter().import_file(csv_path, db_path)

    assert summary.imported == 0
    assert summary.updated == 0
    assert summary.skipped == 0


def test_import_file_is_idempotent_across_repeated_imports(tmp_path):
    csv_path = tmp_path / "storygraph.csv"
    _write_csv(csv_path, [_deep_work_row()])
    db_path = tmp_path / "library.db"

    StoryGraphImporter().import_file(csv_path, db_path)
    second = StoryGraphImporter().import_file(csv_path, db_path)

    assert second.imported == 0
    assert second.updated == 0
    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        event_count = conn.execute("SELECT COUNT(*) FROM reading_events").fetchone()[0]

    assert book_count == 1
    assert event_count == 1


def test_import_file_merges_with_a_goodreads_import_of_the_same_isbn(tmp_path):
    """Both importers compute identity_key the same way, so the same book
    imported from two different sources should land on one books row."""
    from library_mcp.importers.goodreads import GoodreadsImporter

    db_path = tmp_path / "library.db"
    goodreads_csv = tmp_path / "goodreads.csv"
    with goodreads_csv.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(
            csv_file,
            fieldnames=["Title", "Author", "ISBN13", "My Rating", "Date Read", "Exclusive Shelf"],
        )
        writer.writeheader()
        writer.writerow(
            {
                "Title": "Deep Work",
                "Author": "Cal Newport",
                "ISBN13": '="9780349411903"',
                "My Rating": "5",
                "Date Read": "2023/02/01",
                "Exclusive Shelf": "read",
            }
        )
    GoodreadsImporter().import_file(goodreads_csv, db_path)

    storygraph_csv = tmp_path / "storygraph.csv"
    _write_csv(storygraph_csv, [_deep_work_row()])
    StoryGraphImporter().import_file(storygraph_csv, db_path)

    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        event_count = conn.execute("SELECT COUNT(*) FROM reading_events").fetchone()[0]

    assert book_count == 1
    assert event_count == 2  # different event_date values, so both events are kept
