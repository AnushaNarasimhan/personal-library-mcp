"""Kindle `My Clippings.txt` importer, for highlights and notes.

This source's unit of content is different from Goodreads/StoryGraph: a clipping
file has one entry per highlight/note/bookmark, not one row per book, and the same
book commonly has many entries. So unlike the CSV importers:

- `summary.imported`/`skipped` here count *clippings* (notes), not books. Reusing
  `base.upsert_book` as-is would increment `summary.updated` on every repeat
  clipping of an already-seen book, producing a misleading summary — so book
  resolution here is a side effect (`_resolve_book_id`) that never touches
  `summary`, cached per run (`book_ids_by_identity`) to avoid redundant lookups.
- Re-importing the same file must still be idempotent, but there's no CSV row
  identity to upsert on — so notes dedupe on an exact `(book_id, text)` match,
  scoped to `source = 'kindle'` so it never collides with `source = 'assistant'`
  notes added through the live `add_note` tool. This is the opposite of
  `create_note`'s policy (tools/notes.py) of never deduping, because there a
  repeated identical text is a legitimate separate entry; here it's the same file
  read twice.
- Bookmarks carry no text and are skipped silently (not counted at all, not even
  as `skipped`) — they're a normal, expected entry type, not a defect in the file.
"""

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from library_mcp.db import compute_identity_key, connect
from library_mcp.importers.base import Importer, ImportSummary, validate_import_file

# A separator line is "=" repeated on its own line; Kindle pads it to ten, but
# only the character and the standalone line matters, not the exact count.
_SEPARATOR_LINE_RE = re.compile(r"^=+$")

# Greedy `.*` backtracks to the LAST parenthesized group, so a title that itself
# contains parens (e.g. "Some Book (Annotated) (Jane Doe)") still yields the
# author alone, not a chunk of the title.
_TITLE_AUTHOR_RE = re.compile(r"^(.*)\(([^()]+)\)\s*$")

# Kindle writes "Added on <Weekday>, <Month> <day>, <year> <h>:<mm>:<ss> <AM|PM>" in
# English. Month names are matched against this explicit table rather than through
# strptime's %B, which follows the machine's locale and would silently fail (or
# misparse) on any other system. The weekday is matched but ignored.
_ADDED_ON_MARKER = "Added on"
_ADDED_ON_RE = re.compile(
    r"Added on (?:[A-Za-z]+, )?(?P<month>[A-Za-z]+) (?P<day>\d{1,2}), (?P<year>\d{4}) "
    r"(?P<hour>1[0-2]|0?[1-9]):(?P<minute>[0-5]\d):(?P<second>[0-5]\d) (?P<meridiem>AM|PM)\s*$"
)
_ENGLISH_MONTHS = {
    name.casefold(): number
    for number, name in enumerate(
        (
            "January",
            "February",
            "March",
            "April",
            "May",
            "June",
            "July",
            "August",
            "September",
            "October",
            "November",
            "December",
        ),
        start=1,
    )
}
# Matches SQLite's own `datetime('now')` default format, so an overridden
# created_at sorts and compares the same way as one the DB filled in itself.
_CREATED_AT_FORMAT = "%Y-%m-%d %H:%M:%S"


@dataclass(frozen=True, slots=True)
class _ParsedClipping:
    """One parsed entry from My Clippings.txt.

    `added_on_unparsed` is True when the entry says "Added on" but its date isn't in
    the format above; the clipping still imports, using import time instead.
    """

    title: str
    author: str
    entry_type: str | None
    text: str
    added_at: str | None
    added_on_unparsed: bool


def _split_entries(raw_text: str) -> list[str]:
    """Split a clippings file into raw per-entry text blocks.

    Splits on separator lines rather than a fixed `\\n==========\\n` pattern, so
    it tolerates CRLF line endings (normalized up front) and both a trailing
    separator after the last entry and its absence.
    """
    normalized = raw_text.replace("\r\n", "\n")
    entries: list[str] = []
    current: list[str] = []
    for line in normalized.split("\n"):
        if _SEPARATOR_LINE_RE.match(line.strip()):
            if any(current_line.strip() for current_line in current):
                entries.append("\n".join(current))
            current = []
        else:
            current.append(line)
    if any(current_line.strip() for current_line in current):
        entries.append("\n".join(current))
    return entries


def _parse_title_author(line: str) -> tuple[str, str]:
    """Split a "Title (Author)" line; falls back to author "Unknown" with no
    trailing parenthesized group (e.g. a periodical clipping's title line)."""
    match = _TITLE_AUTHOR_RE.match(line)
    if match is not None:
        title = match.group(1).strip()
        author = match.group(2).strip()
        if title:
            return title, author
    return line.strip(), "Unknown"


def _detect_entry_type(meta_line: str) -> str | None:
    """Classify a clipping's metadata line as "highlight", "note", "bookmark",
    or None for an unrecognized kind."""
    lowered = meta_line.lower()
    if "your highlight" in lowered:
        return "highlight"
    if "your note" in lowered:
        return "note"
    if "your bookmark" in lowered:
        return "bookmark"
    return None


def _parse_added_on(meta_line: str) -> str | None:
    """Parse a metadata line's "Added on <date>" suffix to `_CREATED_AT_FORMAT`.

    Returns None when there's no recognized date — the clipping still imports, just
    with the DB's own import-time `created_at` rather than its original highlight
    date. The caller reports that case as a warning.
    """
    match = _ADDED_ON_RE.search(meta_line)
    if match is None:
        return None
    month = _ENGLISH_MONTHS.get(match["month"].casefold())
    if month is None:
        return None
    # 12-hour clock: 12 AM is midnight and 12 PM is noon.
    hour = int(match["hour"]) % 12 + (12 if match["meridiem"] == "PM" else 0)
    try:
        parsed = datetime(
            int(match["year"]),
            month,
            int(match["day"]),
            hour,
            int(match["minute"]),
            int(match["second"]),
        )
    except ValueError:  # e.g. February 30
        return None
    return parsed.strftime(_CREATED_AT_FORMAT)


def _parse_entry(entry_text: str) -> _ParsedClipping | None:
    """Parse one raw entry block into a `_ParsedClipping`.

    Returns None for a malformed entry (fewer than its required title and
    metadata lines, or an unparseable/empty title) — the caller counts this as
    one skipped clipping rather than failing the whole import.
    """
    lines = entry_text.split("\n")
    if len(lines) < 2:
        return None
    title_author_line = lines[0].strip()
    meta_line = lines[1].strip()
    if not title_author_line or not meta_line:
        return None

    title, author = _parse_title_author(title_author_line)
    entry_type = _detect_entry_type(meta_line)
    text = "\n".join(lines[2:]).strip()
    added_at = _parse_added_on(meta_line)
    return _ParsedClipping(
        title=title,
        author=author,
        entry_type=entry_type,
        text=text,
        added_at=added_at,
        added_on_unparsed=_ADDED_ON_MARKER in meta_line and added_at is None,
    )


def _resolve_book_id(conn: sqlite3.Connection, identity_key: str, title: str, author: str) -> int:
    """Find or create the book for `identity_key`, without touching an `ImportSummary`.

    Deliberately not `base.upsert_book`: that function always increments
    `summary.updated`/`summary.imported`, which is right for one-row-per-book CSV
    importers but would misreport a clippings file, where many entries routinely
    share one book. Kindle never knows a book's ISBN, so an existing match's
    metadata is left as-is rather than overwritten with the same title/author.
    """
    existing = conn.execute(
        "SELECT id FROM books WHERE identity_key = ?", (identity_key,)
    ).fetchone()
    if existing is not None:
        return existing[0]
    cursor = conn.execute(
        "INSERT INTO books (isbn, title, author, identity_key) VALUES (NULL, ?, ?, ?)",
        (title, author, identity_key),
    )
    if cursor.lastrowid is None:
        raise RuntimeError("INSERT into books did not return a row id")
    return cursor.lastrowid


def _is_duplicate_clipping(conn: sqlite3.Connection, book_id: int, text: str) -> bool:
    """Whether `text` was already imported for `book_id` from Kindle.

    Scoped to `source = 'kindle'` so a manually added note with the same text
    (`source = 'assistant'`, via the live `add_note` tool) never blocks a
    genuinely new import of that text from the device.
    """
    row = conn.execute(
        "SELECT 1 FROM notes WHERE book_id = ? AND text = ? AND source = 'kindle'",
        (book_id, text),
    ).fetchone()
    return row is not None


class KindleImporter(Importer):
    """Imports highlights and notes from a Kindle device's My Clippings.txt file."""

    source_name = "kindle"

    def import_file(self, path: Path, db_path: Path) -> ImportSummary:
        """Parse a My Clippings.txt file and insert its highlights/notes into `db_path`.

        `summary.imported`/`skipped` count clippings, not books — see this
        module's docstring.
        """
        summary = ImportSummary(source=self.source_name)
        raw_text = validate_import_file(path).read_text(encoding="utf-8-sig")
        book_ids_by_identity: dict[str, int] = {}
        with connect(db_path) as conn:
            for entry_text in _split_entries(raw_text):
                self._import_entry(conn, entry_text, summary, book_ids_by_identity)
            conn.commit()
        return summary

    def _import_entry(
        self,
        conn,
        entry_text: str,
        summary: ImportSummary,
        book_ids_by_identity: dict[str, int],
    ) -> None:
        clipping = _parse_entry(entry_text)
        if clipping is None:
            summary.skipped += 1
            summary.skip_reasons.append("malformed or untitled clipping entry")
            return

        # Bookmarks (and any future, unrecognized entry type) carry no text worth
        # keeping; this is an ordinary entry kind, not a defect — don't count it.
        if clipping.entry_type not in ("highlight", "note"):
            return

        if not clipping.text:
            summary.skipped += 1
            summary.skip_reasons.append("clipping entry has no text")
            return

        identity_key = compute_identity_key(isbn=None, title=clipping.title, author=clipping.author)
        book_id = book_ids_by_identity.get(identity_key)
        if book_id is None:
            book_id = _resolve_book_id(conn, identity_key, clipping.title, clipping.author)
            book_ids_by_identity[identity_key] = book_id

        if _is_duplicate_clipping(conn, book_id, clipping.text):
            summary.skipped += 1
            summary.skip_reasons.append("duplicate clipping already imported")
            return

        if clipping.added_at is not None:
            conn.execute(
                "INSERT INTO notes (book_id, text, source, created_at) VALUES (?, ?, 'kindle', ?)",
                (book_id, clipping.text, clipping.added_at),
            )
        else:
            conn.execute(
                "INSERT INTO notes (book_id, text, source) VALUES (?, ?, 'kindle')",
                (book_id, clipping.text),
            )
            if clipping.added_on_unparsed:
                summary.warnings.append(
                    "clipping has an 'Added on' date in an unrecognized format; "
                    "stored with the import time instead"
                )
        summary.imported += 1
