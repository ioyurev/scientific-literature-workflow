"""Scholarly database providers, bibliographic resolution, and graph expansion."""

from __future__ import annotations

import json
import re
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from typing import Any

from _lib.models import (
    ARXIV_BASE,
    ARXIV_ID_RE,
    ARXIV_NS,
    ATOM_NS,
    CROSSREF_BASE,
    DOI_RE,
    FIRST_INDEX,
    LAST_INDEX,
    MAX_OPENALEX_BATCH,
    OPENALEX_BASE,
    OPENALEX_ID_RE,
    OPENCITATIONS_BASE,
    S2_BASE,
    S2_CIT_FIELDS,
    S2_HEX_ID_RE,
    S2_PAPER_FIELDS,
    S2_REF_FIELDS,
    STOPWORDS,
    WORD_TOKEN_RE,
    YEAR_TOKEN_RE,
    GraphMode,
    GraphResult,
    PaperRecord,
    Provider,
    SearchParams,
    SortBy,
    _clean_text,
    _deduplicate_papers,
    _http_get_bytes,
    _http_get_json,
    _log_warn,
    _merge_records,
    _normalize_doi,
    _normalize_title_key,
    _record_matches_filters,
    _s2_headers,
    _sort_papers,
)
from _lib.render import _format_author_label

from .datacite_client import (
    _lookup_datacite_single,
    _search_datacite_single,
    find_related_datacite_datasets,
)
from .openaire_client import (
    has_openaire_credentials,
    lookup_openaire_paper,
    lookup_scholexplorer_links,
    search_openaire,
)


def _reconstruct_openalex_abstract(inverted: dict[str, Any] | None) -> str | None:
    if not inverted or not isinstance(inverted, dict):
        return None
    position_map: dict[int, str] = {}
    for word in inverted:
        positions = inverted[word]
        if isinstance(positions, list):
            for pos in positions:
                if isinstance(pos, int):
                    position_map[pos] = word
    if not position_map:
        return None
    ordered_words = [position_map[pos] for pos in sorted(position_map)]
    return _clean_text(" ".join(ordered_words))


def _parse_openalex_work(item: dict[str, Any]) -> PaperRecord | None:
    title = _clean_text(item.get("title") or item.get("display_name"))
    if not title:
        return None

    authors: list[str] = []
    authorships = item.get("authorships")
    if isinstance(authorships, list):
        for auth in authorships:
            if isinstance(auth, dict):
                author_obj = auth.get("author")
                if isinstance(author_obj, dict):
                    name = _clean_text(author_obj.get("display_name"))
                    if name:
                        authors.append(name)

    year_raw = item.get("publication_year")
    year = int(year_raw) if isinstance(year_raw, int) else None

    venue: str | None = None
    primary_loc = item.get("primary_location")
    if isinstance(primary_loc, dict):
        src_obj = primary_loc.get("source")
        if isinstance(src_obj, dict):
            venue = _clean_text(src_obj.get("display_name"))

    doi = _normalize_doi(item.get("doi"))
    url = f"https://doi.org/{doi}" if doi else _clean_text(item.get("id"))

    pdf_url: str | None = None
    best_oa = item.get("best_oa_location")
    if isinstance(best_oa, dict):
        pdf_url = _clean_text(best_oa.get("pdf_url"))
    if not pdf_url and isinstance(primary_loc, dict):
        pdf_url = _clean_text(primary_loc.get("pdf_url"))
    oa_info = item.get("open_access")
    is_oa = False
    if isinstance(oa_info, dict):
        is_oa = bool(oa_info.get("is_oa"))
        if not pdf_url:
            pdf_url = _clean_text(oa_info.get("oa_url"))

    cited_raw = item.get("cited_by_count")
    citation_count = int(cited_raw) if isinstance(cited_raw, int) else None

    abstract = _reconstruct_openalex_abstract(item.get("abstract_inverted_index"))
    raw_id = _clean_text(item.get("id"))
    short_id = raw_id.rsplit("/", maxsplit=1)[LAST_INDEX] if raw_id else None

    vol: str | None = None
    iss: str | None = None
    pages_str: str | None = None
    biblio = item.get("biblio")
    if isinstance(biblio, dict):
        vol = _clean_text(str(biblio["volume"])) if biblio.get("volume") else None
        iss = _clean_text(str(biblio["issue"])) if biblio.get("issue") else None
        fp = _clean_text(str(biblio["first_page"])) if biblio.get("first_page") else None
        lp = _clean_text(str(biblio["last_page"])) if biblio.get("last_page") else None
        if fp and lp and fp != lp:
            pages_str = f"{fp}-{lp}"
        else:
            pages_str = fp or lp

    funders_list: list[str] = []
    grants_raw = item.get("grants")
    if isinstance(grants_raw, list):
        for g_obj in grants_raw:
            if isinstance(g_obj, dict):
                f_name = _clean_text(g_obj.get("funder_display_name")) or ""
                award = _clean_text(g_obj.get("award_id")) or ""
                if f_name and award:
                    label = f"{f_name} [{award}]"
                else:
                    label = f_name or award
                if label and label not in funders_list:
                    funders_list.append(label)

    return PaperRecord(
        title=title,
        authors=tuple(authors),
        year=year,
        venue=venue,
        doi=doi,
        url=url,
        pdf_url=pdf_url,
        citation_count=citation_count,
        influential_citation_count=None,
        is_open_access=is_oa or bool(pdf_url),
        abstract=abstract,
        tldr=None,
        source=Provider.OPENALEX.value,
        external_id=short_id,
        volume=vol,
        issue=iss,
        pages=pages_str,
        funders=tuple(funders_list),
    )


def _parse_s2_paper(item: dict[str, Any]) -> PaperRecord | None:
    title = _clean_text(item.get("title"))
    if not title:
        return None

    authors: list[str] = []
    raw_authors = item.get("authors")
    if isinstance(raw_authors, list):
        for author in raw_authors:
            if isinstance(author, dict):
                name = _clean_text(author.get("name"))
                if name:
                    authors.append(name)

    year_raw = item.get("year")
    year = int(year_raw) if isinstance(year_raw, int) else None
    venue = _clean_text(item.get("venue"))

    ext_ids = item.get("externalIds")
    doi: str | None = None
    arxiv_id: str | None = None
    if isinstance(ext_ids, dict):
        doi = _normalize_doi(ext_ids.get("DOI"))
        raw_arxiv = ext_ids.get("ArXiv")
        if isinstance(raw_arxiv, str) and raw_arxiv.strip():
            arxiv_id = raw_arxiv.strip()

    pdf_url: str | None = None
    oa_pdf = item.get("openAccessPdf")
    if isinstance(oa_pdf, dict):
        pdf_url = _clean_text(oa_pdf.get("url"))
    if not pdf_url and arxiv_id:
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"

    url = f"https://doi.org/{doi}" if doi else _clean_text(item.get("url"))
    if not url and arxiv_id:
        url = f"https://arxiv.org/abs/{arxiv_id}"

    cit_raw = item.get("citationCount")
    citation_count = int(cit_raw) if isinstance(cit_raw, int) else None
    inf_raw = item.get("influentialCitationCount")
    influential_count = int(inf_raw) if isinstance(inf_raw, int) else None

    tldr_text: str | None = None
    tldr_obj = item.get("tldr")
    if isinstance(tldr_obj, dict):
        tldr_text = _clean_text(tldr_obj.get("text"))

    return PaperRecord(
        title=title,
        authors=tuple(authors),
        year=year,
        venue=venue,
        doi=doi,
        url=url,
        pdf_url=pdf_url,
        citation_count=citation_count,
        influential_citation_count=influential_count,
        is_open_access=bool(item.get("isOpenAccess")) or bool(pdf_url),
        abstract=_clean_text(item.get("abstract")),
        tldr=tldr_text,
        source=Provider.S2.value,
        external_id=_clean_text(item.get("paperId")),
    )


def _extract_crossref_year(item: dict[str, Any]) -> int | None:
    for key in ("published-print", "published-online", "issued", "created"):
        block = item.get(key)
        if isinstance(block, dict):
            date_parts = block.get("date-parts")
            if isinstance(date_parts, list) and date_parts:
                first_part = date_parts[FIRST_INDEX]
                if isinstance(first_part, list) and first_part:
                    year_val = first_part[FIRST_INDEX]
                    if isinstance(year_val, int):
                        return year_val
    return None


def _parse_crossref_work(item: dict[str, Any]) -> PaperRecord | None:
    titles = item.get("title")
    title_raw = (
        titles[FIRST_INDEX]
        if isinstance(titles, list) and titles and isinstance(titles[FIRST_INDEX], str)
        else None
    )
    title = _clean_text(title_raw)
    if not title:
        return None

    authors: list[str] = []
    raw_authors = item.get("author")
    if isinstance(raw_authors, list):
        for author in raw_authors:
            if isinstance(author, dict):
                given = _clean_text(author.get("given")) or ""
                family = _clean_text(author.get("family")) or ""
                full_name = f"{given} {family}".strip()
                if full_name:
                    authors.append(full_name)

    containers = item.get("container-title")
    venue = (
        _clean_text(containers[FIRST_INDEX])
        if isinstance(containers, list)
        and containers
        and isinstance(containers[FIRST_INDEX], str)
        else None
    )

    doi = _normalize_doi(item.get("DOI"))
    url = f"https://doi.org/{doi}" if doi else _clean_text(item.get("URL"))

    pdf_url: str | None = None
    links = item.get("link")
    if isinstance(links, list):
        for link_obj in links:
            if isinstance(link_obj, dict):
                ctype = str(link_obj.get("content-type", "")).lower()
                if "pdf" in ctype:
                    pdf_url = _clean_text(link_obj.get("URL"))
                    if pdf_url:
                        break

    cit_raw = item.get("is-referenced-by-count")
    citation_count = int(cit_raw) if isinstance(cit_raw, int) else None

    vol = _clean_text(str(item["volume"])) if item.get("volume") else None
    iss = _clean_text(str(item["issue"])) if item.get("issue") else None
    raw_page = item.get("page") or item.get("article-number")
    pages_str = _clean_text(str(raw_page)) if raw_page else None

    funders_list: list[str] = []
    raw_funders = item.get("funder")
    if isinstance(raw_funders, list):
        for f_obj in raw_funders:
            if isinstance(f_obj, dict):
                f_name = _clean_text(f_obj.get("name")) or ""
                awards_raw = f_obj.get("award")
                awards: list[str] = []
                if isinstance(awards_raw, list):
                    for aw in awards_raw:
                        aw_clean = _clean_text(str(aw))
                        if aw_clean and aw_clean not in awards:
                            awards.append(aw_clean)
                if f_name and awards:
                    label = f"{f_name} [{', '.join(awards)}]"
                else:
                    label = f_name or ", ".join(awards)
                if label and label not in funders_list:
                    funders_list.append(label)

    return PaperRecord(
        title=title,
        authors=tuple(authors),
        year=_extract_crossref_year(item),
        venue=venue,
        doi=doi,
        url=url,
        pdf_url=pdf_url,
        citation_count=citation_count,
        influential_citation_count=None,
        is_open_access=bool(pdf_url),
        abstract=_clean_text(item.get("abstract")),
        tldr=None,
        source=Provider.CROSSREF.value,
        external_id=doi,
        volume=vol,
        issue=iss,
        pages=pages_str,
        funders=tuple(funders_list),
    )


def _parse_arxiv_entry(entry: ET.Element) -> PaperRecord | None:
    title = _clean_text(entry.findtext(f"{ATOM_NS}title"))
    if not title:
        return None

    authors: list[str] = []
    for author_el in entry.findall(f"{ATOM_NS}author"):
        name = _clean_text(author_el.findtext(f"{ATOM_NS}name"))
        if name:
            authors.append(name)

    published = _clean_text(entry.findtext(f"{ATOM_NS}published"))
    year: int | None = None
    if published and len(published) >= 4 and published[:4].isdigit():
        year = int(published[:4])

    entry_id = _clean_text(entry.findtext(f"{ATOM_NS}id"))
    arxiv_short = entry_id.rsplit("/abs/", maxsplit=1)[LAST_INDEX] if entry_id else None

    pdf_url: str | None = None
    for link_el in entry.findall(f"{ATOM_NS}link"):
        if (
            link_el.attrib.get("title") == "pdf"
            or link_el.attrib.get("type") == "application/pdf"
        ):
            pdf_url = _clean_text(link_el.attrib.get("href"))
            break
    if not pdf_url and arxiv_short:
        pdf_url = f"https://arxiv.org/pdf/{arxiv_short}.pdf"

    doi = _normalize_doi(entry.findtext(f"{ARXIV_NS}doi"))
    journal_ref = _clean_text(entry.findtext(f"{ARXIV_NS}journal_ref"))
    venue = journal_ref if journal_ref else "arXiv preprint"
    url = f"https://doi.org/{doi}" if doi else entry_id

    return PaperRecord(
        title=title,
        authors=tuple(authors),
        year=year,
        venue=venue,
        doi=doi,
        url=url,
        pdf_url=pdf_url,
        citation_count=None,
        influential_citation_count=None,
        is_open_access=True,
        abstract=_clean_text(entry.findtext(f"{ATOM_NS}summary")),
        tldr=None,
        source=Provider.ARXIV.value,
        external_id=f"arXiv:{arxiv_short}" if arxiv_short else None,
    )


def _search_openalex_single(query: str, params: SearchParams) -> list[PaperRecord]:
    query_params: dict[str, str] = {
        "search": query,
        "per-page": str(max(1, min(params.limit * 2, 50))),
    }
    filters: list[str] = []
    if params.year_from is not None:
        filters.append(f"from_publication_date:{params.year_from}-01-01")
    if params.year_to is not None:
        filters.append(f"to_publication_date:{params.year_to}-12-31")
    if params.oa_only:
        filters.append("is_oa:true")
    if filters:
        query_params["filter"] = ",".join(filters)

    if params.sort_by is SortBy.CITATIONS:
        query_params["sort"] = "cited_by_count:desc"
    elif params.sort_by is SortBy.YEAR:
        query_params["sort"] = "publication_year:desc"

    url = f"{OPENALEX_BASE}/works?{urllib.parse.urlencode(query_params)}"
    payload = _http_get_json(url=url, timeout=params.timeout)
    if not payload:
        return []

    results = payload.get("results")
    if not isinstance(results, list):
        return []

    out: list[PaperRecord] = []
    for item in results:
        if isinstance(item, dict):
            parsed = _parse_openalex_work(item)
            if parsed is not None:
                out.append(parsed)
    return out


def _search_s2_single(query: str, params: SearchParams) -> list[PaperRecord]:
    query_params: dict[str, str] = {
        "query": query,
        "limit": str(max(1, min(params.limit * 2, 50))),
        "fields": S2_PAPER_FIELDS,
    }
    if params.year_from is not None or params.year_to is not None:
        start = str(params.year_from) if params.year_from is not None else ""
        end = str(params.year_to) if params.year_to is not None else ""
        query_params["year"] = f"{start}-{end}"

    url = f"{S2_BASE}/paper/search?{urllib.parse.urlencode(query_params)}"
    if params.oa_only:
        url = f"{url}&openAccessPdf"

    payload = _http_get_json(url=url, timeout=params.timeout, extra_headers=_s2_headers())
    if not payload:
        return []

    data = payload.get("data")
    if not isinstance(data, list):
        return []

    out: list[PaperRecord] = []
    for item in data:
        if isinstance(item, dict):
            parsed = _parse_s2_paper(item)
            if parsed is not None:
                out.append(parsed)
    return out


def _search_crossref_single(query: str, params: SearchParams) -> list[PaperRecord]:
    query_params: dict[str, str] = {
        "query": query,
        "rows": str(max(1, min(params.limit * 2, 50))),
    }
    filters: list[str] = []
    if params.year_from is not None:
        filters.append(f"from-pub-date:{params.year_from}")
    if params.year_to is not None:
        filters.append(f"until-pub-date:{params.year_to}")
    if filters:
        query_params["filter"] = ",".join(filters)

    url = f"{CROSSREF_BASE}/works?{urllib.parse.urlencode(query_params)}"
    payload = _http_get_json(url=url, timeout=params.timeout)
    if not payload:
        return []

    message = payload.get("message")
    if not isinstance(message, dict):
        return []
    items = message.get("items")
    if not isinstance(items, list):
        return []

    out: list[PaperRecord] = []
    for item in items:
        if isinstance(item, dict):
            parsed = _parse_crossref_work(item)
            if parsed is not None and (not params.oa_only or parsed.is_open_access):
                out.append(parsed)
    return out


def _search_arxiv_single(query: str, params: SearchParams) -> list[PaperRecord]:
    encoded_query = urllib.parse.quote_plus(f"all:{query}")
    limit = max(1, min(params.limit * 2, 50))
    sort_param = "submittedDate" if params.sort_by is SortBy.YEAR else "relevance"
    url = (
        f"{ARXIV_BASE}?search_query={encoded_query}"
        f"&start=0&max_results={limit}&sortBy={sort_param}&sortOrder=descending"
    )
    raw_xml = _http_get_bytes(url=url, timeout=params.timeout)
    if raw_xml is None:
        return []
    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError as exc:
        _log_warn(f"Invalid XML from arXiv: {exc}")
        return []

    out: list[PaperRecord] = []
    for entry in root.findall(f"{ATOM_NS}entry"):
        parsed = _parse_arxiv_entry(entry)
        if parsed is None:
            continue
        if (
            params.year_from is not None
            and parsed.year is not None
            and parsed.year < params.year_from
        ):
            continue
        if (
            params.year_to is not None
            and parsed.year is not None
            and parsed.year > params.year_to
        ):
            continue
        out.append(parsed)
    return out


def _run_single_query(query: str, params: SearchParams) -> list[PaperRecord]:
    records: list[PaperRecord] = []
    if params.provider in (Provider.ALL, Provider.OPENALEX):
        records.extend(_search_openalex_single(query, params))
    if params.provider in (Provider.ALL, Provider.S2):
        records.extend(_search_s2_single(query, params))
    if params.provider in (Provider.ALL, Provider.CROSSREF):
        records.extend(_search_crossref_single(query, params))
    if params.provider in (Provider.ALL, Provider.ARXIV):
        records.extend(_search_arxiv_single(query, params))
    if params.provider is Provider.DATACITE:
        records.extend(_search_datacite_single(query, params))
    if params.provider is Provider.OPENAIRE or (
        params.provider is Provider.ALL and has_openaire_credentials()
    ):
        records.extend(search_openaire(params, query=query))
    return _deduplicate_papers(records)


def run_search(params: SearchParams) -> list[PaperRecord]:
    multi_query = len(params.queries) > 1
    by_key: dict[str, PaperRecord] = {}
    doi_to_key: dict[str, str] = {}
    title_to_key: dict[str, str] = {}

    for query in params.queries:
        query_records = _run_single_query(query, params)
        for rec in query_records:
            rec_with_q = replace(rec, query_overlap=1 if multi_query else None)
            title_key = _normalize_title_key(rec_with_q.title)
            existing_key: str | None = None
            if rec_with_q.doi and rec_with_q.doi in doi_to_key:
                existing_key = doi_to_key[rec_with_q.doi]
            elif title_key and title_key in title_to_key:
                existing_key = title_to_key[title_key]

            if existing_key is None:
                canonical_key = (
                    f"doi:{rec_with_q.doi}" if rec_with_q.doi else f"title:{title_key}"
                )
                by_key[canonical_key] = rec_with_q
                if rec_with_q.doi:
                    doi_to_key[rec_with_q.doi] = canonical_key
                if title_key:
                    title_to_key[title_key] = canonical_key
            else:
                prev = by_key[existing_key]
                merged = _merge_records(prev, rec_with_q)
                if multi_query:
                    merged = replace(
                        merged,
                        query_overlap=(prev.query_overlap or 1) + 1,
                    )
                by_key[existing_key] = merged
                if merged.doi:
                    doi_to_key[merged.doi] = existing_key
                if title_key:
                    title_to_key[title_key] = existing_key

    filtered = [
        rec
        for rec in by_key.values()
        if _record_matches_filters(
            rec,
            require_terms=params.require_terms,
            exclude_terms=params.exclude_terms,
            author_filter=params.author_filter,
        )
    ]
    sorted_records = _sort_papers(filtered, params.sort_by, multi_query=multi_query)
    return sorted_records[: params.limit]


def _lookup_openalex_raw(identifier: str, timeout: float) -> dict[str, Any] | None:
    doi = _normalize_doi(identifier)
    if doi:
        encoded_doi = urllib.parse.quote(f"https://doi.org/{doi}", safe=":/")
        return _http_get_json(url=f"{OPENALEX_BASE}/works/{encoded_doi}", timeout=timeout)
    cleaned = identifier.strip()
    if OPENALEX_ID_RE.match(cleaned):
        return _http_get_json(url=f"{OPENALEX_BASE}/works/{cleaned.upper()}", timeout=timeout)
    return None


def _lookup_s2_single(identifier: str, timeout: float) -> PaperRecord | None:
    doi = _normalize_doi(identifier)
    arxiv_match = ARXIV_ID_RE.match(identifier.strip())
    if doi:
        s2_id = f"DOI:{doi}"
    elif arxiv_match:
        s2_id = f"ARXIV:{arxiv_match.group(1)}"
    else:
        s2_id = identifier.strip()

    encoded = urllib.parse.quote(s2_id, safe=":")
    url = f"{S2_BASE}/paper/{encoded}?fields={S2_PAPER_FIELDS}"
    payload = _http_get_json(url=url, timeout=timeout, extra_headers=_s2_headers())
    return _parse_s2_paper(payload) if payload else None


def _lookup_crossref_single(identifier: str, timeout: float) -> PaperRecord | None:
    doi = _normalize_doi(identifier)
    if not doi:
        return None
    encoded = urllib.parse.quote(doi, safe="")
    payload = _http_get_json(url=f"{CROSSREF_BASE}/works/{encoded}", timeout=timeout)
    if not payload:
        return None
    message = payload.get("message")
    return _parse_crossref_work(message) if isinstance(message, dict) else None


def _lookup_arxiv_single(identifier: str, timeout: float) -> PaperRecord | None:
    match = ARXIV_ID_RE.match(identifier.strip())
    if not match:
        return None
    arxiv_id = urllib.parse.quote(match.group(1))
    raw_xml = _http_get_bytes(url=f"{ARXIV_BASE}?id_list={arxiv_id}", timeout=timeout)
    if raw_xml is None:
        return None
    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError:
        return None
    entry = root.find(f"{ATOM_NS}entry")
    return _parse_arxiv_entry(entry) if entry is not None else None


def _is_structured_identifier(text: str) -> bool:
    cleaned = text.strip()
    if " " in cleaned:
        return False
    if _normalize_doi(cleaned):
        return True
    if ARXIV_ID_RE.match(cleaned):
        return True
    if OPENALEX_ID_RE.match(cleaned):
        return True
    return bool(S2_HEX_ID_RE.match(cleaned))


@dataclass(frozen=True)
class VerificationTokens:
    words: set[str]
    years: set[int]


def _extract_verification_tokens(citation_text: str) -> VerificationTokens:
    cleaned = DOI_RE.sub(" ", citation_text)
    years: set[int] = {int(m) for m in YEAR_TOKEN_RE.findall(cleaned)}
    words: set[str] = set()
    for word in WORD_TOKEN_RE.findall(cleaned):
        lower = word.lower()
        if lower in STOPWORDS or lower.isdigit() or len(lower) < 3:
            continue
        words.add(lower)
    return VerificationTokens(words=words, years=years)


def _strip_diacritics(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def _generate_umlaut_query(text: str) -> str:
    subs = (
        (r"\bHammer\b", "Hämmer"),
        (r"\bHoppe\b", "Höppe"),
        (r"\bHaemmer\b", "Hämmer"),
        (r"\bHoeppe\b", "Höppe"),
        (r"\bMuller\b", "Müller"),
        (r"\bMueller\b", "Müller"),
        (r"\bSchrodinger\b", "Schrödinger"),
        (r"\bSchroedinger\b", "Schrödinger"),
        (r"\bRoentgen\b", "Röntgen"),
        (r"\bRontgen\b", "Röntgen"),
    )
    res = text
    for pat, rep in subs:
        res = re.sub(pat, rep, res, flags=re.IGNORECASE)
    return res


def _score_record_against_citation(record: PaperRecord, citation_text: str) -> int:
    tokens = _extract_verification_tokens(citation_text)
    expected_words = tokens.words
    expected_years = tokens.years

    score = 0
    if expected_years and record.year is not None:
        if record.year in expected_years:
            score += 4
        elif any(abs(record.year - y) == 1 for y in expected_years):
            score += 2

    authors_blob = _strip_diacritics(" ".join(record.authors).lower())
    title_venue_blob = _strip_diacritics(f"{record.title} {record.venue or ''}".lower())

    for token in expected_words:
        token_norm = _strip_diacritics(token)
        if token_norm in authors_blob:
            score += 5
        elif token_norm in title_venue_blob:
            score += 2
    return score


def _record_matches_verification(record: PaperRecord, verify_text: str) -> bool:
    tokens = _extract_verification_tokens(verify_text)
    expected_words = tokens.words
    expected_years = tokens.years
    if not expected_words and not expected_years:
        return True

    haystack = _strip_diacritics(
        " ".join((*record.authors, record.title, record.venue or "")).lower()
    )
    matched_words = [w for w in expected_words if _strip_diacritics(w) in haystack]
    year_ok = (
        not expected_years
        or (
            record.year is not None
            and any(abs(record.year - y) <= 1 for y in expected_years)
        )
    )
    if expected_words and not matched_words:
        return False
    return year_ok


def _resolve_bibliographic_citation(
    citation_text: str,
    *,
    provider: Provider,
    timeout: float,
) -> PaperRecord | None:
    cleaned_query = DOI_RE.sub(" ", citation_text).strip()
    if not cleaned_query:
        return None

    query_variants = [cleaned_query]
    umlaut_variant = _generate_umlaut_query(cleaned_query)
    if umlaut_variant != cleaned_query:
        query_variants.append(umlaut_variant)

    candidates: list[PaperRecord] = []
    for q_text in query_variants:
        if provider in (Provider.ALL, Provider.CROSSREF):
            q_params = urllib.parse.urlencode(
                {"query.bibliographic": q_text, "rows": "5"}
            )
            payload = _http_get_json(url=f"{CROSSREF_BASE}/works?{q_params}", timeout=timeout)
            if payload and isinstance(payload.get("message"), dict):
                items = payload["message"].get("items")
                if isinstance(items, list):
                    for item in items:
                        if isinstance(item, dict):
                            parsed = _parse_crossref_work(item)
                            if parsed is not None:
                                candidates.append(parsed)

        if provider in (Provider.ALL, Provider.OPENALEX):
            q_params = urllib.parse.urlencode({"search": q_text, "per-page": "5"})
            payload = _http_get_json(url=f"{OPENALEX_BASE}/works?{q_params}", timeout=timeout)
            if payload and isinstance(payload.get("results"), list):
                for item in payload["results"]:
                    if isinstance(item, dict):
                        parsed = _parse_openalex_work(item)
                        if parsed is not None:
                            candidates.append(parsed)

    deduped = _deduplicate_papers(candidates)
    if not deduped:
        return None

    ranked = sorted(
        deduped,
        key=lambda r: (
            _score_record_against_citation(r, cleaned_query),
            r.citation_count or -1,
        ),
        reverse=True,
    )
    best = ranked[FIRST_INDEX]
    if best.doi:
        enriched = _lookup_by_exact_id(best.doi, provider=provider, timeout=timeout)
        if enriched is not None:
            return enriched
    return best


def _lookup_by_exact_id(
    identifier: str,
    *,
    provider: Provider,
    timeout: float,
) -> PaperRecord | None:
    candidates: list[PaperRecord] = []
    if provider in (Provider.ALL, Provider.OPENALEX):
        oa_raw = _lookup_openalex_raw(identifier, timeout)
        if oa_raw:
            oa_rec = _parse_openalex_work(oa_raw)
            if oa_rec:
                candidates.append(oa_rec)
    if provider in (Provider.ALL, Provider.S2):
        s2_rec = _lookup_s2_single(identifier, timeout)
        if s2_rec:
            candidates.append(s2_rec)
    if provider in (Provider.ALL, Provider.CROSSREF):
        cr_rec = _lookup_crossref_single(identifier, timeout)
        if cr_rec:
            candidates.append(cr_rec)
    if provider in (Provider.ALL, Provider.ARXIV):
        ax_rec = _lookup_arxiv_single(identifier, timeout)
        if ax_rec:
            candidates.append(ax_rec)
    if provider is Provider.DATACITE or (provider is Provider.ALL and not candidates):
        dc_rec = _lookup_datacite_single(identifier, timeout)
        if dc_rec:
            candidates.append(dc_rec)
    if provider is Provider.OPENAIRE or (
        provider is Provider.ALL and not candidates and has_openaire_credentials()
    ):
        oaire_lookup = lookup_openaire_paper(identifier, timeout=timeout)
        if oaire_lookup.paper:
            candidates.append(oaire_lookup.paper)

    merged_list = _deduplicate_papers(candidates)
    return merged_list[FIRST_INDEX] if merged_list else None


def run_paper_lookup(
    *,
    identifiers: list[str],
    provider: Provider,
    verify_text: str | None,
    include_datasets: bool = False,
    timeout: float,
) -> list[PaperRecord]:
    results: list[PaperRecord] = []
    for ident in identifiers:
        embedded_doi = _normalize_doi(ident)
        non_doi_remainder = DOI_RE.sub(" ", ident).strip()
        effective_verify = verify_text or (
            non_doi_remainder if embedded_doi and non_doi_remainder else None
        )

        if _is_structured_identifier(ident) or embedded_doi:
            target_id = embedded_doi if embedded_doi else ident
            direct_rec = _lookup_by_exact_id(
                target_id, provider=provider, timeout=timeout
            )
            if direct_rec is not None:
                if not effective_verify or _record_matches_verification(
                    direct_rec, effective_verify
                ):
                    if not direct_rec.pdf_url:
                        oaire_lookup = lookup_openaire_paper(target_id, timeout=timeout)
                        if oaire_lookup.green_oa_urls:
                            direct_rec = replace(
                                direct_rec,
                                pdf_url=oaire_lookup.green_oa_urls[0],
                                is_open_access=True,
                            )
                    results.append(direct_rec)
                    if include_datasets:
                        dc_ds = find_related_datacite_datasets(target_id, timeout=timeout)
                        sx_ds = lookup_scholexplorer_links(target_id, timeout=timeout)
                        combined_ds = list(dc_ds)
                        seen_ds = {
                            (d.doi or d.external_id or d.title).lower()
                            for d in dc_ds
                            if (d.doi or d.external_id or d.title)
                        }
                        for sx in sx_ds:
                            sx_k = (
                                (sx.doi or sx.external_id or sx.title).lower()
                                if (sx.doi or sx.external_id or sx.title)
                                else None
                            )
                            if sx_k and sx_k in seen_ds:
                                continue
                            if sx_k:
                                seen_ds.add(sx_k)
                            combined_ds.append(sx)
                        results.extend(combined_ds)
                    continue
                collision_msg = (
                    f"[DOI COLLISION / TYPO DETECTED] Supplied ID '{target_id}' "
                    f"resolves to '{direct_rec.title}' "
                    f"({_format_author_label(direct_rec.authors, direct_rec.year)}), "
                    f"which does not match '{effective_verify}'. "
                    f"Resolved via bibliographic search below."
                )
                _log_warn(collision_msg)
                resolved = _resolve_bibliographic_citation(
                    effective_verify, provider=provider, timeout=timeout
                )
                if resolved is not None:
                    results.append(replace(resolved, resolution_note=collision_msg))
                else:
                    results.append(replace(direct_rec, resolution_note=collision_msg))
                continue

            if effective_verify:
                fallback = _resolve_bibliographic_citation(
                    effective_verify, provider=provider, timeout=timeout
                )
                if fallback is not None:
                    note = (
                        f"[ID NOT FOUND — RESOLVED BY CITATION] Supplied ID '{target_id}' "
                        f"was not found; resolved via '{effective_verify}'."
                    )
                    results.append(replace(fallback, resolution_note=note))
                    continue

            if provider is Provider.DATACITE or include_datasets:
                linked_ds = find_related_datacite_datasets(target_id, timeout=timeout)
                sx_ds = lookup_scholexplorer_links(target_id, timeout=timeout)
                combined_ds = list(linked_ds)
                seen_ds = {
                    (d.doi or d.external_id or d.title).lower()
                    for d in linked_ds
                    if (d.doi or d.external_id or d.title)
                }
                for sx in sx_ds:
                    sx_k = (
                        (sx.doi or sx.external_id or sx.title).lower()
                        if (sx.doi or sx.external_id or sx.title)
                        else None
                    )
                    if sx_k and sx_k in seen_ds:
                        continue
                    if sx_k:
                        seen_ds.add(sx_k)
                    combined_ds.append(sx)
                if combined_ds:
                    results.extend(combined_ds)
                    continue

            _log_warn(f"No record found for identifier: {ident}")
            continue

        resolved_citation = _resolve_bibliographic_citation(
            ident, provider=provider, timeout=timeout
        )
        if resolved_citation is not None:
            note = f"Resolved from bibliographic string: '{ident}'"
            results.append(replace(resolved_citation, resolution_note=note))
        else:
            _log_warn(f"Could not resolve bibliographic citation: {ident}")

    return results


def _fetch_s2_edges(
    *,
    seed_id: str,
    direction: str,
    timeout: float,
) -> list[PaperRecord]:
    doi = _normalize_doi(seed_id)
    s2_id = f"DOI:{doi}" if doi else seed_id.strip()
    encoded = urllib.parse.quote(s2_id, safe=":")
    fields = S2_REF_FIELDS if direction == "references" else S2_CIT_FIELDS
    paper_key = "citedPaper" if direction == "references" else "citingPaper"
    url = f"{S2_BASE}/paper/{encoded}/{direction}?fields={fields}&limit=100"

    payload = _http_get_json(url=url, timeout=timeout, extra_headers=_s2_headers())
    if not payload:
        return []
    data = payload.get("data")
    if not isinstance(data, list):
        return []

    records: list[PaperRecord] = []
    for edge in data:
        if not isinstance(edge, dict):
            continue
        target = edge.get(paper_key)
        if not isinstance(target, dict):
            continue
        parsed = _parse_s2_paper(target)
        if parsed is None:
            continue
        raw_intents = edge.get("intents")
        intents: list[str] = []
        if isinstance(raw_intents, list):
            for intent in raw_intents:
                if isinstance(intent, str) and intent.strip():
                    intents.append(intent.strip())
        enriched = replace(
            parsed,
            seed_overlap=1,
            citation_intents=tuple(intents),
            is_influential_edge=bool(edge.get("isInfluential")),
        )
        records.append(enriched)
    return records


def _fetch_openalex_prior(
    *,
    oa_seeds: list[dict[str, Any]],
    limit: int,
    timeout: float,
) -> list[PaperRecord]:
    ref_counts: dict[str, int] = {}
    for seed_obj in oa_seeds:
        refs = seed_obj.get("referenced_works")
        if isinstance(refs, list):
            for ref_url in refs:
                if isinstance(ref_url, str) and ref_url.strip():
                    short_id = ref_url.rsplit("/", maxsplit=1)[LAST_INDEX]
                    ref_counts[short_id] = ref_counts.get(short_id, 0) + 1

    if not ref_counts:
        return []

    ordered_ids = sorted(ref_counts, key=lambda k: ref_counts[k], reverse=True)
    batch_ids = ordered_ids[:MAX_OPENALEX_BATCH]
    filter_expr = f"openalex_id:{'|'.join(batch_ids)}"
    query = urllib.parse.urlencode(
        {
            "filter": filter_expr,
            "per-page": str(max(limit, len(batch_ids))),
            "sort": "cited_by_count:desc",
        }
    )
    payload = _http_get_json(url=f"{OPENALEX_BASE}/works?{query}", timeout=timeout)
    if not payload:
        return []

    results = payload.get("results")
    if not isinstance(results, list):
        return []

    records: list[PaperRecord] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        parsed = _parse_openalex_work(item)
        if parsed is None:
            continue
        overlap = ref_counts.get(parsed.external_id or "", 1)
        records.append(replace(parsed, seed_overlap=overlap))
    return records


def _fetch_openalex_derivative(
    *,
    oa_seeds: list[dict[str, Any]],
    limit: int,
    timeout: float,
) -> list[PaperRecord]:
    seed_ids: set[str] = set()
    for seed_obj in oa_seeds:
        raw_id = _clean_text(seed_obj.get("id"))
        if raw_id:
            seed_ids.add(raw_id.rsplit("/", maxsplit=1)[LAST_INDEX])

    if not seed_ids:
        return []

    filter_expr = f"cites:{'|'.join(sorted(seed_ids))}"
    query = urllib.parse.urlencode(
        {
            "filter": filter_expr,
            "per-page": str(min(max(limit * 2, 30), 50)),
            "sort": "cited_by_count:desc",
        }
    )
    payload = _http_get_json(url=f"{OPENALEX_BASE}/works?{query}", timeout=timeout)
    if not payload:
        return []

    results = payload.get("results")
    if not isinstance(results, list):
        return []

    records: list[PaperRecord] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        parsed = _parse_openalex_work(item)
        if parsed is None:
            continue
        overlap = 0
        refs = item.get("referenced_works")
        if isinstance(refs, list):
            for ref_url in refs:
                if isinstance(ref_url, str):
                    ref_short = ref_url.rsplit("/", maxsplit=1)[LAST_INDEX]
                    if ref_short in seed_ids:
                        overlap += 1
        records.append(replace(parsed, seed_overlap=max(overlap, 1)))
    return records


def _aggregate_graph_candidates(
    candidates: list[PaperRecord],
    limit: int,
) -> list[PaperRecord]:
    by_key: dict[str, PaperRecord] = {}
    key_counts: dict[str, int] = {}

    for record in candidates:
        key = (
            f"doi:{record.doi}"
            if record.doi
            else f"title:{_normalize_title_key(record.title)}"
        )
        if key not in by_key:
            by_key[key] = record
            key_counts[key] = record.seed_overlap or 1
        else:
            prev = by_key[key]
            merged = _merge_records(prev, record)
            if prev.source != record.source:
                overlap_val = max(prev.seed_overlap or 1, record.seed_overlap or 1)
            else:
                overlap_val = (prev.seed_overlap or 1) + (record.seed_overlap or 1)
            key_counts[key] = overlap_val
            by_key[key] = replace(merged, seed_overlap=overlap_val)

    ranked = sorted(
        by_key.values(),
        key=lambda r: (
            r.seed_overlap or 1,
            1 if r.is_influential_edge else 0,
            r.citation_count or -1,
            r.year or 0,
        ),
        reverse=True,
    )
    return ranked[:limit]


def _fetch_opencitations_fallback(
    *,
    seeds: list[str],
    direction: str,
    limit: int,
    timeout: float,
) -> list[PaperRecord]:
    target_field = "cited" if direction == "references" else "citing"
    doi_counts: dict[str, int] = {}

    for seed in seeds:
        seed_doi = _normalize_doi(seed)
        if not seed_doi:
            continue
        encoded_doi = urllib.parse.quote(seed_doi, safe="/")
        url = f"{OPENCITATIONS_BASE}/{direction}/doi:{encoded_doi}"
        raw_bytes = _http_get_bytes(url=url, timeout=timeout)
        if raw_bytes is None:
            continue
        try:
            rows = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue
        if not isinstance(rows, list):
            continue
        for row in rows:
            if isinstance(row, dict):
                target_doi = _normalize_doi(str(row.get(target_field, "")))
                if target_doi and target_doi != seed_doi:
                    doi_counts[target_doi] = doi_counts.get(target_doi, 0) + 1

    if not doi_counts:
        return []

    ordered_dois = sorted(doi_counts, key=lambda d: doi_counts[d], reverse=True)
    batch_dois = ordered_dois[:MAX_OPENALEX_BATCH]
    filter_expr = "doi:" + "|".join(f"https://doi.org/{d}" for d in batch_dois)
    query = urllib.parse.urlencode(
        {
            "filter": filter_expr,
            "per-page": str(max(limit, len(batch_dois))),
            "sort": "cited_by_count:desc",
        }
    )
    payload = _http_get_json(url=f"{OPENALEX_BASE}/works?{query}", timeout=timeout)
    if not payload or not isinstance(payload.get("results"), list):
        return []

    records: list[PaperRecord] = []
    for item in payload["results"]:
        if isinstance(item, dict):
            parsed = _parse_openalex_work(item)
            if parsed is not None:
                overlap = doi_counts.get(parsed.doi or "", 1)
                records.append(
                    replace(
                        parsed,
                        source=f"{parsed.source}+opencitations",
                        seed_overlap=overlap,
                    )
                )
    return records


def run_graph(
    *,
    seeds: list[str],
    mode: GraphMode,
    limit: int,
    timeout: float,
) -> GraphResult:
    seed_records = run_paper_lookup(
        identifiers=seeds,
        provider=Provider.ALL,
        verify_text=None,
        timeout=timeout,
    )
    oa_seeds: list[dict[str, Any]] = []
    for seed in seeds:
        raw_oa = _lookup_openalex_raw(seed, timeout)
        if raw_oa is not None:
            oa_seeds.append(raw_oa)

    prior_candidates: list[PaperRecord] = []
    derivative_candidates: list[PaperRecord] = []

    if mode in (GraphMode.PRIOR, GraphMode.BOTH):
        prior_candidates.extend(
            _fetch_openalex_prior(oa_seeds=oa_seeds, limit=limit, timeout=timeout)
        )
        for seed in seeds:
            prior_candidates.extend(
                _fetch_s2_edges(seed_id=seed, direction="references", timeout=timeout)
            )
        if not prior_candidates:
            prior_candidates.extend(
                _fetch_opencitations_fallback(
                    seeds=seeds,
                    direction="references",
                    limit=limit,
                    timeout=timeout,
                )
            )

    if mode in (GraphMode.DERIVATIVE, GraphMode.BOTH):
        derivative_candidates.extend(
            _fetch_openalex_derivative(oa_seeds=oa_seeds, limit=limit, timeout=timeout)
        )
        for seed in seeds:
            derivative_candidates.extend(
                _fetch_s2_edges(seed_id=seed, direction="citations", timeout=timeout)
            )
        if not derivative_candidates:
            derivative_candidates.extend(
                _fetch_opencitations_fallback(
                    seeds=seeds,
                    direction="citations",
                    limit=limit,
                    timeout=timeout,
                )
            )

    prior_ranked = _aggregate_graph_candidates(prior_candidates, limit)
    derivative_ranked = _aggregate_graph_candidates(derivative_candidates, limit)

    return GraphResult(
        seeds=tuple(seed_records),
        prior_works=tuple(prior_ranked),
        derivative_works=tuple(derivative_ranked),
    )
