"""Tests for library_mcp.audit: the redaction policy from docs/threat-model.md §5.3.

Free-text fields (query, text) must never appear by value in a non-debug log line;
everything else (small enums, ids, limits) should pass through unchanged, since
hashing a handful of possible values isn't meaningful redaction.
"""

from library_mcp.audit import _redact_arguments


def test_redact_arguments_replaces_query_text_with_length_by_default():
    redacted = _redact_arguments({"query": "habit formation", "limit": 10}, debug=False)

    assert redacted["query"] == {"len": len("habit formation")}
    assert redacted["limit"] == 10


def test_redact_arguments_replaces_note_text_with_length_by_default():
    redacted = _redact_arguments({"text": "a private note", "book_id": 7}, debug=False)

    assert redacted["text"] == {"len": len("a private note")}
    assert redacted["book_id"] == 7


def test_redact_arguments_passes_through_small_domain_fields_unchanged():
    arguments = {"status": "read", "year": 2025, "limit": 25}

    assert _redact_arguments(arguments, debug=False) == arguments


def test_redact_arguments_in_debug_mode_returns_raw_values():
    arguments = {"query": "habit formation", "limit": 10}

    assert _redact_arguments(arguments, debug=True) == arguments


def test_redact_arguments_ignores_non_string_values_in_free_text_fields():
    """A free-text-named field that isn't actually a string (e.g. None) passes through
    rather than being treated as length-0 text, which would misrepresent it in the log."""
    redacted = _redact_arguments({"query": None}, debug=False)

    assert redacted["query"] is None
