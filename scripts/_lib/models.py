"""Data models, constants, and foundational HTTP/record utilities."""

from __future__ import annotations

import hashlib
import html
import http.client
import inspect
import json
import os
import re
import shlex
import ssl
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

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
OPENAIRE_OIDC_TOKEN_URL = "https://aai.openaire.eu/oidc/token"  # noqa: S105  # public OIDC token endpoint URL, not a secret
SCHOLEXPLORER_BASE = "https://api.scholexplorer.openaire.eu/v3"
OPENCITATIONS_BASE = "https://api.opencitations.net/index/v2"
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
_S2_DISABLED_FOR_PROCESS = False
_WILEY_DISABLED_FOR_PROCESS = False


def set_bypass_cache(bypass: bool) -> None:
    global _BYPASS_CACHE
    _BYPASS_CACHE = bypass


def is_bypass_cache() -> bool:
    return _BYPASS_CACHE


def is_s2_disabled_for_process() -> bool:
    return _S2_DISABLED_FOR_PROCESS


def mark_s2_disabled_for_process() -> None:
    global _S2_DISABLED_FOR_PROCESS
    _S2_DISABLED_FOR_PROCESS = True


def is_wiley_disabled_for_process() -> bool:
    return _WILEY_DISABLED_FOR_PROCESS


def mark_wiley_disabled_for_process() -> None:
    global _WILEY_DISABLED_FOR_PROCESS
    _WILEY_DISABLED_FOR_PROCESS = True


def reset_process_provider_flags() -> None:
    global _S2_DISABLED_FOR_PROCESS, _WILEY_DISABLED_FOR_PROCESS
    _S2_DISABLED_FOR_PROCESS = False
    _WILEY_DISABLED_FOR_PROCESS = False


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
    oa_only: bool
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
    interactive: bool = False


def parse_external_pdf_resolver_cmd(
    raw_cmd: str,
    *,
    timeout_s: float = 30.0,
    interactive: bool = False,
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
        interactive=interactive,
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


def build_ssl_context() -> ssl.SSLContext:
    """Create a certificate-verifying SSLContext tolerant of proxy EOF on OpenSSL 3+."""
    ctx = ssl.create_default_context()
    eof_flag = getattr(ssl, "OP_IGNORE_UNEXPECTED_EOF", 0)
    if isinstance(eof_flag, int) and eof_flag:
        ctx.options |= eof_flag
    return ctx


def _parse_retry_after_seconds(exc: urllib.error.HTTPError, default_s: float) -> float:
    raw = exc.headers.get("Retry-After") if exc.headers is not None else None
    if raw:
        try:
            parsed = float(str(raw).strip())
            if parsed > 0:
                return min(parsed, 5.0)
        except ValueError:
            pass
    return min(default_s, 5.0)


def _urlopen_once(
    request: urllib.request.Request,
    *,
    timeout: float,
    ssl_ctx: ssl.SSLContext | None,
) -> Any:
    if ssl_ctx is not None and request.full_url.startswith("https://"):
        try:
            params = inspect.signature(urllib.request.urlopen).parameters
            if "context" in params:
                return urllib.request.urlopen(request, timeout=timeout, context=ssl_ctx)
        except (TypeError, ValueError):
            pass
    return urllib.request.urlopen(request, timeout=timeout)


def urlopen_read_with_retry(
    request: urllib.request.Request,
    *,
    timeout: float,
    max_attempts: int = 3,
) -> bytes:
    """Execute HTTP request via urllib with retries on 429/5xx/TLS EOF/network glitches."""
    ssl_ctx = build_ssl_context() if request.full_url.startswith("https://") else None
    for attempt in range(max_attempts):
        try:
            with _urlopen_once(request, timeout=timeout, ssl_ctx=ssl_ctx) as response:
                return bytes(response.read())
        except urllib.error.HTTPError as exc:
            is_last = attempt + 1 >= max_attempts
            if exc.code == 429 and not is_last:
                time.sleep(_parse_retry_after_seconds(exc, 1.5 * (attempt + 1)))
                continue
            if exc.code in (502, 503, 504) and not is_last:
                time.sleep(0.8 * (attempt + 1))
                continue
            raise
        except (
            urllib.error.URLError,
            ssl.SSLError,
            TimeoutError,
            http.client.HTTPException,
            OSError,
        ):
            if attempt + 1 >= max_attempts:
                raise
            time.sleep(0.7 * (attempt + 1))
    raise RuntimeError("Unreachable retry exit")


def _http_get_bytes(
    *,
    url: str,
    timeout: float,
    extra_headers: dict[str, str] | None = None,
) -> bytes | None:
    if not url.startswith(("https://", "http://")):
        raise ValueError(f"Unsupported URL scheme: {url}")
    headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if extra_headers:
        for key in extra_headers:
            headers[key] = extra_headers[key]

    is_binary_pdf_req = "application/pdf" in headers.get("Accept", "")
    cache_file: Path | None = None
    if not is_binary_pdf_req and not _BYPASS_CACHE:
        url_hash = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
        cache_file = _get_cache_root() / "http" / f"{url_hash}.bin"
        if cache_file.is_file():
            try:
                age = time.time() - cache_file.stat().st_mtime
                if age < HTTP_CACHE_TTL_SECONDS:
                    return cache_file.read_bytes()
            except OSError:
                pass

    request = urllib.request.Request(url=url, headers=headers, method="GET")
    try:
        data = urlopen_read_with_retry(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 403 and url.startswith(S2_BASE):
            if not is_s2_disabled_for_process():
                mark_s2_disabled_for_process()
                _log_warn(
                    "Semantic Scholar returned HTTP 403 (IP blocked or key required). "
                    "Disabling S2 for the rest of this run; set S2_API_KEY or run via proxy."
                )
            return None
        if exc.code == 403 and url.startswith(WILEY_TDM_BASE):
            if not is_wiley_disabled_for_process():
                mark_wiley_disabled_for_process()
                _log_warn(
                    "Wiley TDM returned HTTP 403 (check WILEY_TDM_TOKEN entitlement); "
                    "falling back to OpenAlex/OpenAIRE OA mirrors."
                )
            return None
        _log_warn(f"HTTP {exc.code} for URL: {url}")
        return None
    except (
        urllib.error.URLError,
        ssl.SSLError,
        TimeoutError,
        http.client.HTTPException,
        OSError,
    ) as exc:
        _log_warn(f"Network error for {url}: {exc}")
        return None

    if cache_file is not None and data:
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_file = cache_file.with_suffix(".tmp")
            tmp_file.write_bytes(data)
            tmp_file.replace(cache_file)
        except OSError:
            pass
    return data


def _http_get_json(
    *,
    url: str,
    timeout: float,
    extra_headers: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    raw = _http_get_bytes(url=url, timeout=timeout, extra_headers=extra_headers)
    if raw is None:
        return None
    try:
        parsed = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        _log_warn(f"Invalid JSON from {url}: {exc}")
        return None
    return parsed if isinstance(parsed, dict) else None


def _get_env_secret(*names: str) -> str:
    for name in names:
        val = os.environ.get(name, "").strip()
        if val:
            return val

    search_dirs = (Path.cwd(), *Path(__file__).resolve().parents)
    for directory in search_dirs:
        env_file = directory / ".env"
        if not env_file.is_file():
            continue
        try:
            lines = env_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for raw_line in lines:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            parts = line.split("=", maxsplit=1)
            key = parts[FIRST_INDEX].strip()
            if key.startswith("export "):
                key = key[7:].strip()
            if key in names:
                secret = parts[LAST_INDEX].strip().strip("\"'")
                if secret:
                    return secret
    return ""


def _s2_headers() -> dict[str, str]:
    api_key = _get_env_secret("S2_API_KEY")
    return {"x-api-key": api_key} if api_key else {}


def _wiley_headers() -> dict[str, str]:
    token = _get_env_secret("WILEY_TDM_TOKEN", "WILEY_TDM_CLIENT_TOKEN")
    return {"Wiley-TDM-Client-Token": token} if token else {}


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
