"""Tests for the audit middleware wired into the live tool-call path (fix: audit gap).

The middleware sits in MCPServer's inbound chain, so it sees every `tools/call`
request a real client makes over stdio. These tests drive it directly with a real
`ServerRequestContext` so they exercise the same contract the runner uses.
"""

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from mcp.server.context import HandlerResult, ServerRequestContext
from mcp.types import CallToolResult, TextContent

from library_mcp.audit import CallStatus, configure_audit_logger, make_audit_middleware
from library_mcp.config import AppConfig, ScopesConfig
from library_mcp.server import build_server


def _context(
    method: str, params: dict[str, Any] | None, request_id: int | None
) -> ServerRequestContext:
    return ServerRequestContext(
        session=MagicMock(),
        lifespan_context={},
        protocol_version="2025-11-25",
        method=method,
        params=params,
        request_id=request_id,
    )


async def _ok_result(_ctx: ServerRequestContext) -> HandlerResult:
    return CallToolResult(content=[TextContent(type="text", text="{}")])


async def _error_result(_ctx: ServerRequestContext) -> HandlerResult:
    return CallToolResult(content=[TextContent(type="text", text="no book")], is_error=True)


def _read_entries(log_path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in log_path.read_text().splitlines()]


async def test_successful_tool_call_is_logged_with_redacted_free_text(tmp_path):
    log_path = tmp_path / "audit.log"
    middleware = make_audit_middleware(configure_audit_logger(log_path))
    ctx = _context("tools/call", {"name": "search_books", "arguments": {"query": "newport"}}, 1)

    result = await middleware(ctx, _ok_result)

    assert isinstance(result, CallToolResult)
    [entry] = _read_entries(log_path)
    assert entry["tool"] == "search_books"
    assert entry["status"] == CallStatus.OK.value
    assert entry["arguments"] == {"query": {"len": len("newport")}}


async def test_tool_level_error_result_is_logged_as_tool_error(tmp_path):
    log_path = tmp_path / "audit.log"
    middleware = make_audit_middleware(configure_audit_logger(log_path))
    ctx = _context("tools/call", {"name": "get_book", "arguments": {"book_id": 99}}, 2)

    await middleware(ctx, _error_result)

    [entry] = _read_entries(log_path)
    assert entry["status"] == CallStatus.TOOL_ERROR.value


async def test_exception_is_logged_as_error_and_reraised(tmp_path):
    log_path = tmp_path / "audit.log"
    middleware = make_audit_middleware(configure_audit_logger(log_path))
    ctx = _context("tools/call", {"name": "get_book", "arguments": {"book_id": 1}}, 3)

    async def _raising(_ctx: ServerRequestContext) -> HandlerResult:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        await middleware(ctx, _raising)

    [entry] = _read_entries(log_path)
    assert entry["status"] == CallStatus.ERROR.value


@pytest.mark.parametrize(
    "ctx",
    [
        _context("tools/list", None, 4),
        _context("tools/call", {"name": "get_book", "arguments": {}}, None),
    ],
    ids=["non-tool-method", "notification-without-request-id"],
)
async def test_non_tool_call_messages_pass_through_unlogged(tmp_path, ctx):
    log_path = tmp_path / "audit.log"
    middleware = make_audit_middleware(configure_audit_logger(log_path))

    result = await middleware(ctx, _ok_result)

    assert isinstance(result, CallToolResult)
    assert not log_path.exists() or log_path.read_text() == ""


async def test_debug_mode_logs_raw_free_text(tmp_path):
    log_path = tmp_path / "audit.log"
    middleware = make_audit_middleware(configure_audit_logger(log_path), debug=True)
    ctx = _context("tools/call", {"name": "search_books", "arguments": {"query": "newport"}}, 5)

    await middleware(ctx, _ok_result)

    [entry] = _read_entries(log_path)
    assert entry["arguments"] == {"query": "newport"}


def test_build_server_attaches_audit_middleware_only_when_logger_given(tmp_path):
    config = AppConfig(scopes=ScopesConfig(library_read=True))
    db_path = tmp_path / "library.db"
    baseline = len(build_server(config, db_path).middleware)

    audited = build_server(
        config, db_path, audit_logger=configure_audit_logger(tmp_path / "audit.log")
    )

    assert len(audited.middleware) == baseline + 1
