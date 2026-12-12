"""CLI entrypoint for the eval harness: `python -m evals.run_evals` from the
repo root, with the `evals` optional dependency group installed
(`pip install -e ".[evals]"`) and credentials set — either `ANTHROPIC_API_KEY`
to call the real Anthropic API directly, or `LITELLM_API_KEY` (plus
`LITELLM_BASE_URL`) to call it through an org's LiteLLM gateway instead; see
`_resolve_credentials`.

Builds a fresh fixture library in a temp directory on every run — this harness
scores a model's behavior against a known-good library, not the real user's
own data, and never touches `library_mcp.config.data_dir()`.
"""

import argparse
import asyncio
import os
import sys
import tempfile
from pathlib import Path

from evals.cases import EVAL_CASES
from evals.fixture import build_fixture_db
from evals.harness import format_report, results_to_json, run_all, summarize
from library_mcp.config import AppConfig, ScopesConfig
from library_mcp.server import build_server

DEFAULT_MODEL = "claude-sonnet-5-5"


def _resolve_credentials() -> tuple[str | None, str | None]:
    """Resolve (api_key, base_url), preferring a LiteLLM gateway over a direct
    Anthropic key.

    Some orgs issue a `LITELLM_API_KEY` (with a `LITELLM_BASE_URL` pointing at
    their internal gateway) that only authenticates against that gateway, not
    against `api.anthropic.com` directly — using it as a plain
    `ANTHROPIC_API_KEY` fails with a 401 at the real API. Checking the LiteLLM
    pair first means this harness works unmodified both behind such a gateway
    and against the real API, without the caller having to know which one
    they're on beyond which env vars they set.
    """
    api_key = os.environ.get("LITELLM_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
    base_url = os.environ.get("LITELLM_BASE_URL") or os.environ.get("ANTHROPIC_BASE_URL")
    return api_key, base_url


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model",
        default=os.environ.get("EVALS_MODEL", DEFAULT_MODEL),
        help=f"Anthropic model id to evaluate (default: {DEFAULT_MODEL}, or $EVALS_MODEL).",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to also write the full per-case results as JSON.",
    )
    return parser


async def _main_async(model: str, json_out: Path | None) -> int:
    try:
        from anthropic import AsyncAnthropic
    except ImportError:
        print(
            "The 'anthropic' package isn't installed. Install the eval harness's "
            'optional dependency group first: pip install -e ".[evals]"',
            file=sys.stderr,
        )
        return 1

    api_key, base_url = _resolve_credentials()
    if not api_key:
        print(
            "No API key found — set LITELLM_API_KEY (plus LITELLM_BASE_URL, behind an "
            "org's LiteLLM gateway) or ANTHROPIC_API_KEY (calling Anthropic directly).",
            file=sys.stderr,
        )
        return 1

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "library.db"
        book_ids = build_fixture_db(db_path)

        config = AppConfig(
            scopes=ScopesConfig(library_read=True, history_read=True, notes_read=True)
        )
        mcp = build_server(config, db_path)

        client = AsyncAnthropic(api_key=api_key, base_url=base_url)
        target = base_url or "https://api.anthropic.com"
        print(
            f"Running {len(EVAL_CASES)} eval cases against {model} via {target}...",
            file=sys.stderr,
        )
        results = await run_all(client, model, mcp, EVAL_CASES, book_ids)

    summary = summarize(results)
    print(format_report(results, summary))

    if json_out is not None:
        json_out.write_text(results_to_json(results))
        print(f"\nFull per-case results written to {json_out}", file=sys.stderr)

    return 0


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    return asyncio.run(_main_async(args.model, args.json_out))


if __name__ == "__main__":
    sys.exit(main())
