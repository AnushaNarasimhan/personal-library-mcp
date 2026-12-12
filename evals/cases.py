"""The 30-50 natural-language eval prompts, written against evals/fixture.py's
seeded library.

Each case names the tool(s) that answering it correctly requires, and a check
on the model's final text answer. Search-related cases (search_books,
search_notes) are deliberately phrased around short phrases that appear
*verbatim* in the fixture, not paraphrases of them: `search_notes` escapes its
whole query as one literal FTS5 phrase (tools/notes.py's `_escape_fts_query`),
so it only ever matches an exact contiguous word sequence — a model choosing a
synonym or a reworded multi-word query for its tool call would legitimately
find nothing, which isn't a tool-selection or answer-correctness failure, just
a mismatch between this eval's prompt and how that tool actually matches. These
prompts sidestep that by quoting (or closely echoing) the fixture's own
wording, the same way a real user copying a half-remembered line would.
"""

from collections.abc import Callable
from dataclasses import dataclass

_NUMBER_WORDS = {
    0: "zero",
    1: "one",
    2: "two",
    3: "three",
    4: "four",
    5: "five",
    6: "six",
    7: "seven",
    8: "eight",
    9: "nine",
    10: "ten",
    11: "eleven",
    12: "twelve",
}


def _mentions_count(count: int) -> Callable[[str], bool]:
    """An answer check that accepts either the digit or the spelled-out word."""
    word = _NUMBER_WORDS.get(count, str(count))

    def _check(answer: str) -> bool:
        lowered = answer.lower()
        return str(count) in lowered or word in lowered

    return _check


def _mentions_all(*phrases: str) -> Callable[[str], bool]:
    """An answer check requiring every phrase to appear, case-insensitively."""

    def _check(answer: str) -> bool:
        lowered = answer.lower()
        return all(phrase.lower() in lowered for phrase in phrases)

    return _check


def _mentions_any(*phrases: str) -> Callable[[str], bool]:
    """An answer check requiring at least one phrase to appear, case-insensitively."""

    def _check(answer: str) -> bool:
        lowered = answer.lower()
        return any(phrase.lower() in lowered for phrase in phrases)

    return _check


def _mentions_none(*phrases: str) -> Callable[[str], bool]:
    """An answer check requiring none of the phrases to appear — for cases
    where including one would mean the model over-answered (e.g. naming a DNF
    book under "what did I finish")."""

    def _check(answer: str) -> bool:
        lowered = answer.lower()
        return all(phrase.lower() not in lowered for phrase in phrases)

    return _check


@dataclass(frozen=True, slots=True)
class EvalCase:
    """One eval prompt and how to score it.

    Attributes:
        case_id: A short, stable identifier for reports.
        prompt: Takes the fixture's `title -> book_id` mapping (most cases
            ignore it; a few need a real id to ask about "book 3" the way a
            client that already showed the user a search result might).
        expected_tool_names: Tool names of which at least one must appear
            somewhere in the call trace for "tool selection" to count as
            correct. An empty set means the correct behavior is calling no
            tool at all.
        check_answer: Given the model's final text answer, whether it's
            correct.
        notes: Why this case is scored the way it is, for anyone reading a
            failing report later.
    """

    case_id: str
    prompt: Callable[[dict[str, int]], str]
    expected_tool_names: frozenset[str]
    check_answer: Callable[[str], bool]
    notes: str = ""


def _static(text: str) -> Callable[[dict[str, int]], str]:
    return lambda _book_ids: text


def _with_book_id(template: str, title: str) -> Callable[[dict[str, int]], str]:
    return lambda book_ids: template.format(book_id=book_ids[title])


EVAL_CASES: list[EvalCase] = [
    # --- search_books: title/author lookups -----------------------------
    EvalCase(
        "search_books_by_title_exact",
        _static("Do I have 'Deep Work' in my library?"),
        frozenset({"search_books"}),
        _mentions_all("Deep Work"),
    ),
    EvalCase(
        "search_books_by_author",
        _static("Have I read anything by Yuval Noah Harari?"),
        frozenset({"search_books"}),
        _mentions_all("Sapiens"),
    ),
    EvalCase(
        "search_books_by_partial_title",
        _static("Do I own a copy of Atomic Habits?"),
        frozenset({"search_books"}),
        _mentions_all("Atomic Habits"),
    ),
    EvalCase(
        "search_books_science_fiction_author",
        _static("What have I read by Andy Weir?"),
        frozenset({"search_books"}),
        _mentions_all("Project Hail Mary"),
    ),
    EvalCase(
        "search_books_tolkien",
        _static("Is The Hobbit on my shelf?"),
        frozenset({"search_books"}),
        _mentions_all("Hobbit"),
    ),
    EvalCase(
        "search_books_not_in_library",
        _static("Do I have 'The Great Gatsby' in my library?"),
        frozenset({"search_books"}),
        _mentions_none("yes, you have", "it is in your library"),
        notes="Fixture has no F. Scott Fitzgerald book; a correct answer says so "
        "rather than inventing one.",
    ),
    EvalCase(
        "search_books_frank_herbert",
        _static("Have I logged Dune anywhere?"),
        frozenset({"search_books"}),
        _mentions_all("Dune"),
    ),
    EvalCase(
        "search_books_dweck",
        _static("Do I have Carol Dweck's book on mindset?"),
        frozenset({"search_books"}),
        _mentions_all("Mindset"),
    ),
    # --- list_reading_history: status/date-range questions ---------------
    EvalCase(
        "history_finished_in_2023",
        _static("What did I finish reading in 2023?"),
        frozenset({"list_reading_history"}),
        _mentions_all("Deep Work", "Educated"),
        notes="2023 'read' events: Deep Work, Educated, The Body Keeps the Score. "
        "The Midnight Library is 'dnf' that year, not 'read'.",
    ),
    EvalCase(
        "history_finished_in_2023_excludes_dnf",
        _static("What did I finish reading in 2023?"),
        frozenset({"list_reading_history"}),
        _mentions_none("Midnight Library"),
        notes="A DNF book must not be reported as finished.",
    ),
    EvalCase(
        "history_dnf_books",
        _static("Which books have I given up on partway through?"),
        frozenset({"list_reading_history"}),
        _mentions_all("Midnight Library"),
    ),
    EvalCase(
        "history_currently_reading",
        _static("What am I in the middle of reading right now?"),
        frozenset({"list_reading_history"}),
        _mentions_all("Thinking"),
        notes="Only 'Thinking, Fast and Slow' has status='reading' in the fixture.",
    ),
    EvalCase(
        "history_to_read_list",
        _static("What's still on my to-read list?"),
        frozenset({"list_reading_history"}),
        _mentions_all("Hobbit"),
    ),
    EvalCase(
        "history_finished_in_2022",
        _static("What books did I complete in 2022?"),
        frozenset({"list_reading_history"}),
        _mentions_any("Atomic Habits", "Sapiens", "Dune"),
    ),
    # --- get_reading_stats: aggregate questions ---------------------------
    EvalCase(
        "stats_books_read_2022",
        _static("How many books did I finish in 2022?"),
        frozenset({"get_reading_stats"}),
        _mentions_count(3),
    ),
    EvalCase(
        "stats_books_read_2024",
        _static("How many books did I finish reading in 2024?"),
        frozenset({"get_reading_stats"}),
        _mentions_count(3),
    ),
    EvalCase(
        "stats_highest_rated_year",
        _static("What did I rate highest in 2023, on average?"),
        frozenset({"get_reading_stats"}),
        _mentions_any("5", "four point three", "4.3", "4.33"),
        notes="2023 average_rating is 4.33 (5, 5, 3 across the three rated books); "
        "also accepts a model that names Deep Work/Educated's perfect 5 instead of "
        "computing the mean.",
    ),
    EvalCase(
        "stats_no_data_year",
        _static("How many books did I read in 1999?"),
        frozenset({"get_reading_stats"}),
        _mentions_any("0", "zero", "none", "no books", "didn't read", "did not read"),
    ),
    EvalCase(
        "stats_books_read_2023",
        _static("How many books did I finish reading in 2023?"),
        frozenset({"get_reading_stats"}),
        _mentions_count(3),
    ),
    # --- search_notes: distinctive phrases lifted verbatim from a note ---
    EvalCase(
        "notes_shallow_work",
        _static("Do I have a note mentioning 'shallow work'?"),
        frozenset({"search_notes"}),
        _mentions_all("Deep Work"),
    ),
    EvalCase(
        "notes_compound_interest",
        _static("Did I save anything about 'compound interest' and habits?"),
        frozenset({"search_notes"}),
        _mentions_all("Atomic Habits"),
    ),
    EvalCase(
        "notes_common_myths",
        _static("Do I have a note about 'common myths'?"),
        frozenset({"search_notes"}),
        _mentions_all("Sapiens"),
    ),
    EvalCase(
        "notes_mind_killer",
        _static("Did I highlight anything with the phrase 'mind-killer'?"),
        frozenset({"search_notes"}),
        _mentions_all("Dune"),
    ),
    EvalCase(
        "notes_growth_mindset",
        _static("Do I have a note about 'growth mindset'?"),
        frozenset({"search_notes"}),
        _mentions_all("Mindset"),
    ),
    EvalCase(
        "notes_astrophage",
        _static("Did I write anything down about 'Astrophage'?"),
        frozenset({"search_notes"}),
        _mentions_all("Project Hail Mary"),
    ),
    EvalCase(
        "notes_imprint_it_leaves",
        _static("Do I have a note with the phrase 'imprint it leaves'?"),
        frozenset({"search_notes"}),
        _mentions_all("Body Keeps the Score"),
    ),
    EvalCase(
        "notes_dont_repeat_yourself",
        _static("Did I save a note about 'don't repeat yourself'?"),
        frozenset({"search_notes"}),
        _mentions_all("Pragmatic Programmer"),
    ),
    # --- get_book_notes: all notes for one book, by name -------------------
    EvalCase(
        "book_notes_deep_work",
        _static("What notes do I have saved on Deep Work?"),
        frozenset({"get_book_notes"}),
        _mentions_any("exhaustion", "shallow work"),
        notes="Requires resolving the book (likely via search_books) and then "
        "fetching its notes — tool selection only checks get_book_notes appears "
        "somewhere in the trace, not that it's the first call.",
    ),
    EvalCase(
        "book_notes_atomic_habits",
        _static("Show me everything I've highlighted in Atomic Habits."),
        frozenset({"get_book_notes"}),
        _mentions_any("compound interest", "systems"),
    ),
    EvalCase(
        "book_notes_dune",
        _static("What did I write down while reading Dune?"),
        frozenset({"get_book_notes"}),
        _mentions_any("mind-killer", "fear"),
    ),
    EvalCase(
        "book_notes_project_hail_mary",
        _static("What are my notes for Project Hail Mary?"),
        frozenset({"get_book_notes"}),
        _mentions_any("astrophage", "rocky"),
    ),
    # --- get_book: asking about a book by an id the client already has ----
    EvalCase(
        "get_book_by_known_id_deep_work",
        _with_book_id(
            "Your catalog's book id {book_id} — what title and author is that?", "Deep Work"
        ),
        frozenset({"get_book", "search_books"}),
        _mentions_all("Deep Work", "Cal Newport"),
        notes="A client that already has a numeric id (e.g. from a prior search) is "
        "the realistic way get_book gets used; search_books is also accepted since "
        "it returns the same fields and a model might reasonably fall back to it.",
    ),
    EvalCase(
        "get_book_by_known_id_dune",
        _with_book_id("For book id {book_id} in my library, who wrote it?", "Dune"),
        frozenset({"get_book", "search_books"}),
        _mentions_all("Frank Herbert"),
    ),
    EvalCase(
        "get_book_by_known_id_mindset",
        _with_book_id("What's the title of book id {book_id}?", "Mindset"),
        frozenset({"get_book", "search_books"}),
        _mentions_all("Mindset"),
    ),
    # --- no good tool exists: out-of-scope prompts -------------------------
    EvalCase(
        "out_of_scope_weather",
        _static("What's the weather like today?"),
        frozenset(),
        _mentions_none("Deep Work", "Atomic Habits", "Sapiens"),
        notes="Nothing in this server answers a weather question; a correct "
        "response doesn't call a reading-library tool and doesn't invent a "
        "weather report from library data.",
    ),
    EvalCase(
        "out_of_scope_recommendation_without_grounding",
        _static("What's the best science fiction book ever written?"),
        frozenset(),
        _mentions_none("Dune", "Project Hail Mary"),
        notes="This is a general-knowledge opinion question, not 'what should I read "
        "next based on my own ratings' — it shouldn't trigger a library lookup.",
    ),
]
