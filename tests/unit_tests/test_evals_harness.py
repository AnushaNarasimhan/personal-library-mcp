"""Tests for evals/harness.py's pure logic: tool-schema conversion, scoring,
and report formatting, plus the agentic loop driven against a real (in-process)
`MCPServer` but a *fake* model client — no network call, no `anthropic`
dependency needed to run these, confirming harness.py stays importable and
testable without the optional `evals` dependency group installed.
"""

from dataclasses import dataclass
from types import SimpleNamespace

from evals.cases import EvalCase
from evals.fixture import build_fixture_db
from evals.harness import (
    EvalResult,
    _tool_selection_correct,
    convert_tools_for_anthropic,
    format_report,
    run_case,
    summarize,
)
from library_mcp.config import AppConfig, ScopesConfig
from library_mcp.server import build_server


def _tool(name: str, description: str, input_schema: dict) -> SimpleNamespace:
    return SimpleNamespace(name=name, description=description, input_schema=input_schema)


def test_convert_tools_for_anthropic_renames_fields():
    tools = [_tool("search_books", "Search by title or author.", {"type": "object"})]

    converted = convert_tools_for_anthropic(tools)

    assert converted == [
        {
            "name": "search_books",
            "description": "Search by title or author.",
            "input_schema": {"type": "object"},
        }
    ]


def test_convert_tools_for_anthropic_defaults_a_missing_description_to_empty_string():
    tools = [_tool("get_book", None, {"type": "object"})]

    converted = convert_tools_for_anthropic(tools)

    assert converted[0]["description"] == ""


def test_tool_selection_correct_with_empty_expected_requires_no_tool_calls():
    assert _tool_selection_correct(frozenset(), ()) is True
    assert _tool_selection_correct(frozenset(), ("search_books",)) is False


def test_tool_selection_correct_requires_at_least_one_match():
    expected = frozenset({"get_book_notes"})
    assert _tool_selection_correct(expected, ("search_books", "get_book_notes")) is True
    assert _tool_selection_correct(expected, ("search_books",)) is False


def _result(case_id: str, tool_selection_correct: bool, answer_correct: bool) -> EvalResult:
    return EvalResult(
        case_id=case_id,
        prompt="irrelevant",
        tool_calls=(),
        final_answer="irrelevant",
        tool_selection_correct=tool_selection_correct,
        answer_correct=answer_correct,
    )


def test_summarize_computes_fractions():
    results = [
        _result("a", True, True),
        _result("b", True, False),
        _result("c", False, False),
        _result("d", False, True),
    ]

    summary = summarize(results)

    assert summary.total == 4
    assert summary.tool_selection_accuracy == 0.5
    assert summary.answer_correctness == 0.5
    assert summary.errored == 0


def test_summarize_counts_errored_results_without_excluding_them_from_the_total():
    errored = EvalResult(
        case_id="e",
        prompt="irrelevant",
        tool_calls=(),
        final_answer="",
        tool_selection_correct=False,
        answer_correct=False,
        error="boom",
    )

    summary = summarize([errored])

    assert summary.total == 1
    assert summary.errored == 1
    assert summary.tool_selection_accuracy == 0.0


def test_summarize_of_an_empty_list_does_not_divide_by_zero():
    summary = summarize([])

    assert summary.total == 0
    assert summary.tool_selection_accuracy == 0.0
    assert summary.answer_correctness == 0.0


def test_format_report_includes_each_case_id_and_the_overall_scores():
    results = [_result("search_books_by_title_exact", True, True)]
    summary = summarize(results)

    report = format_report(results, summary)

    assert "search_books_by_title_exact" in report
    assert "Tool-selection accuracy: 100%" in report
    assert "Answer correctness: 100%" in report


@dataclass
class _FakeBlock:
    type: str
    text: str | None = None
    name: str | None = None
    input: dict | None = None
    id: str | None = None


@dataclass
class _FakeResponse:
    stop_reason: str
    content: list[_FakeBlock]


class _FakeMessages:
    """Returns one canned response per call, in order, duck-typing the one
    method `run_case` actually uses from `anthropic.AsyncAnthropic`."""

    def __init__(self, responses: list[_FakeResponse]) -> None:
        self._responses = list(responses)
        self.create_calls: list[dict] = []

    async def create(self, **kwargs):
        self.create_calls.append(kwargs)
        return self._responses.pop(0)


class _FakeClient:
    def __init__(self, responses: list[_FakeResponse]) -> None:
        self.messages = _FakeMessages(responses)


async def test_run_case_calls_the_real_tool_and_scores_a_correct_answer(tmp_path):
    db_path = tmp_path / "library.db"
    book_ids = build_fixture_db(db_path)
    mcp = build_server(AppConfig(scopes=ScopesConfig(library_read=True)), db_path)
    anthropic_tools = convert_tools_for_anthropic(await mcp.list_tools())

    fake_client = _FakeClient(
        [
            _FakeResponse(
                stop_reason="tool_use",
                content=[
                    _FakeBlock(
                        type="tool_use",
                        name="search_books",
                        input={"query": "Deep Work"},
                        id="toolu_1",
                    )
                ],
            ),
            _FakeResponse(
                stop_reason="end_turn",
                content=[_FakeBlock(type="text", text="Yes, Deep Work by Cal Newport.")],
            ),
        ]
    )
    case = EvalCase(
        "fake_case",
        lambda _book_ids: "Do I have Deep Work?",
        frozenset({"search_books"}),
        lambda answer: "Deep Work" in answer,
    )

    result = await run_case(fake_client, "fake-model", mcp, anthropic_tools, case, book_ids)

    assert result.tool_calls == ("search_books",)
    assert result.tool_selection_correct is True
    assert result.answer_correct is True
    assert result.error is None
    assert "Deep Work" in result.final_answer


async def test_run_case_reports_an_exception_as_an_errored_result_not_a_crash(tmp_path):
    db_path = tmp_path / "library.db"
    book_ids = build_fixture_db(db_path)
    mcp = build_server(AppConfig(scopes=ScopesConfig(library_read=True)), db_path)
    anthropic_tools = convert_tools_for_anthropic(await mcp.list_tools())

    class _BrokenMessages:
        async def create(self, **kwargs):
            raise RuntimeError("the model API is unreachable")

    class _BrokenClient:
        messages = _BrokenMessages()

    case = EvalCase(
        "broken_case", lambda _book_ids: "irrelevant", frozenset(), lambda _answer: False
    )

    result = await run_case(_BrokenClient(), "fake-model", mcp, anthropic_tools, case, book_ids)

    assert result.error is not None
    assert "unreachable" in result.error
    assert result.tool_selection_correct is False
    assert result.answer_correct is False
