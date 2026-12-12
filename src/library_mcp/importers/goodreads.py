"""Goodreads CSV export importer.

Goodreads no longer issues new API keys, so the CSV export (from
https://www.goodreads.com/review/import) is the practical import path — see
docs/project-plan.md's step 2.

A Goodreads row is the book's *current* state, not a history log: one Exclusive
Shelf, one (at most) Date Read. So each row produces at most one `reading_events`
row, upserted on (book_id, event_date) the same way `set_status` is — re-importing
the same export is a no-op, and re-importing a changed export (a new rating, a
shelf move) updates that one row rather than appending another.
"""

import csv
import re
from pathlib import Path

from library_mcp.db import compute_identity_key, connect
from library_mcp.importers.base import (
    Importer,
    ImportSummary,
    upsert_book,
    upsert_reading_event,
    validate_import_file,
)

# Goodreads' three built-in shelves. A row with any other exclusive shelf (a user
# can in principle make a custom shelf exclusive) still imports the book; only its
# reading-event mapping is unknown, so just that half of the row is skipped.
_EXCLUSIVE_SHELF_TO_STATUS = {
    "read": "read",
    "currently-reading": "reading",
    "to-read": "to_read",
}

# Goodreads wraps ISBN/ISBN13 as `="0765326353"` so Excel won't mangle leading
# zeros or render the value in scientific notation.
_EXCEL_TEXT_WRAPPER = re.compile(r'^="(.*)"$')


def _unwrap_excel_text(value: str) -> str:
    """Strip Goodreads' Excel-text wrapper from an ISBN field, if present."""
    stripped = value.strip()
    match = _EXCEL_TEXT_WRAPPER.match(stripped)
    return match.group(1) if match else stripped


def _parse_goodreads_date(value: str) -> str | None:
    """Convert a Goodreads "YYYY/MM/DD" date to ISO "YYYY-MM-DD".

    Returns None for a blank or unparseable value rather than raising — a bad
    date is a reason to skip one row's event, not to fail the whole import.
    """
    stripped = value.strip()
    if not stripped:
        return None
    parts = stripped.split("/")
    if len(parts) != 3:
        return None
    try:
        year, month, day = (int(part) for part in parts)
        return f"{year:04d}-{month:02d}-{day:02d}"
    except ValueError:
        return None


def _parse_rating(value: str) -> int | None:
    """Goodreads uses 0 to mean "not rated"; only 1-5 is a real rating."""
    try:
        rating = int(value.strip())
    except ValueError:
        return None
    return rating if 1 <= rating <= 5 else None


class GoodreadsImporter(Importer):
    """Imports books, ratings, and shelf status from a Goodreads library export."""

    source_name = "goodreads"

    def import_file(self, path: Path, db_path: Path) -> ImportSummary:
        """Parse a Goodreads CSV export and upsert its rows into `db_path`."""
        summary = ImportSummary(source=self.source_name)
        safe_path = validate_import_file(path)
        with safe_path.open(newline="", encoding="utf-8-sig") as csv_file, connect(db_path) as conn:
            for row in csv.DictReader(csv_file):
                self._import_row(conn, row, summary)
            conn.commit()
        return summary

    def _import_row(self, conn, row: dict, summary: ImportSummary) -> None:
        title = (row.get("Title") or "").strip()
        author = (row.get("Author") or "").strip()
        if not title or not author:
            summary.skipped += 1
            summary.skip_reasons.append("row missing Title or Author")
            return

        isbn13 = _unwrap_excel_text(row.get("ISBN13") or "")
        isbn = isbn13 or _unwrap_excel_text(row.get("ISBN") or "")
        identity_key = compute_identity_key(isbn=isbn or None, title=title, author=author)

        book_id = upsert_book(conn, identity_key, isbn or None, title, author, summary)
        self._import_reading_event(conn, book_id, row, summary)
        self._import_review(conn, book_id, row)

    def _import_review(self, conn, book_id: int, row: dict) -> None:
        """Upsert "My Review" as this book's one `source='goodreads'` note.

        Like rating and shelf status, a Goodreads review is the book's
        *current* review, not a log entry — re-importing an unchanged review
        is a no-op, and re-importing a changed one updates the existing note
        in place rather than leaving a stale copy beside a new one. Never
        touches `ImportSummary`: the row's book import/update/skip outcome is
        driven entirely by `upsert_book`.
        """
        review_text = (row.get("My Review") or "").strip()
        if not review_text:
            return

        existing = conn.execute(
            "SELECT id, text FROM notes WHERE book_id = ? AND source = 'goodreads'",
            (book_id,),
        ).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO notes (book_id, text, source) VALUES (?, ?, 'goodreads')",
                (book_id, review_text),
            )
        elif existing[1] != review_text:
            conn.execute("UPDATE notes SET text = ? WHERE id = ?", (review_text, existing[0]))

    def _import_reading_event(self, conn, book_id: int, row: dict, summary: ImportSummary) -> None:
        shelf = (row.get("Exclusive Shelf") or "").strip()
        status = _EXCLUSIVE_SHELF_TO_STATUS.get(shelf)
        if status is None:
            summary.skipped += 1
            summary.skip_reasons.append(f"unknown exclusive shelf '{shelf}'")
            return

        event_date = _parse_goodreads_date(row.get("Date Read") or "")
        if event_date is None:
            event_date = _parse_goodreads_date(row.get("Date Added") or "")
        if event_date is None:
            summary.skipped += 1
            summary.skip_reasons.append("no usable Date Read or Date Added for reading event")
            return

        rating = _parse_rating(row.get("My Rating") or "")
        upsert_reading_event(conn, book_id, status, event_date, rating)
