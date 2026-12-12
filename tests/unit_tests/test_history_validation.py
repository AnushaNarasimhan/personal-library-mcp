"""Tests for the custom date-range validation used by list_reading_history.

Covers the one piece of non-trivial logic in tools/history.py that isn't itself a
DB query — see docs/threat-model.md §5.1 on validating input shape before it reaches
the database.
"""

import datetime as dt

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from library_mcp.tools.history import LIST_HISTORY_MAX_RANGE_DAYS, validate_date_range


def test_validate_date_range_accepts_a_same_day_range():
    validate_date_range(dt.date(2025, 1, 1), dt.date(2025, 1, 1))


def test_validate_date_range_accepts_the_maximum_allowed_span():
    start = dt.date(2023, 1, 1)
    end = start + dt.timedelta(days=LIST_HISTORY_MAX_RANGE_DAYS)

    validate_date_range(start, end)


def test_validate_date_range_rejects_end_before_start():
    with pytest.raises(ToolError, match="end date must not be before start date"):
        validate_date_range(dt.date(2025, 1, 2), dt.date(2025, 1, 1))


def test_validate_date_range_rejects_span_over_two_years():
    start = dt.date(2023, 1, 1)
    end = start + dt.timedelta(days=LIST_HISTORY_MAX_RANGE_DAYS + 1)

    with pytest.raises(ToolError, match="must not exceed"):
        validate_date_range(start, end)
