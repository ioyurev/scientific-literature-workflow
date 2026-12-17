"""Federated scholarly search providers."""

from __future__ import annotations

import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import replace

from _lib.datacite_client import _search_datacite_single
from _lib.http_client import (
    _http_get_bytes,
    _http_get_json,
    _s2_headers,
    is_s2_disabled_for_process,
)
from _lib.models import (
    ARXIV_BASE,
    ATOM_NS,
    CROSSREF_BASE,
    OPENALEX_BASE,
    S2_BASE,
    S2_PAPER_FIELDS,
    PaperRecord,
    Provider,
    SearchParams,
    SortBy,
    _deduplicate_papers,
    _log_warn,
    _merge_records,
    _normalize_title_key,
    _record_matches_filters,
    _sort_papers,
)
from _lib.openaire_auth import has_openaire_credentials
from _lib.openaire_client import search_openaire
from _lib.parsers import (
    _parse_arxiv_entry,
    _parse_crossref_work,
    _parse_openalex_work,
    _parse_s2_paper,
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
    if is_s2_disabled_for_process():
        return []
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
        if params.year_to is not None and parsed.year is not None and parsed.year > params.year_to:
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
                canonical_key = f"doi:{rec_with_q.doi}" if rec_with_q.doi else f"title:{title_key}"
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
