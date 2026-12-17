"""Multi-seed citation graph expansion (OpenAlex, Semantic Scholar, OpenCitations)."""

from __future__ import annotations

import json
import urllib.parse
from dataclasses import replace
from typing import Any

from _lib.citation_resolver import _lookup_openalex_raw, run_paper_lookup
from _lib.http_client import (
    _http_get_bytes,
    _http_get_json,
    _s2_headers,
    is_s2_disabled_for_process,
)
from _lib.models import (
    LAST_INDEX,
    MAX_OPENALEX_BATCH,
    OPENALEX_BASE,
    OPENCITATIONS_BASE,
    S2_BASE,
    S2_CIT_FIELDS,
    S2_REF_FIELDS,
    GraphMode,
    GraphResult,
    PaperRecord,
    Provider,
    _clean_text,
    _merge_records,
    _normalize_doi,
    _normalize_title_key,
)
from _lib.parsers import _parse_openalex_work, _parse_s2_paper


def _fetch_s2_edges(
    *,
    seed_id: str,
    direction: str,
    timeout: float,
) -> list[PaperRecord]:
    if is_s2_disabled_for_process():
        return []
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
        key = f"doi:{record.doi}" if record.doi else f"title:{_normalize_title_key(record.title)}"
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
