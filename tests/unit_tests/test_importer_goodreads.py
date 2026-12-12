"""Tests for GoodreadsImporter.import_file against real Goodreads export fixtures.

Goodreads wraps ISBN/ISBN13 in an Excel-text marker (`="0765326353"`) and writes
dates as "YYYY/MM/DD"; a CSV row always has exactly one "Exclusive Shelf", which is
the only shelf info this importer uses for `reading_events.status` (a book's other,
non-exclusive shelves aren't part of this schema). See docs/threat-model.md §5.6 for
the general "malformed rows are skipped, not a hard failure" policy this follows.
"""

import csv

import pytest

from library_mcp.db import connect
from library_mcp.importers.goodreads import GoodreadsImporter

_HEADERS = [
    "Book Id",
    "Title",
    "Author",
    "Author l-f",
    "Additional Authors",
    "ISBN",
    "ISBN13",
    "My Rating",
    "Average Rating",
    "Publisher",
    "Binding",
    "Number of Pages",
    "Year Published",
    "Original Publication Year",
    "Date Read",
    "Date Added",
    "Bookshelves",
    "Bookshelves with positions",
    "Exclusive Shelf",
    "My Review",
    "Spoiler",
    "Private Notes",
    "Read Count",
    "Owned Copies",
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
        "Author": "Cal Newport",
        "ISBN": '="0349411905"',
        "ISBN13": '="9780349411903"',
        "My Rating": "5",
        "Date Read": "2023/05/12",
        "Date Added": "2023/01/01",
        "Exclusive Shelf": "read",
    }
    row.update(overrides)
    return row


def test_import_file_creates_a_book_and_reading_event(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(csv_path, [_deep_work_row()])
    db_path = tmp_path / "library.db"

    summary = GoodreadsImporter().import_file(csv_path, db_path)

    assert summary.source == "goodreads"
    assert summary.imported == 1
    assert summary.updated == 0
    assert summary.skipped == 0

    with connect(db_path) as conn:
        book = conn.execute("SELECT title, author, isbn FROM books").fetchone()
        event = conn.execute("SELECT status, event_date, rating FROM reading_events").fetchone()

    assert book == ("Deep Work", "Cal Newport", "9780349411903")
    assert event == ("read", "2023-05-12", 5)


def test_import_file_prefers_isbn13_over_isbn(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(csv_path, [_deep_work_row(ISBN='="0000000000"', ISBN13='="9780349411903"')])
    db_path = tmp_path / "library.db"

    GoodreadsImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        isbn = conn.execute("SELECT isbn FROM books").fetchone()[0]

    assert isbn == "9780349411903"


def test_import_file_falls_back_to_isbn10_when_isbn13_blank(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(csv_path, [_deep_work_row(ISBN='="0349411905"', ISBN13='=""')])
    db_path = tmp_path / "library.db"

    GoodreadsImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        isbn = conn.execute("SELECT isbn FROM books").fetchone()[0]

    assert isbn == "0349411905"


def test_import_file_falls_back_to_title_author_identity_with_no_isbn(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(csv_path, [_deep_work_row(ISBN='=""', ISBN13='=""')])
    db_path = tmp_path / "library.db"

    GoodreadsImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        book = conn.execute("SELECT title, author, isbn FROM books").fetchone()

    assert book == ("Deep Work", "Cal Newport", None)


def test_import_file_treats_rating_zero_as_unrated(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(csv_path, [_deep_work_row(**{"My Rating": "0"})])
    db_path = tmp_path / "library.db"

    GoodreadsImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        rating = conn.execute("SELECT rating FROM reading_events").fetchone()[0]

    assert rating is None


@pytest.mark.parametrize(
    ("shelf", "expected_status"),
    [("read", "read"), ("currently-reading", "reading"), ("to-read", "to_read")],
)
def test_import_file_maps_exclusive_shelf_to_status(tmp_path, shelf, expected_status):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(
        csv_path,
        [_deep_work_row(**{"Exclusive Shelf": shelf, "Date Read": "", "Date Added": "2023/01/01"})],
    )
    db_path = tmp_path / "library.db"

    GoodreadsImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        status = conn.execute("SELECT status FROM reading_events").fetchone()[0]

    assert status == expected_status


def test_import_file_uses_date_added_when_date_read_is_blank(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(
        csv_path,
        [
            _deep_work_row(
                **{"Exclusive Shelf": "to-read", "Date Read": "", "Date Added": "2022/11/03"}
            )
        ],
    )
    db_path = tmp_path / "library.db"

    GoodreadsImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        event_date = conn.execute("SELECT event_date FROM reading_events").fetchone()[0]

    assert event_date == "2022-11-03"


def test_import_file_skips_the_event_but_keeps_the_book_for_unknown_shelf(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(csv_path, [_deep_work_row(**{"Exclusive Shelf": "some-custom-shelf"})])
    db_path = tmp_path / "library.db"

    summary = GoodreadsImporter().import_file(csv_path, db_path)

    assert summary.imported == 1
    assert any("shelf" in reason for reason in summary.skip_reasons)
    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        event_count = conn.execute("SELECT COUNT(*) FROM reading_events").fetchone()[0]

    assert book_count == 1
    assert event_count == 0


def test_import_file_skips_rows_missing_title_or_author(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(csv_path, [_deep_work_row(Title=""), _deep_work_row(Author="")])
    db_path = tmp_path / "library.db"

    summary = GoodreadsImporter().import_file(csv_path, db_path)

    assert summary.skipped == 2
    assert summary.imported == 0
    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]

    assert book_count == 0


def test_import_file_handles_an_empty_export_without_erroring(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(csv_path, [])
    db_path = tmp_path / "library.db"

    summary = GoodreadsImporter().import_file(csv_path, db_path)

    assert summary.imported == 0
    assert summary.updated == 0
    assert summary.skipped == 0


def test_import_file_is_idempotent_across_repeated_imports(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(csv_path, [_deep_work_row()])
    db_path = tmp_path / "library.db"

    GoodreadsImporter().import_file(csv_path, db_path)
    second = GoodreadsImporter().import_file(csv_path, db_path)

    assert second.imported == 0
    assert second.updated == 0
    with connect(db_path) as conn:
        book_count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        event_count = conn.execute("SELECT COUNT(*) FROM reading_events").fetchone()[0]

    assert book_count == 1
    assert event_count == 1


def test_import_file_updates_rating_on_reimport_when_it_changed(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(csv_path, [_deep_work_row(**{"My Rating": "3"})])
    db_path = tmp_path / "library.db"
    GoodreadsImporter().import_file(csv_path, db_path)

    _write_csv(csv_path, [_deep_work_row(**{"My Rating": "5"})])
    GoodreadsImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        rating = conn.execute("SELECT rating FROM reading_events").fetchone()[0]

    assert rating == 5


def test_import_file_creates_a_note_from_my_review(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(csv_path, [_deep_work_row(**{"My Review": "Changed how I plan my mornings."})])
    db_path = tmp_path / "library.db"

    GoodreadsImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        note = conn.execute("SELECT text, source FROM notes").fetchone()

    assert note == ("Changed how I plan my mornings.", "goodreads")


def test_import_file_creates_no_note_when_my_review_is_blank(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(csv_path, [_deep_work_row(**{"My Review": ""})])
    db_path = tmp_path / "library.db"

    GoodreadsImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        note_count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]

    assert note_count == 0


def test_import_file_is_idempotent_for_an_unchanged_review(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(csv_path, [_deep_work_row(**{"My Review": "Still my favorite productivity book."})])
    db_path = tmp_path / "library.db"

    GoodreadsImporter().import_file(csv_path, db_path)
    GoodreadsImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        note_count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]

    assert note_count == 1


def test_import_file_updates_the_review_text_when_it_changes_on_reimport(tmp_path):
    """A Goodreads review is this book's *current* review, like its rating or
    shelf — editing it and re-exporting should update the one note, not leave a
    stale copy alongside a new one (unlike Kindle/Markdown notes, which are a
    log of genuinely separate highlights — see kindle.py's module docstring for
    that contrast)."""
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(csv_path, [_deep_work_row(**{"My Review": "First draft of my thoughts."})])
    db_path = tmp_path / "library.db"
    GoodreadsImporter().import_file(csv_path, db_path)

    _write_csv(csv_path, [_deep_work_row(**{"My Review": "Revised, more considered review."})])
    GoodreadsImporter().import_file(csv_path, db_path)

    with connect(db_path) as conn:
        notes = conn.execute("SELECT text FROM notes").fetchall()

    assert notes == [("Revised, more considered review.",)]


def test_import_file_review_note_does_not_affect_book_import_summary(tmp_path):
    csv_path = tmp_path / "goodreads.csv"
    _write_csv(csv_path, [_deep_work_row(**{"My Review": "A full review."})])
    db_path = tmp_path / "library.db"

    summary = GoodreadsImporter().import_file(csv_path, db_path)

    assert summary.imported == 1
    assert summary.updated == 0
    assert summary.skipped == 0
