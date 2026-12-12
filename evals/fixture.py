"""Builds the deterministic fixture library that evals/cases.py's prompts are
written against.

Reuses the importers' own `upsert_book`/`upsert_reading_event` (base.py) rather
than duplicating that SQL, so this fixture is only ever as correct as the
production upsert path itself — if that path breaks, the fixture breaks with
it instead of silently drifting from real behavior.
"""

import datetime as dt
from pathlib import Path

from library_mcp.db import compute_identity_key, connect
from library_mcp.importers.base import ImportSummary, upsert_book, upsert_reading_event

# (title, author, isbn, status, event_date, rating). rating/status follow the
# same conventions as the importers: rating is None for an unrated/not-yet-read
# book, status is one of the four ReadingStatus values.
#
# An `event_date` of `None` means "this book's status isn't pinned to a
# calendar year, so its date should just be recent" — see
# `_DAYS_AGO_FOR_UNPINNED_EVENT`. list_reading_history's default (no start/end
# given) is the last 2 years ending today, so a hardcoded absolute date for a
# status like "reading" or "to_read" — which evals/cases.py's prompts ask
# about with no particular year in mind — would eventually age out of that
# window and silently break those cases years after this file was written.
# Dates that belong to a specific year on purpose (every "read" event here,
# since stats_books_read_2022/2023/2024 etc. assert against them) stay pinned.
_BOOKS: list[tuple[str, str, str | None, str, str | None, float | None]] = [
    ("Deep Work", "Cal Newport", "9780349411903", "read", "2023-05-12", 5),
    ("Atomic Habits", "James Clear", "9780735211292", "read", "2022-11-03", 4.5),
    ("The Pragmatic Programmer", "David Thomas", "9780135957059", "read", "2024-02-20", 4),
    ("Educated", "Tara Westover", "9780399590504", "read", "2023-08-15", 5),
    ("Sapiens", "Yuval Noah Harari", "9780062316097", "read", "2022-06-01", 4),
    ("Project Hail Mary", "Andy Weir", "9780593135204", "read", "2024-07-04", 5),
    ("The Midnight Library", "Matt Haig", "9780525559474", "dnf", None, None),
    ("Thinking, Fast and Slow", "Daniel Kahneman", "9780374533557", "reading", None, None),
    ("The Hobbit", "J.R.R. Tolkien", "9780547928227", "to_read", None, None),
    ("Dune", "Frank Herbert", "9780441013593", "read", "2022-09-18", 5),
    (
        "The Body Keeps the Score",
        "Bessel van der Kolk",
        "9780143127741",
        "read",
        "2023-12-05",
        3,
    ),
    ("Mindset", "Carol Dweck", "9780345472328", "read", "2024-03-30", 3.5),
]

# How many days before "today" to date a book whose `_BOOKS` event_date is
# `None`. Small and distinct per title so they stay ordered relative to each
# other if a case ever needs that, and always well clear of
# `LIST_HISTORY_MAX_RANGE_DAYS` (730) no matter how long this project goes
# unmaintained within reason.
_DAYS_AGO_FOR_UNPINNED_EVENT: dict[str, int] = {
    "The Midnight Library": 60,
    "Thinking, Fast and Slow": 20,
    "The Hobbit": 10,
}

# (book title, note text) — each text is a distinctive enough phrase that a
# search_notes query built from it should match exactly one book, which is
# what makes evals/cases.py's answer checks unambiguous.
_NOTES: list[tuple[str, str]] = [
    ("Deep Work", "Work to the point of exhaustion on a regular basis."),
    (
        "Deep Work",
        "Shallow work is logistical in nature and tends not to create much new value.",
    ),
    (
        "Atomic Habits",
        "You do not rise to the level of your goals, you fall to the level of your systems.",
    ),
    ("Atomic Habits", "Habits are the compound interest of self-improvement."),
    (
        "Sapiens",
        "Large numbers of strangers can cooperate successfully by believing in common myths.",
    ),
    (
        "Project Hail Mary",
        "Rocky's logic for solving the Astrophage problem was elegant and genuinely alien.",
    ),
    (
        "Thinking, Fast and Slow",
        "System 1 is fast, intuitive, and emotional; System 2 is slower and more deliberate.",
    ),
    (
        "The Body Keeps the Score",
        "Trauma is not just an event in the past; it's the imprint it leaves on mind and body.",
    ),
    (
        "Mindset",
        "A fixed mindset believes abilities are static; a growth mindset believes they can "
        "be developed through effort.",
    ),
    ("Dune", "Fear is the mind-killer."),
    (
        "The Pragmatic Programmer",
        "Don't repeat yourself: every piece of knowledge should have a "
        "single, unambiguous representation.",
    ),
    ("Educated", "An education wasn't so much about making a living as making a person."),
]


def build_fixture_db(db_path: Path) -> dict[str, int]:
    """Create the schema at `db_path` and seed it with the fixture library.

    Idempotent, like every other writer of this schema — safe to call again
    against the same `db_path` (books/events upsert; notes are only ever
    inserted once each since this is called against a fresh fixture path).

    Returns:
        A `title -> book_id` mapping, so evals/cases.py's few id-dependent
        prompts can reference a real id without hardcoding SQLite's row-id
        assignment order.
    """
    discard_summary = ImportSummary(source="evals-fixture")
    book_ids_by_title: dict[str, int] = {}
    with connect(db_path) as conn:
        for title, author, isbn, status, event_date, rating in _BOOKS:
            if event_date is None:
                days_ago = _DAYS_AGO_FOR_UNPINNED_EVENT[title]
                event_date = (dt.date.today() - dt.timedelta(days=days_ago)).isoformat()
            identity_key = compute_identity_key(isbn=isbn, title=title, author=author)
            book_id = upsert_book(conn, identity_key, isbn, title, author, discard_summary)
            upsert_reading_event(conn, book_id, status, event_date, rating)
            book_ids_by_title[title] = book_id

        for title, text in _NOTES:
            conn.execute(
                "INSERT INTO notes (book_id, text, source) VALUES (?, ?, 'assistant')",
                (book_ids_by_title[title], text),
            )
        conn.commit()
    return book_ids_by_title
