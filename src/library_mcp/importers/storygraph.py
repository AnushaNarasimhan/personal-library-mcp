"""StoryGraph CSV export importer — a second adapter proving the import layer is
pluggable, per docs/project-plan.md's step 2.

Three differences from the Goodreads importer this one has to handle:

- StoryGraph's "Read Status" has a fourth value, "did-not-finish" — the first
  importer that actually produces a `dnf` reading_events row. Goodreads users
  track DNF books, if at all, on a non-exclusive shelf that doesn't show up as
  the single "Exclusive Shelf" its export reports.
- StoryGraph allows half-star ratings (e.g. 3.5), not just whole numbers —
  reading_events.rating is NUMERIC specifically to carry this without rounding
  (see db.py's migration comment).
- StoryGraph has exported dates as both "YYYY/MM/DD" and "YYYY-MM-DD" across
  different versions of its export; both are accepted rather than guessing one.

Like the Goodreads importer, a row is the book's *current* state, not a history
log, so each row upserts at most one reading_events row on (book_id, event_date).
"""

import csv
from pathlib import Path

from library_mcp.db import compute_identity_key, connect
from library_mcp.importers.base import (
    Importer,
    ImportSummary,
    upsert_book,
    upsert_reading_event,
    validate_import_file,
)

_READ_STATUS_TO_STATUS = {
    "read": "read",
    "currently-reading": "reading",
    "to-read": "to_read",
    "did-not-finish": "dnf",
}


def _parse_storygraph_date(value: str) -> str | None:
    """Convert a StoryGraph date ("YYYY/MM/DD" or "YYYY-MM-DD") to ISO form.

    Returns None for a blank or unparseable value rather than raising — a bad
    date is a reason to skip one row's event, not to fail the whole import.
    """
    stripped = value.strip()
    if not stripped:
        return None
    for separator in ("/", "-"):
        parts = stripped.split(separator)
        if len(parts) == 3:
            try:
                year, month, day = (int(part) for part in parts)
                return f"{year:04d}-{month:02d}-{day:02d}"
            except ValueError:
                continue
    return None


def _parse_rating(value: str) -> float | None:
    """Parse a Star Rating, which may be a half-star value like "3.5".

    Unlike Goodreads' "0 means not rated" convention, StoryGraph just leaves
    this blank when a book hasn't been rated.
    """
    stripped = value.strip()
    if not stripped:
        return None
    try:
        rating = float(stripped)
    except ValueError:
        return None
    return rating if 1 <= rating <= 5 else None


class StoryGraphImporter(Importer):
    """Imports books, ratings, and reading status from a StoryGraph export."""

    source_name = "storygraph"

    def import_file(self, path: Path, db_path: Path) -> ImportSummary:
        """Parse a StoryGraph CSV export and upsert its rows into `db_path`."""
        summary = ImportSummary(source=self.source_name)
        safe_path = validate_import_file(path)
        with safe_path.open(newline="", encoding="utf-8-sig") as csv_file, connect(db_path) as conn:
            for row in csv.DictReader(csv_file):
                self._import_row(conn, row, summary)
            conn.commit()
        return summary

    def _import_row(self, conn, row: dict, summary: ImportSummary) -> None:
        title = (row.get("Title") or "").strip()
        author = (row.get("Authors") or "").strip()
        if not title or not author:
            summary.skipped += 1
            summary.skip_reasons.append("row missing Title or Authors")
            return

        isbn = (row.get("ISBN/UID") or "").strip() or None
        identity_key = compute_identity_key(isbn=isbn, title=title, author=author)

        book_id = upsert_book(conn, identity_key, isbn, title, author, summary)
        self._import_reading_event(conn, book_id, row, summary)

    def _import_reading_event(self, conn, book_id: int, row: dict, summary: ImportSummary) -> None:
        read_status = (row.get("Read Status") or "").strip()
        status = _READ_STATUS_TO_STATUS.get(read_status)
        if status is None:
            summary.skipped += 1
            summary.skip_reasons.append(f"unknown read status '{read_status}'")
            return

        event_date = _parse_storygraph_date(row.get("Last Date Read") or "")
        if event_date is None:
            event_date = _parse_storygraph_date(row.get("Date Added") or "")
        if event_date is None:
            summary.skipped += 1
            summary.skip_reasons.append("no usable Last Date Read or Date Added for reading event")
            return

        rating = _parse_rating(row.get("Star Rating") or "")
        upsert_reading_event(conn, book_id, status, event_date, rating)
