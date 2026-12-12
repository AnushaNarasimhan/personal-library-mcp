"""Runs evals/cases.py's prompts through a real model with real tool access,
and scores tool-selection accuracy and answer correctness.

Deliberately framework-free: a small, explicit agentic loop over the Anthropic
Messages API's tool-use protocol, driving the actual `MCPServer.call_tool()` —
not a mocked tool layer — so a passing score means the real server, not a
stand-in, was exercised. `anthropic` is only imported where a real client type
is needed for annotations (under `TYPE_CHECKING`), so this module — and the
pure scoring/formatting functions in it — stay importable, and unit-testable,
without the optional `evals` dependency group installed.
"""

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from evals.cases import EvalCase

if TYPE_CHECKING:
    from anthropic import AsyncAnthropic
    from anthropic.types import MessageParam, ToolParam

MAX_AGENT_TURNS = 6
MAX_RESPONSE_TOKENS = 1024


@dataclass(frozen=True, slots=True)
class EvalResult:
    """The outcome of running one `EvalCase`."""

    case_id: str
    prompt: str
    tool_calls: tuple[str, ...]
    final_answer: str
    tool_selection_correct: bool
    answer_correct: bool
    error: str | None = None


@dataclass(frozen=True, slots=True)
class EvalSummary:
    """Aggregate scores across a batch of `EvalResult`s."""

    total: int
    tool_selection_accuracy: float
    answer_correctness: float
    errored: int = 0


def convert_tools_for_anthropic(tools: list[Any]) -> list["ToolParam"]:
    """Convert the real server's `list_tools()` result to Anthropic tool defs.

    `MCPTool.input_schema` is already standard JSON Schema (as MCP requires),
    which the Messages API's tool-use accepts directly — `$defs`/`$ref`/`anyOf`
    included — so this is a field rename, not a schema translation.
    """
    return [
        {
            "name": tool.name,
            "description": tool.description or "",
            "input_schema": tool.input_schema,
        }
        for tool in tools
    ]


def _tool_selection_correct(expected: frozenset[str], tool_call_names: tuple[str, ...]) -> bool:
    """Whether the call trace satisfies `expected` (see `EvalCase.expected_tool_names`)."""
    if not expected:
        return len(tool_call_names) == 0
    return any(name in expected for name in tool_call_names)


def _extract_text(content_blocks: list[Any]) -> str:
    """Join every text block in a Messages API response's content list."""
    return "\n".join(block.text for block in content_blocks if block.type == "text")


async def _call_tool_safely(mcp: MCPServer, name: str, arguments: dict) -> str:
    """Call a tool and return text suitable for feeding back as a tool_result.

    A tool error (`ToolError`, surfaced as `is_error`) is reported back to the
    model as the tool's result, exactly as a real client would — the eval loop
    itself never raises on a tool-level error, since a model recovering from
    one gracefully is a legitimate, scoreable outcome, not a harness bug.

    `call_tool` can also return `InputRequiredResult` (elicitation) instead of
    `CallToolResult` — none of this harness's tools elicit input, so that case
    has no text to extract either.
    """
    result = await mcp.call_tool(name, arguments)
    if not isinstance(result, CallToolResult):
        return "(no content returned)"
    text = "\n".join(block.text for block in result.content if isinstance(block, TextContent))
    return text if text else "(no content returned)"


async def run_case(
    client: "AsyncAnthropic",
    model: str,
    mcp: MCPServer,
    anthropic_tools: list["ToolParam"],
    case: EvalCase,
    book_ids: dict[str, int],
) -> EvalResult:
    """Run one eval case's prompt through `client`/`model`, scoring the result."""
    prompt_text = case.prompt(book_ids)
    # Built and appended to as plain dicts (not `anthropic.types.MessageParam`) so this
    # function has no runtime dependency on the optional `evals` extra being installed;
    # cast at the one place a precise type is actually required, the SDK call below.
    messages: list[dict[str, Any]] = [{"role": "user", "content": prompt_text}]
    tool_call_names: list[str] = []

    try:
        for _ in range(MAX_AGENT_TURNS):
            response = await client.messages.create(
                model=model,
                max_tokens=MAX_RESPONSE_TOKENS,
                tools=anthropic_tools,
                messages=cast("list[MessageParam]", messages),
            )
            if response.stop_reason != "tool_use":
                final_answer = _extract_text(response.content)
                break

            messages.append({"role": "assistant", "content": response.content})
            tool_results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                tool_call_names.append(block.name)
                result_text = await _call_tool_safely(mcp, block.name, block.input)
                tool_results.append(
                    {"type": "tool_result", "tool_use_id": block.id, "content": result_text}
                )
            messages.append({"role": "user", "content": tool_results})
        else:
            final_answer = ""
    except Exception as exc:  # intentionally broad: one bad case is a scored
        # error (see EvalResult.error), never a reason to abort the whole batch
        return EvalResult(
            case_id=case.case_id,
            prompt=prompt_text,
            tool_calls=tuple(tool_call_names),
            final_answer="",
            tool_selection_correct=False,
            answer_correct=False,
            error=f"{type(exc).__name__}: {exc}",
        )

    tool_calls = tuple(tool_call_names)
    return EvalResult(
        case_id=case.case_id,
        prompt=prompt_text,
        tool_calls=tool_calls,
        final_answer=final_answer,
        tool_selection_correct=_tool_selection_correct(case.expected_tool_names, tool_calls),
        answer_correct=case.check_answer(final_answer),
    )


async def run_all(
    client: "AsyncAnthropic",
    model: str,
    mcp: MCPServer,
    cases: list[EvalCase],
    book_ids: dict[str, int],
) -> list[EvalResult]:
    """Run every case in `cases` sequentially (shared rate limits, easier-to-read logs)."""
    tools = await mcp.list_tools()
    anthropic_tools = convert_tools_for_anthropic(tools)
    return [await run_case(client, model, mcp, anthropic_tools, case, book_ids) for case in cases]


def summarize(results: list[EvalResult]) -> EvalSummary:
    """Aggregate a batch of results into pass-rate scores."""
    total = len(results)
    if total == 0:
        return EvalSummary(total=0, tool_selection_accuracy=0.0, answer_correctness=0.0)

    errored = sum(1 for result in results if result.error is not None)
    tool_selection_hits = sum(1 for result in results if result.tool_selection_correct)
    answer_hits = sum(1 for result in results if result.answer_correct)
    return EvalSummary(
        total=total,
        tool_selection_accuracy=tool_selection_hits / total,
        answer_correctness=answer_hits / total,
        errored=errored,
    )


def format_report(results: list[EvalResult], summary: EvalSummary) -> str:
    """Render a human-readable report: one line per case, then a summary."""
    lines = []
    for result in results:
        tool_mark = "✓" if result.tool_selection_correct else "✗"
        answer_mark = "✓" if result.answer_correct else "✗"
        status = f"error: {result.error}" if result.error else ""
        lines.append(
            f"[tool {tool_mark}] [answer {answer_mark}] {result.case_id} "
            f"(tools called: {', '.join(result.tool_calls) or 'none'}) {status}"
        )

    lines.append("")
    lines.append(f"Total cases: {summary.total}")
    lines.append(f"Tool-selection accuracy: {summary.tool_selection_accuracy:.0%}")
    lines.append(f"Answer correctness: {summary.answer_correctness:.0%}")
    if summary.errored:
        lines.append(f"Errored: {summary.errored}")
    return "\n".join(lines)


def results_to_json(results: list[EvalResult]) -> str:
    """Serialize results for archival (evals/results.md embeds this, or similar)."""
    return json.dumps(
        [
            {
                "case_id": result.case_id,
                "prompt": result.prompt,
                "tool_calls": list(result.tool_calls),
                "final_answer": result.final_answer,
                "tool_selection_correct": result.tool_selection_correct,
                "answer_correct": result.answer_correct,
                "error": result.error,
            }
            for result in results
        ],
        indent=2,
    )
