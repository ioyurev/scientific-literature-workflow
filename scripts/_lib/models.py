"""Data models, constants, and record/text utilities."""

from __future__ import annotations

import html
import os
import re
import shlex
import sys
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

USER_AGENT = (
    "ScientificLiteratureWorkflow/1.1 (https://openalex.org; mailto:research-agent@example.org)"
)
OPENALEX_BASE = "https://api.openalex.org"
S2_BASE = "https://api.semanticscholar.org/graph/v1"
CROSSREF_BASE = "https://api.crossref.org"
ARXIV_BASE = "https://export.arxiv.org/api/query"
DATACITE_BASE = "https://api.datacite.org"
OPENAIRE_BASE = "https://api.openaire.eu/graph/v4"
OPENAIRE_AAI_TOKEN_URL = "https://services.openaire.eu/uoa-user-management/api/users/getAccessToken"  # noqa: S105  # public OAuth token endpoint URL, not a secret
OPENAIRE_OIDC_TOKEN_URL = (
    "https://aai.openaire.eu/auth/realms/openaire/protocol/openid-connect/token"  # noqa: S105  # public OIDC token endpoint URL, not a secret
)
SCHOLEXPLORER_BASE = "https://api.scholexplorer.openaire.eu/v3"
OPENCITATIONS_BASE = "https://api.opencitations.net/index/v2"
MP_SUMMARY_BASE = "https://api.materialsproject.org/materials/summary/"
MP_SUMMARY_FIELDS = (
    "material_id,formula_pretty,band_gap,is_gap_direct,"
    "formation_energy_per_atom,energy_above_hull,volume,nsites,symmetry"
)
EV_TO_KJ_PER_MOL = 96.48533212331002
WILEY_TDM_BASE = "https://api.wiley.com/onlinelibrary/tdm/v1/articles"
WILEY_DOI_PREFIXES = ("10.1002/", "10.1111/", "10.1046/", "10.1034/", "10.1351/")

S2_PAPER_FIELDS = (
    "paperId,externalIds,title,authors,year,venue,citationCount,"
    "influentialCitationCount,isOpenAccess,openAccessPdf,abstract,tldr,url"
)
S2_REF_FIELDS = (
    "intents,isInfluential,citedPaper.paperId,citedPaper.externalIds,"
    "citedPaper.title,citedPaper.authors,citedPaper.year,citedPaper.venue,"
    "citedPaper.citationCount,citedPaper.influentialCitationCount,"
    "citedPaper.isOpenAccess,citedPaper.openAccessPdf,citedPaper.abstract,"
    "citedPaper.url"
)
S2_CIT_FIELDS = (
    "intents,isInfluential,citingPaper.paperId,citingPaper.externalIds,"
    "citingPaper.title,citingPaper.authors,citingPaper.year,citingPaper.venue,"
    "citingPaper.citationCount,citingPaper.influentialCitationCount,"
    "citingPaper.isOpenAccess,citingPaper.openAccessPdf,citingPaper.abstract,"
    "citingPaper.url"
)

FIRST_INDEX = 0
LAST_INDEX = -1
MAX_OPENALEX_BATCH = 40
DEFAULT_MAX_PDF_CHARS = 15000
COMPACT_SNIPPET_CHARS = 240
SHORT_TOKEN_LEN = 3
HTTP_CACHE_TTL_SECONDS = 7 * 24 * 3600
PDF_PAGES_CACHE_VERSION = "v1"

_BYPASS_CACHE = False


def set_bypass_cache(bypass: bool) -> None:
    global _BYPASS_CACHE
    _BYPASS_CACHE = bypass


def is_bypass_cache() -> bool:
    return _BYPASS_CACHE


def _get_cache_root() -> Path:
    custom = os.environ.get("LIT_SEARCH_CACHE_DIR", "").strip()
    if custom:
        return Path(custom)
    for directory in Path(__file__).resolve().parents:
        if (directory / "SKILL.md").is_file():
            return directory / ".lit_search_cache" / "lit_search"
    return Path(tempfile.gettempdir()) / "lit_search_cache"


ATOM_NS = "{http://www.w3.org/2005/Atom}"
ARXIV_NS = "{http://arxiv.org/schemas/atom}"

DOI_RE = re.compile(r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)")
ARXIV_ID_RE = re.compile(
    r"^(?:arxiv:)?(\d{4}\.\d{4,5}(?:v\d+)?|[a-z\-]+/\d{7})$",
    re.IGNORECASE,
)
OPENALEX_ID_RE = re.compile(r"^W\d+$", re.IGNORECASE)
S2_HEX_ID_RE = re.compile(r"^[0-9a-f]{40}$", re.IGNORECASE)
YEAR_TOKEN_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
WORD_TOKEN_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]{2,}")
XML_TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")
NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "into",
        "under",
        "over",
        "between",
        "journal",
        "zeitschrift",
        "naturforsch",
        "band",
        "vol",
        "pp",
        "doi",
        "http",
        "https",
        "org",
    }
)


class Provider(StrEnum):
    ALL = "all"
    OPENALEX = "openalex"
    S2 = "s2"
    CROSSREF = "crossref"
    ARXIV = "arxiv"
    DATACITE = "datacite"
    OPENAIRE = "openaire"


class SortBy(StrEnum):
    RELEVANCE = "relevance"
    CITATIONS = "citations"
    YEAR = "year"


class GraphMode(StrEnum):
    PRIOR = "prior"
    DERIVATIVE = "derivative"
    BOTH = "both"


class OutputFormat(StrEnum):
    MARKDOWN = "markdown"
    JSON = "json"


@dataclass(frozen=True)
class PaperRecord:
    title: str
    authors: tuple[str, ...]
    year: int | None
    venue: str | None
    doi: str | None
    url: str | None
    pdf_url: str | None
    citation_count: int | None
    influential_citation_count: int | None
    is_open_access: bool
    abstract: str | None
    tldr: str | None
    source: str
    external_id: str | None
    seed_overlap: int | None = None
    query_overlap: int | None = None
    citation_intents: tuple[str, ...] = ()
    structure_ids: tuple[str, ...] = ()
    is_influential_edge: bool = False
    resolution_note: str | None = None
    volume: str | None = None
    issue: str | None = None
    pages: str | None = None
    funders: tuple[str, ...] = ()
    mp_summary: str | None = None


@dataclass(frozen=True)
class GraphResult:
    seeds: tuple[PaperRecord, ...]
    prior_works: tuple[PaperRecord, ...]
    derivative_works: tuple[PaperRecord, ...]


@dataclass(frozen=True)
class SearchParams:
    queries: tuple[str, ...]
    provider: Provider
    limit: int
    year_from: int | None
    year_to: int | None
    sort_by: SortBy
    require_terms: tuple[str, ...]
    exclude_terms: tuple[str, ...]
    author_filter: str | None
    compact: bool
    timeout: float


@dataclass(frozen=True)
class PdfPageExtract:
    page_number: int
    text: str


@dataclass(frozen=True)
class PdfTermHitSummary:
    term: str
    total_hits: int
    pages: tuple[int, ...]
    snippets: tuple[str, ...]


@dataclass(frozen=True)
class PdfExtractResult:
    source: str
    total_pages: int
    extracted_pages: tuple[PdfPageExtract, ...]
    truncated: bool
    cached_pdf_path: str | None = None
    term_summaries: tuple[PdfTermHitSummary, ...] = ()


@dataclass(frozen=True)
class ExternalPdfResolverConfig:
    """Configuration for an optional external DOI-to-PDF resolver command."""

    cmd: tuple[str, ...]
    timeout_s: float = 30.0


def parse_external_pdf_resolver_cmd(
    raw_cmd: str,
    *,
    timeout_s: float = 30.0,
) -> ExternalPdfResolverConfig | None:
    """Parse PDF_RESOLVER_CMD string into a tokenized command configuration."""
    cleaned_raw = raw_cmd.strip()
    if not cleaned_raw:
        return None
    tokens = shlex.split(cleaned_raw, posix=(os.name != "nt"))
    cleaned_tokens = tuple(tok.strip("\"'") for tok in tokens if tok.strip("\"'"))
    if not cleaned_tokens:
        return None
    return ExternalPdfResolverConfig(
        cmd=cleaned_tokens,
        timeout_s=timeout_s,
    )


def _log_warn(message: str) -> None:
    sys.stderr.write(f"[lit_search warning] {message}\n")


def _clean_text(raw: str | None) -> str | None:
    if not raw:
        return None
    unescaped = html.unescape(XML_TAG_RE.sub(" ", raw))
    cleaned = WHITESPACE_RE.sub(" ", unescaped).strip()
    return cleaned or None


def _normalize_doi(raw: str | None) -> str | None:
    if not raw:
        return None
    match = DOI_RE.search(raw.strip())
    if not match:
        return None
    return match.group(1).rstrip(".,;)").lower()


def _normalize_title_key(title: str) -> str:
    return NON_ALNUM_RE.sub("", title.lower())


def _parse_csv_terms(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    items: list[str] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if cleaned:
            items.append(cleaned)
    return tuple(items)


def _term_matches_text(term: str, haystack: str) -> bool:
    cleaned = term.strip()
    if not cleaned or not haystack:
        return False
    if len(cleaned) <= SHORT_TOKEN_LEN and cleaned.isalpha():
        word_pat = rf"\b{re.escape(cleaned)}\b"
        if re.search(word_pat, haystack, re.IGNORECASE):
            return True
        chem_pat = rf"(?<![A-Za-z]){re.escape(cleaned.capitalize())}(?![a-z])"
        return bool(re.search(chem_pat, haystack))
    return cleaned.lower() in haystack.lower()


def _record_matches_filters(
    record: PaperRecord,
    *,
    require_terms: tuple[str, ...],
    exclude_terms: tuple[str, ...],
    author_filter: str | None,
) -> bool:
    if author_filter:
        authors_joined = " ".join(record.authors).lower()
        if author_filter.strip().lower() not in authors_joined:
            return False

    haystack = " ".join(
        part for part in (record.title, record.abstract or "", record.tldr or "") if part
    )
    if require_terms and not any(_term_matches_text(term, haystack) for term in require_terms):
        return False
    return not (exclude_terms and any(_term_matches_text(term, haystack) for term in exclude_terms))


def _pick_longer_str(first: str | None, second: str | None) -> str | None:
    if first and second:
        return first if len(first) >= len(second) else second
    return first or second


def _pick_max_int(first: int | None, second: int | None) -> int | None:
    if first is not None and second is not None:
        return max(first, second)
    return first if first is not None else second


def _merge_records(primary: PaperRecord, secondary: PaperRecord) -> PaperRecord:
    sources: list[str] = []
    for token in (*primary.source.split("+"), *secondary.source.split("+")):
        if token and token not in sources:
            sources.append(token)

    intents: list[str] = []
    for intent in (*primary.citation_intents, *secondary.citation_intents):
        if intent and intent not in intents:
            intents.append(intent)

    struct_ids: list[str] = []
    for sid in (*primary.structure_ids, *secondary.structure_ids):
        if sid and sid not in struct_ids:
            struct_ids.append(sid)

    merged_funders: list[str] = []
    for f_item in (*primary.funders, *secondary.funders):
        if f_item and f_item not in merged_funders:
            merged_funders.append(f_item)

    authors = (
        primary.authors if len(primary.authors) >= len(secondary.authors) else secondary.authors
    )
    doi = primary.doi or secondary.doi
    url = f"https://doi.org/{doi}" if doi else (primary.url or secondary.url)

    return PaperRecord(
        title=primary.title if len(primary.title) >= len(secondary.title) else secondary.title,
        authors=authors,
        year=primary.year or secondary.year,
        venue=primary.venue or secondary.venue,
        doi=doi,
        url=url,
        pdf_url=primary.pdf_url or secondary.pdf_url,
        citation_count=_pick_max_int(primary.citation_count, secondary.citation_count),
        influential_citation_count=_pick_max_int(
            primary.influential_citation_count, secondary.influential_citation_count
        ),
        is_open_access=primary.is_open_access or secondary.is_open_access,
        abstract=_pick_longer_str(primary.abstract, secondary.abstract),
        tldr=primary.tldr or secondary.tldr,
        source="+".join(sources),
        external_id=primary.external_id or secondary.external_id,
        seed_overlap=_pick_max_int(primary.seed_overlap, secondary.seed_overlap),
        query_overlap=_pick_max_int(primary.query_overlap, secondary.query_overlap),
        citation_intents=tuple(intents),
        structure_ids=tuple(struct_ids),
        is_influential_edge=primary.is_influential_edge or secondary.is_influential_edge,
        resolution_note=primary.resolution_note or secondary.resolution_note,
        volume=primary.volume or secondary.volume,
        issue=primary.issue or secondary.issue,
        pages=primary.pages or secondary.pages,
        funders=tuple(merged_funders),
        mp_summary=primary.mp_summary or secondary.mp_summary,
    )


def _deduplicate_papers(records: list[PaperRecord]) -> list[PaperRecord]:
    by_key: dict[str, PaperRecord] = {}
    doi_to_key: dict[str, str] = {}
    title_to_key: dict[str, str] = {}

    for record in records:
        title_key = _normalize_title_key(record.title)
        existing_key: str | None = None
        if record.doi and record.doi in doi_to_key:
            existing_key = doi_to_key[record.doi]
        elif title_key and title_key in title_to_key:
            existing_key = title_to_key[title_key]

        if existing_key is None:
            canonical_key = f"doi:{record.doi}" if record.doi else f"title:{title_key}"
            by_key[canonical_key] = record
            if record.doi:
                doi_to_key[record.doi] = canonical_key
            if title_key:
                title_to_key[title_key] = canonical_key
        else:
            merged = _merge_records(by_key[existing_key], record)
            by_key[existing_key] = merged
            if merged.doi:
                doi_to_key[merged.doi] = existing_key
            if title_key:
                title_to_key[title_key] = existing_key

    return list(by_key.values())


def _sort_papers(
    records: list[PaperRecord],
    sort_by: SortBy,
    *,
    multi_query: bool = False,
) -> list[PaperRecord]:
    if sort_by is SortBy.CITATIONS:
        return sorted(
            records,
            key=lambda r: (r.query_overlap or 1, r.citation_count or -1, r.year or 0),
            reverse=True,
        )
    if sort_by is SortBy.YEAR:
        return sorted(
            records,
            key=lambda r: (r.year or 0, r.query_overlap or 1, r.citation_count or -1),
            reverse=True,
        )
    if multi_query:
        return sorted(
            records,
            key=lambda r: (r.query_overlap or 1, r.citation_count or -1, r.year or 0),
            reverse=True,
        )
    return records
