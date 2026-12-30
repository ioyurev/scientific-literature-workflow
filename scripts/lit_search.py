# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "pypdf>=4.0.0",
# ]
# ///
"""Unified CLI entrypoint for scientific literature search, citation graphs, and OA PDF text.

Queries open scholarly APIs (OpenAlex, Semantic Scholar, Crossref, arXiv) without
requiring proprietary SaaS interfaces or interactive browser workflows.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib.book_client import add_book_subparsers, dispatch_book_command
from _lib.citation_resolver import run_paper_lookup
from _lib.graph import run_graph
from _lib.http_client import _get_env_secret
from _lib.models import (
    DEFAULT_MAX_PDF_CHARS,
    GraphMode,
    OutputFormat,
    Provider,
    SearchParams,
    SortBy,
    _parse_csv_terms,
    parse_external_pdf_resolver_cmd,
    set_bypass_cache,
)
from _lib.mp_client import lookup_mp_materials
from _lib.pdf_reader import run_pdf_text
from _lib.providers import run_search
from _lib.render import (
    _emit_output,
    _render_graph_markdown,
    _render_mp_markdown,
    _render_pdf_extract_markdown,
    _render_records_markdown,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lit_search.py",
        description=(
            "Search scholarly databases (OpenAlex, Semantic Scholar, Crossref, arXiv, OpenAIRE), "
            "verify DOIs/citations, expand citation graphs, and read Open Access PDFs."
        ),
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    search_p = subparsers.add_parser(
        "search",
        help="Single or multi-query search across scholarly databases with filtering.",
    )
    search_p.add_argument(
        "queries",
        nargs="+",
        help="One or more keyword search queries (avoid boolean operators/quotes).",
    )
    search_p.add_argument(
        "--source",
        type=Provider,
        choices=list(Provider),
        default=Provider.ALL,
        help="Database provider to query (default: all).",
    )
    search_p.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Maximum number of deduplicated results (default: 10).",
    )
    search_p.add_argument("--year-from", type=int, default=None, help="Start publication year.")
    search_p.add_argument("--year-to", type=int, default=None, help="End publication year.")
    search_p.add_argument(
        "--sort",
        type=SortBy,
        choices=list(SortBy),
        default=SortBy.RELEVANCE,
        help="Sort order (default: relevance).",
    )
    search_p.add_argument(
        "--require-terms",
        type=str,
        default=None,
        help="Comma-separated terms; keep records matching at least one term.",
    )
    search_p.add_argument(
        "--exclude-terms",
        type=str,
        default=None,
        help="Comma-separated terms; drop records matching any excluded term.",
    )
    search_p.add_argument(
        "--author",
        type=str,
        default=None,
        help="Filter results by author surname substring.",
    )
    search_p.add_argument(
        "--compact",
        action="store_true",
        help="Emit compact cards without full-length abstracts.",
    )
    search_p.add_argument(
        "--format",
        dest="output_format",
        type=OutputFormat,
        choices=list(OutputFormat),
        default=OutputFormat.MARKDOWN,
        help="Output format: markdown or json (default: markdown).",
    )
    search_p.add_argument("--output", type=Path, default=None, help="Write output to file.")
    search_p.add_argument(
        "--no-cache",
        action="store_true",
        help="Bypass local disk cache in .lit_search_cache/lit_search/.",
    )
    search_p.add_argument("--timeout", type=float, default=20.0, help="HTTP timeout in seconds.")

    paper_p = subparsers.add_parser(
        "paper",
        help="Fetch metadata by DOI/ID or resolve a bibliographic string, with DOI typo checking.",
    )
    paper_p.add_argument(
        "identifiers",
        nargs="+",
        help="DOIs, arXiv/OpenAlex/S2 IDs, or free-text bibliographic citations.",
    )
    paper_p.add_argument(
        "--verify",
        type=str,
        default=None,
        help="Expected author/year/title tokens to detect DOI collisions or typos.",
    )
    paper_p.add_argument(
        "--datasets",
        action="store_true",
        help="Also fetch linked research datasets and crystal structures (CCDC/Zenodo) via DataCite.",
    )
    paper_p.add_argument(
        "--source",
        type=Provider,
        choices=list(Provider),
        default=Provider.ALL,
        help="Database provider to query (default: all).",
    )
    paper_p.add_argument(
        "--format",
        dest="output_format",
        type=OutputFormat,
        choices=list(OutputFormat),
        default=OutputFormat.MARKDOWN,
        help="Output format: markdown or json (default: markdown).",
    )
    paper_p.add_argument("--output", type=Path, default=None, help="Write output to file.")
    paper_p.add_argument(
        "--no-cache",
        action="store_true",
        help="Bypass local disk cache in .lit_search_cache/lit_search/.",
    )
    paper_p.add_argument("--timeout", type=float, default=20.0, help="HTTP timeout in seconds.")

    graph_p = subparsers.add_parser(
        "graph",
        help="Build citation graph (Prior foundational works and Derivative citing works) from seed DOIs/IDs.",
    )
    graph_p.add_argument(
        "seeds",
        nargs="+",
        help="One or more seed DOIs or article identifiers.",
    )
    graph_p.add_argument(
        "--mode",
        type=GraphMode,
        choices=list(GraphMode),
        default=GraphMode.BOTH,
        help="Graph expansion mode: prior, derivative, or both (default: both).",
    )
    graph_p.add_argument(
        "--limit",
        type=int,
        default=15,
        help="Maximum number of works per graph direction (default: 15).",
    )
    graph_p.add_argument(
        "--format",
        dest="output_format",
        type=OutputFormat,
        choices=list(OutputFormat),
        default=OutputFormat.MARKDOWN,
        help="Output format: markdown or json (default: markdown).",
    )
    graph_p.add_argument("--output", type=Path, default=None, help="Write output to file.")
    graph_p.add_argument(
        "--no-cache",
        action="store_true",
        help="Bypass local disk cache in .lit_search_cache/lit_search/.",
    )
    graph_p.add_argument("--timeout", type=float, default=20.0, help="HTTP timeout in seconds.")

    pdf_p = subparsers.add_parser(
        "pdf-text",
        help=(
            "Extract full text from a DOI (preferred for external papers), "
            "direct OA PDF URL, or local PDF path (invoke via uv run --script)."
        ),
    )
    pdf_p.add_argument(
        "source",
        help=(
            "DOI (enables OA mirrors, Wiley TDM, PDF_RESOLVER_CMD, and DOI cache), "
            "direct PDF URL, or local file path."
        ),
    )
    pdf_p.add_argument(
        "--pages",
        type=str,
        default=None,
        help="Page range specification, e.g. '1-5' or '1-3,7' (1-based).",
    )
    pdf_p.add_argument(
        "--query",
        type=str,
        default=None,
        help="Comma-separated terms; keep only pages containing at least one term.",
    )
    pdf_p.add_argument(
        "--max-chars",
        type=int,
        default=DEFAULT_MAX_PDF_CHARS,
        help=f"Maximum total characters to emit (default: {DEFAULT_MAX_PDF_CHARS}).",
    )
    pdf_p.add_argument(
        "--format",
        dest="output_format",
        type=OutputFormat,
        choices=list(OutputFormat),
        default=OutputFormat.MARKDOWN,
        help="Output format: markdown or json (default: markdown).",
    )
    pdf_p.add_argument("--output", type=Path, default=None, help="Write output to file.")
    pdf_p.add_argument(
        "--no-cache",
        action="store_true",
        help="Bypass local disk cache in .lit_search_cache/lit_search/.",
    )
    pdf_p.add_argument("--timeout", type=float, default=30.0, help="HTTP timeout in seconds.")

    mp_p = subparsers.add_parser(
        "mp",
        help="Query Materials Project Summary API (requires MP_API_KEY in env or .env).",
    )
    mp_p.add_argument(
        "targets",
        nargs="+",
        help="Chemical formulas (e.g. 'Sm10S19', 'Sm2(SO4)3') or MP material IDs (e.g. 'mp-aaaaappe').",
    )
    mp_p.add_argument(
        "--expect-formula",
        type=str,
        default=None,
        help="Verify legacy mp-* ID against expected formula and fall back to formula search on mismatch.",
    )
    mp_p.add_argument(
        "--format",
        dest="output_format",
        type=OutputFormat,
        choices=list(OutputFormat),
        default=OutputFormat.MARKDOWN,
        help="Output format: markdown or json (default: markdown).",
    )
    mp_p.add_argument("--output", type=Path, default=None, help="Write output to file.")
    mp_p.add_argument(
        "--no-cache",
        action="store_true",
        help="Bypass local disk cache in .lit_search_cache/lit_search/.",
    )
    mp_p.add_argument("--timeout", type=float, default=20.0, help="HTTP timeout in seconds.")

    add_book_subparsers(subparsers)
    return parser


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, io.UnsupportedOperation):
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

    parser = _build_parser()
    args = parser.parse_args()
    set_bypass_cache(bool(getattr(args, "no_cache", False)))

    if args.subcommand == "search":
        params = SearchParams(
            queries=tuple(args.queries),
            provider=args.source,
            limit=args.limit,
            year_from=args.year_from,
            year_to=args.year_to,
            sort_by=args.sort,
            require_terms=_parse_csv_terms(args.require_terms),
            exclude_terms=_parse_csv_terms(args.exclude_terms),
            author_filter=args.author,
            compact=args.compact,
            timeout=args.timeout,
        )
        records = run_search(params)
        if args.output_format is OutputFormat.JSON:
            rendered = json.dumps([asdict(r) for r in records], ensure_ascii=False, indent=2)
        else:
            heading = f"Search Results: {' | '.join(params.queries)}"
            rendered = _render_records_markdown(heading, records, compact=params.compact)
        _emit_output(rendered, args.output)
        return

    if args.subcommand == "paper":
        records = run_paper_lookup(
            identifiers=args.identifiers,
            provider=args.source,
            verify_text=args.verify,
            include_datasets=args.datasets,
            timeout=args.timeout,
        )
        if args.output_format is OutputFormat.JSON:
            rendered = json.dumps([asdict(r) for r in records], ensure_ascii=False, indent=2)
        else:
            rendered = _render_records_markdown("Paper Lookup & Resolution Results", records)
        _emit_output(rendered, args.output)
        return

    if args.subcommand == "graph":
        graph = run_graph(
            seeds=args.seeds,
            mode=args.mode,
            limit=args.limit,
            timeout=args.timeout,
        )
        if args.output_format is OutputFormat.JSON:
            rendered = json.dumps(asdict(graph), ensure_ascii=False, indent=2)
        else:
            rendered = _render_graph_markdown(graph, args.mode)
        _emit_output(rendered, args.output)
        return

    if args.subcommand == "pdf-text":
        resolver_config = parse_external_pdf_resolver_cmd(
            _get_env_secret("PDF_RESOLVER_CMD"),
            timeout_s=args.timeout,
        )
        pdf_result = run_pdf_text(
            source=args.source,
            pages_spec=args.pages,
            query_terms=_parse_csv_terms(args.query),
            max_chars=args.max_chars,
            timeout=args.timeout,
            external_resolver_config=resolver_config,
        )
        if args.output_format is OutputFormat.JSON:
            rendered = json.dumps(asdict(pdf_result), ensure_ascii=False, indent=2)
        else:
            rendered = _render_pdf_extract_markdown(pdf_result)
        _emit_output(rendered, args.output)
        return

    if args.subcommand == "mp":
        mp_records = lookup_mp_materials(
            args.targets,
            expect_formula=args.expect_formula,
            timeout=args.timeout,
        )
        rendered = (
            json.dumps([asdict(r) for r in mp_records], ensure_ascii=False, indent=2)
            if args.output_format is OutputFormat.JSON
            else _render_mp_markdown(mp_records)
        )
        _emit_output(rendered, args.output)
        return

    if dispatch_book_command(args):
        return


if __name__ == "__main__":
    main()
