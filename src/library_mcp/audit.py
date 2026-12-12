"""Structured audit logging for every tool call.

By default, logs argument *shape* (field names and lengths), never free-text values
such as note or query content — see docs/threat-model.md §5.3 for why small-domain
fields (enums, small ints, ids) are logged in the clear instead of hashed, and why
hashing a handful of possible values would be false reassurance rather than real
redaction.
"""

import logging
import logging.handlers
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

import structlog
from mcp.server.context import CallNext, HandlerResult, ServerMiddleware, ServerRequestContext
from mcp.types import CallToolResult

# Fields with enough entropy that logging their value in the clear would defeat the
# point of redaction. Everything else (status enums, limits, ids, counts) is logged
# as-is — see docs/threat-model.md §5.3.
_FREE_TEXT_FIELDS = frozenset({"query", "text"})


class CallStatus(StrEnum):
    """Outcome of one tool call, as written to the audit log.

    `OK` is a successful call; `TOOL_ERROR` is a tool that returned an error result
    to the client (e.g. an unknown book id); `ERROR` is an exception escaping the
    dispatch chain. The remaining members are reserved for outcomes this server
    doesn't produce yet.
    """

    OK = "ok"
    TOOL_ERROR = "tool_error"
    ERROR = "error"
    VALIDATION_ERROR = "validation_error"
    TIMEOUT = "timeout"
    SCOPE_DENIED = "scope_denied"


@dataclass(frozen=True, slots=True)
class ToolCallRecord:
    """One audited tool call, ready to be written as a single JSON log line."""

    tool_name: str
    arguments: Mapping[str, Any]
    status: CallStatus
    duration_ms: float
    result_count: int | None = None
    truncated: bool = False
    client_name: str | None = None
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    timestamp: float = field(default_factory=time.time)


def _redact_arguments(arguments: Mapping[str, Any], *, debug: bool) -> dict[str, Any]:
    """Reduce each argument to a loggable shape, unless `debug` is on.

    A free-text field becomes `{"len": <int>}` rather than its value; every other
    field passes through unchanged.
    """
    if debug:
        return dict(arguments)
    redacted: dict[str, Any] = {}
    for key, value in arguments.items():
        if key in _FREE_TEXT_FIELDS and isinstance(value, str):
            redacted[key] = {"len": len(value)}
        else:
            redacted[key] = value
    return redacted


def configure_audit_logger(log_path: Path) -> structlog.stdlib.BoundLogger:
    """Set up the rotating file logger used for every tool call.

    Args:
        log_path: Where to write the audit log (rotated at 10 MiB, 5 backups kept).

    Returns:
        A structlog logger bound to that file, ready to pass to `log_tool_call`.
    """
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        log_path, maxBytes=10 * 1024 * 1024, backupCount=5
    )
    handler.setFormatter(logging.Formatter("%(message)s"))

    stdlib_logger = logging.getLogger("library_mcp.audit")
    stdlib_logger.setLevel(logging.INFO)
    stdlib_logger.handlers = [handler]
    stdlib_logger.propagate = False

    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
    )
    return structlog.get_logger("library_mcp.audit")


def _is_tool_error(result: HandlerResult) -> bool:
    """Whether a handler result reports a tool-level error to the client.

    The in-process path returns a `CallToolResult` model; the wire path returns a
    dict in MCP's camelCase form, so both shapes are checked.
    """
    if isinstance(result, CallToolResult):
        return result.is_error
    if isinstance(result, dict):
        return bool(result.get("isError") or result.get("is_error"))
    return False


def make_audit_middleware(
    logger: structlog.stdlib.BoundLogger, *, debug: bool = False
) -> ServerMiddleware[Any]:
    """Build an MCP middleware that audits every `tools/call` request it sees.

    Registered on the server's inbound chain (see server.build_server), so it runs
    for every request a real client makes over stdio, including unknown tool names
    and calls the tool layer rejects. Non-tool messages pass straight through, and so
    do notifications (which have no request id to correlate a log line with).

    The outcome is logged in a `finally`, so a call that raises is still recorded
    (as `CallStatus.ERROR`) before the exception propagates to the client.
    """

    async def audit_tool_calls(
        ctx: ServerRequestContext[Any, Any], call_next: CallNext
    ) -> HandlerResult:
        if ctx.method != "tools/call" or ctx.request_id is None:
            return await call_next(ctx)

        params = ctx.params or {}
        tool_name = str(params.get("name", ""))
        arguments: Mapping[str, Any] = params.get("arguments") or {}
        status = CallStatus.ERROR
        started = time.perf_counter()
        try:
            result = await call_next(ctx)
            status = CallStatus.TOOL_ERROR if _is_tool_error(result) else CallStatus.OK
            return result
        finally:
            log_tool_call(
                logger,
                ToolCallRecord(
                    tool_name=tool_name,
                    arguments=arguments,
                    status=status,
                    duration_ms=(time.perf_counter() - started) * 1000,
                    request_id=str(ctx.request_id),
                ),
                debug=debug,
            )

    return audit_tool_calls


def log_tool_call(
    logger: structlog.stdlib.BoundLogger, record: ToolCallRecord, *, debug: bool = False
) -> None:
    """Write one audited tool call as a single structured log line.

    Args:
        logger: A logger from `configure_audit_logger`.
        record: The call to log.
        debug: When True, logs raw argument values instead of redacted shapes. This
            is a deliberate, user-controlled trade of privacy for debuggability and
            must never be the default — see docs/threat-model.md §5.3.
    """
    logger.info(
        "tool_call",
        request_id=record.request_id,
        tool=record.tool_name,
        arguments=_redact_arguments(record.arguments, debug=debug),
        status=record.status.value,
        duration_ms=round(record.duration_ms, 2),
        result_count=record.result_count,
        truncated=record.truncated,
        client=record.client_name,
    )
