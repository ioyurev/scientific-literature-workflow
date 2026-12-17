"""OpenAIRE Graph API v4 and ScholeXplorer v3 client."""

from __future__ import annotations

import json
import re
import urllib.parse
from dataclasses import dataclass
from typing import Any

from .http_client import _http_get_bytes
from .models import (
    OPENAIRE_BASE,
    SCHOLEXPLORER_BASE,
    PaperRecord,
    Provider,
    SearchParams,
    SortBy,
    _clean_text,
    _normalize_doi,
)
from .openaire_auth import OPENAIRE_TIMEOUT, _openaire_request_json

CCDC_NUMBER_RE = re.compile(r"\b(?:CCDC|CSD)\s*[-:]?\s*(\d{5,8})\b", re.IGNORECASE)


@dataclass(frozen=True)
class OpenAirePaperLookup:
    paper: PaperRecord | None
    green_oa_urls: tuple[str, ...]
    datasets: tuple[PaperRecord, ...]


def _is_access_right_open(ar: Any) -> bool:
    if isinstance(ar, str):
        return ar.strip().upper() in ("OPEN", "OPEN ACCESS", "C_ABF2")
    if isinstance(ar, dict):
        code = str(ar.get("code", "")).strip().lower()
        label = str(ar.get("label", "")).strip().upper()
        return code == "c_abf2" or label in ("OPEN", "OPEN ACCESS")
    return False


def _parse_openaire_authors(raw_authors: Any) -> tuple[str, ...]:
    authors: list[str] = []
    if isinstance(raw_authors, list):
        for a in raw_authors:
            if isinstance(a, dict):
                full = _clean_text(a.get("fullName"))
                if full:
                    authors.append(full)
                    continue
                sur = _clean_text(a.get("surname"))
                first = _clean_text(a.get("name"))
                if sur and first:
                    authors.append(f"{sur}, {first}")
                elif sur:
                    authors.append(sur)
    return tuple(authors)


def _extract_openaire_doi(pids: Any) -> str | None:
    if isinstance(pids, list):
        for p in pids:
            if isinstance(p, dict):
                scheme = str(p.get("scheme", "")).lower()
                val = _clean_text(p.get("value"))
                if scheme == "doi" and val:
                    normalized = _normalize_doi(val)
                    if normalized:
                        return normalized
    return None


def _parse_openaire_record(item: dict[str, Any]) -> PaperRecord | None:
    title = _clean_text(item.get("mainTitle"))
    if not title:
        return None

    authors = _parse_openaire_authors(item.get("authors"))
    pub_date = str(item.get("publicationDate", "")).strip()
    year: int | None = None
    if len(pub_date) >= 4 and pub_date[:4].isdigit():
        year = int(pub_date[:4])

    venue: str | None = None
    container = item.get("container")
    if isinstance(container, dict):
        venue = _clean_text(container.get("name"))
    if not venue:
        publisher = item.get("publisher")
        if isinstance(publisher, str):
            venue = _clean_text(publisher)

    doi = _extract_openaire_doi(item.get("pids"))
    if not doi:
        orig_ids = item.get("originalIds")
        if isinstance(orig_ids, list):
            for oid in orig_ids:
                if isinstance(oid, str):
                    doi = _normalize_doi(oid)
                    if doi:
                        break

    url: str | None = f"https://doi.org/{doi}" if doi else None
    openaire_id = _clean_text(item.get("id"))
    if not url and openaire_id:
        url = f"https://explore.openaire.eu/search/result?id={urllib.parse.quote(openaire_id)}"

    is_oa = _is_access_right_open(item.get("bestAccessRight")) or bool(
        item.get("isGreen") or item.get("green")
    )

    pdf_url: str | None = None
    instances = item.get("instances")
    if isinstance(instances, list):
        for inst in instances:
            if isinstance(inst, dict):
                inst_oa = _is_access_right_open(inst.get("accessRight"))
                u_list = inst.get("urls")
                if isinstance(u_list, list):
                    for u in u_list:
                        if is_open_access_url(u, inst_oa):
                            pdf_url = u
                            is_oa = True
                            break
                if pdf_url:
                    break

    citation_count: int | None = None
    indicators = item.get("indicators")
    if isinstance(indicators, dict):
        cit_impact = indicators.get("citationImpact")
        if isinstance(cit_impact, (int, float)):
            citation_count = int(cit_impact)
        elif isinstance(cit_impact, dict):
            c_val = cit_impact.get("citationCount")
            if isinstance(c_val, (int, float)):
                citation_count = int(c_val)

    abstract: str | None = None
    descriptions = item.get("descriptions")
    if isinstance(descriptions, list):
        for desc in descriptions:
            if isinstance(desc, str):
                cleaned_desc = _clean_text(desc)
                if cleaned_desc:
                    abstract = cleaned_desc
                    break

    return PaperRecord(
        title=title,
        authors=authors,
        year=year,
        venue=venue,
        doi=doi,
        url=url,
        pdf_url=pdf_url,
        citation_count=citation_count,
        influential_citation_count=None,
        is_open_access=is_oa,
        abstract=abstract,
        tldr=None,
        source=Provider.OPENAIRE.value,
        external_id=openaire_id,
    )


def is_open_access_url(u: Any, inst_oa: bool) -> bool:
    return (
        isinstance(u, str)
        and u.startswith(("https://", "http://"))
        and (inst_oa or u.lower().endswith(".pdf"))
    )


def search_openaire(
    params: SearchParams,
    query: str | None = None,
) -> list[PaperRecord]:
    """Search OpenAIRE Graph API v4 for publications matching query parameters."""
    query_str = (query if query is not None else " ".join(params.queries)).strip()
    if not query_str:
        return []

    filter_parts = ["type:publication"]
    if params.year_from is not None:
        filter_parts.append(f"fromPublicationYear:{params.year_from}")
    if params.year_to is not None:
        filter_parts.append(f"toPublicationYear:{params.year_to}")
    if params.oa_only:
        filter_parts.append("accessRight:Open Access")

    sort_param = "relevance:desc"
    if params.sort_by == SortBy.CITATIONS:
        sort_param = "citationCount:desc"
    elif params.sort_by == SortBy.YEAR:
        sort_param = "publicationDate:desc"

    q_dict = {
        "search": query_str,
        "filter": ",".join(filter_parts),
        "sort": sort_param,
        "page_size": str(max(1, min(params.limit, 100))),
    }
    url = f"{OPENAIRE_BASE}/research-products?{urllib.parse.urlencode(q_dict)}"
    payload = _openaire_request_json(url, timeout=params.timeout)
    if not payload:
        return []

    results_raw = payload.get("results")
    if not isinstance(results_raw, list):
        return []

    records: list[PaperRecord] = []
    for item in results_raw:
        if isinstance(item, dict):
            rec = _parse_openaire_record(item)
            if rec is not None:
                records.append(rec)
    return records


def lookup_openaire_paper(
    identifier: str,
    *,
    timeout: float = OPENAIRE_TIMEOUT,
) -> OpenAirePaperLookup:
    """Lookup paper in OpenAIRE v4 by DOI or PID and extract Green OA repository URLs."""
    doi = _normalize_doi(identifier)
    filter_expr = f"pid:{doi}" if doi else f"id:{identifier.strip()}"
    url = f"{OPENAIRE_BASE}/research-products?filter={urllib.parse.quote(filter_expr)}"
    payload = _openaire_request_json(url, timeout=timeout)
    if not payload:
        return OpenAirePaperLookup(paper=None, green_oa_urls=(), datasets=())

    results = payload.get("results")
    if not isinstance(results, list) or not results:
        return OpenAirePaperLookup(paper=None, green_oa_urls=(), datasets=())

    first = next(iter(results))
    if not isinstance(first, dict):
        return OpenAirePaperLookup(paper=None, green_oa_urls=(), datasets=())

    paper = _parse_openaire_record(first)

    green_oa: list[str] = []
    instances = first.get("instances")
    if isinstance(instances, list):
        for inst in instances:
            if isinstance(inst, dict):
                is_open = _is_access_right_open(inst.get("accessRight"))
                urls = inst.get("urls")
                if isinstance(urls, list):
                    for u in urls:
                        if is_open_access_url(u, is_open) and u not in green_oa:
                            green_oa.append(u)

    return OpenAirePaperLookup(
        paper=paper,
        green_oa_urls=tuple(green_oa),
        datasets=(),
    )


def lookup_openaire_green_oa_urls(identifier: str, *, timeout: float = 20.0) -> tuple[str, ...]:
    """Extract Green OA repository URLs for a given DOI (for fallback in pdf-text)."""
    res = lookup_openaire_paper(identifier, timeout=timeout)
    return res.green_oa_urls


def _extract_structure_ids_from_text(*texts: str | None) -> tuple[str, ...]:
    found: list[str] = []
    for t in texts:
        if not t:
            continue
        for m in CCDC_NUMBER_RE.finditer(t):
            num = m.group(1).strip()
            if num and num not in found:
                found.append(num)
    return tuple(found)


def lookup_scholexplorer_links(
    identifier: str,
    *,
    timeout: float = 25.0,
    limit: int = 25,
) -> list[PaperRecord]:
    """Query ScholeXplorer v3 API to discover linked datasets, code repos, and CCDC crystal structures."""
    doi = _normalize_doi(identifier)
    target_pid = doi or identifier.strip()
    if not target_pid:
        return []

    url = f"{SCHOLEXPLORER_BASE}/Links?sourcePid={urllib.parse.quote(target_pid)}"
    raw = _http_get_bytes(url=url, timeout=timeout)
    if not raw:
        return []

    try:
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return []

    if not isinstance(payload, dict):
        return []

    results_raw = payload.get("result")
    if not isinstance(results_raw, list):
        return []

    records: list[PaperRecord] = []
    for rel in results_raw[:limit]:
        if not isinstance(rel, dict):
            continue
        target = rel.get("target")
        if not isinstance(target, dict):
            continue

        target_type = str(target.get("Type", "")).lower()
        title = _clean_text(target.get("Title"))
        if not title:
            continue

        pub_name: str | None = None
        publisher_obj = target.get("Publisher")
        if isinstance(publisher_obj, list):
            names = [
                cleaned_name
                for p in publisher_obj
                if isinstance(p, dict)
                for cleaned_name in (_clean_text(p.get("name")),)
                if cleaned_name is not None
            ]
            pub_name = "; ".join(names) if names else None
        elif isinstance(publisher_obj, dict):
            pub_name = _clean_text(publisher_obj.get("name"))
        elif isinstance(publisher_obj, str):
            pub_name = _clean_text(publisher_obj)

        venue = f"{pub_name} [{target_type}]" if pub_name else f"[{target_type}]"

        t_doi: str | None = None
        t_url: str | None = None
        ext_id: str | None = None
        identifiers = target.get("Identifier")
        if isinstance(identifiers, list):
            for ident in identifiers:
                if isinstance(ident, dict):
                    scheme = str(ident.get("IDScheme", "")).lower()
                    val = _clean_text(ident.get("ID"))
                    id_u = _clean_text(ident.get("IDURL"))
                    if scheme == "doi" and val:
                        t_doi = _normalize_doi(val)
                    if id_u and not t_url:
                        t_url = id_u
                    if val and not ext_id:
                        ext_id = val

        if not t_url and t_doi:
            t_url = f"https://doi.org/{t_doi}"

        rel_type = rel.get("RelationshipType")
        rel_label = "linked"
        if isinstance(rel_type, dict):
            name = _clean_text(rel_type.get("Name"))
            sub = _clean_text(rel_type.get("SubType"))
            if name and sub:
                rel_label = f"{name} / {sub}"
            elif name:
                rel_label = name
            elif sub:
                rel_label = sub

        struct_ids = _extract_structure_ids_from_text(title, pub_name, ext_id)

        records.append(
            PaperRecord(
                title=title,
                authors=(),
                year=None,
                venue=venue,
                doi=t_doi,
                url=t_url,
                pdf_url=None,
                citation_count=None,
                influential_citation_count=None,
                is_open_access=True,
                abstract=None,
                tldr=None,
                source="scholexplorer",
                external_id=ext_id,
                structure_ids=struct_ids,
                resolution_note=f"Scholix link ({rel_label}) for DOI {target_pid}",
            )
        )

    return records
