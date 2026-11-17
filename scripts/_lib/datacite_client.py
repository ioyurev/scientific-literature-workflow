"""DataCite Public REST API client for research datasets, crystal structures (CCDC), and linked data."""

from __future__ import annotations

import urllib.parse
from dataclasses import replace
from typing import Any

from .models import (
    DATACITE_BASE,
    FIRST_INDEX,
    PaperRecord,
    Provider,
    SearchParams,
    SortBy,
    _clean_text,
    _http_get_json,
    _normalize_doi,
)


def _extract_datacite_venue(attrs: dict[str, Any]) -> str | None:
    pub = attrs.get("publisher")
    pub_name: str | None = None
    if isinstance(pub, str):
        pub_name = _clean_text(pub)
    elif isinstance(pub, dict):
        pub_name = _clean_text(pub.get("name"))

    types_obj = attrs.get("types")
    type_label: str | None = None
    if isinstance(types_obj, dict):
        res_gen = _clean_text(types_obj.get("resourceTypeGeneral"))
        res_sub = _clean_text(types_obj.get("resourceType"))
        if res_gen and res_sub and res_gen.lower() != res_sub.lower():
            type_label = f"{res_gen} / {res_sub}"
        else:
            type_label = res_sub or res_gen

    formats_raw = attrs.get("formats")
    fmt_list: list[str] = []
    if isinstance(formats_raw, list):
        for fmt in formats_raw[:2]:
            if isinstance(fmt, str) and fmt.strip():
                fmt_list.append(fmt.strip())

    badge_parts: list[str] = []
    if type_label:
        badge_parts.append(type_label)
    if fmt_list:
        badge_parts.append(", ".join(fmt_list))

    badge = f"[{': '.join(badge_parts)}]" if badge_parts else ""
    if pub_name and badge:
        return f"{pub_name} {badge}"
    return pub_name or (badge if badge else None)


def _extract_datacite_structure_ids(attrs: dict[str, Any]) -> tuple[str, ...]:
    found: list[str] = []
    for key, type_field, val_field in (
        ("identifiers", "identifierType", "identifier"),
        ("alternateIdentifiers", "alternateIdentifierType", "alternateIdentifier"),
    ):
        raw_list = attrs.get(key)
        if isinstance(raw_list, list):
            for entry in raw_list:
                if isinstance(entry, dict):
                    id_type = (_clean_text(entry.get(type_field)) or "").upper()
                    id_val = _clean_text(entry.get(val_field))
                    if id_type in ("CCDC", "CSD") and id_val:
                        label = f"{id_type} {id_val}"
                        if label not in found:
                            found.append(label)
    return tuple(found)


def _parse_datacite_work(item: dict[str, Any]) -> PaperRecord | None:
    attrs = item.get("attributes")
    if not isinstance(attrs, dict):
        return None

    titles = attrs.get("titles")
    title: str | None = None
    if isinstance(titles, list) and titles:
        first_t = titles[FIRST_INDEX]
        if isinstance(first_t, dict):
            title = _clean_text(first_t.get("title"))
    if not title:
        return None

    authors: list[str] = []
    creators = attrs.get("creators")
    if isinstance(creators, list):
        for creator in creators:
            if isinstance(creator, dict):
                given = _clean_text(creator.get("givenName")) or ""
                family = _clean_text(creator.get("familyName")) or ""
                combined = f"{given} {family}".strip()
                name = combined if combined else _clean_text(creator.get("name"))
                if name:
                    authors.append(name)

    year_raw = attrs.get("publicationYear")
    year = int(year_raw) if isinstance(year_raw, int) else None

    doi = _normalize_doi(attrs.get("doi") or item.get("id"))
    landing_url = _clean_text(attrs.get("url"))
    url = f"https://doi.org/{doi}" if doi else landing_url

    pdf_url: str | None = None
    content_urls = attrs.get("contentUrl")
    if isinstance(content_urls, list) and content_urls:
        first_cu = content_urls[FIRST_INDEX]
        if isinstance(first_cu, str) and first_cu.startswith(("https://", "http://")):
            pdf_url = _clean_text(first_cu)

    abstract_parts: list[str] = []
    descriptions = attrs.get("descriptions")
    if isinstance(descriptions, list):
        for desc_obj in descriptions:
            if isinstance(desc_obj, dict):
                d_text = _clean_text(desc_obj.get("description"))
                if d_text and d_text not in abstract_parts:
                    abstract_parts.append(d_text)
    abstract = " ".join(abstract_parts) if abstract_parts else None

    struct_ids = _extract_datacite_structure_ids(attrs)

    cit_raw = attrs.get("citationCount")
    citation_count = int(cit_raw) if isinstance(cit_raw, int) else None

    return PaperRecord(
        title=title,
        authors=tuple(authors),
        year=year,
        venue=_extract_datacite_venue(attrs),
        doi=doi,
        url=url,
        pdf_url=pdf_url,
        citation_count=citation_count,
        influential_citation_count=None,
        is_open_access=True,
        abstract=abstract,
        tldr=None,
        source=Provider.DATACITE.value,
        external_id=doi,
        structure_ids=tuple(struct_ids),
    )


def _search_datacite_single(query: str, params: SearchParams) -> list[PaperRecord]:
    q_parts = [query]
    if params.year_from is not None and params.year_to is not None:
        q_parts.append(f"publicationYear:[{params.year_from} TO {params.year_to}]")
    elif params.year_from is not None:
        q_parts.append(f"publicationYear:[{params.year_from} TO *]")
    elif params.year_to is not None:
        q_parts.append(f"publicationYear:[* TO {params.year_to}]")

    query_params: dict[str, str] = {
        "query": " AND ".join(q_parts) if len(q_parts) > 1 else query,
        "page[size]": str(max(1, min(params.limit * 2, 50))),
    }
    if params.sort_by is SortBy.CITATIONS:
        query_params["sort"] = "-citation-count"
    elif params.sort_by is SortBy.YEAR:
        query_params["sort"] = "-published"

    url = f"{DATACITE_BASE}/dois?{urllib.parse.urlencode(query_params)}"
    payload = _http_get_json(url=url, timeout=params.timeout)
    if not payload:
        return []

    data = payload.get("data")
    if not isinstance(data, list):
        return []

    out: list[PaperRecord] = []
    for item in data:
        if isinstance(item, dict):
            parsed = _parse_datacite_work(item)
            if parsed is not None:
                out.append(parsed)
    return out


def _lookup_datacite_single(identifier: str, timeout: float) -> PaperRecord | None:
    doi = _normalize_doi(identifier)
    if not doi:
        return None
    encoded = urllib.parse.quote(doi, safe="/")
    payload = _http_get_json(url=f"{DATACITE_BASE}/dois/{encoded}", timeout=timeout)
    if not payload:
        return None
    data = payload.get("data")
    return _parse_datacite_work(data) if isinstance(data, dict) else None


def find_related_datacite_datasets(
    identifier: str,
    *,
    timeout: float,
    limit: int = 25,
) -> list[PaperRecord]:
    doi = _normalize_doi(identifier)
    if not doi:
        return []
    q_params = urllib.parse.urlencode(
        {
            "query": f'relatedIdentifiers.relatedIdentifier:"{doi}"',
            "page[size]": str(max(1, min(limit, 50))),
        }
    )
    payload = _http_get_json(url=f"{DATACITE_BASE}/dois?{q_params}", timeout=timeout)
    if not payload:
        return []
    data = payload.get("data")
    if not isinstance(data, list):
        return []

    records: list[PaperRecord] = []
    for item in data:
        if isinstance(item, dict):
            parsed = _parse_datacite_work(item)
            if parsed is not None:
                records.append(
                    replace(
                        parsed,
                        resolution_note=f"Linked dataset/structure for article DOI: {doi}",
                    )
                )
    return records
