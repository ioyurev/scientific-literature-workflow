"""Identifier lookup and bibliographic citation resolution across providers."""

from __future__ import annotations

import re
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from typing import Any

from _lib.datacite_client import _lookup_datacite_single, find_related_datacite_datasets
from _lib.http_client import (
    _get_env_secret,
    _http_get_bytes,
    _http_get_json,
    _s2_headers,
    is_s2_disabled_for_process,
)
from _lib.models import (
    ARXIV_BASE,
    ARXIV_ID_RE,
    ATOM_NS,
    CROSSREF_BASE,
    DOI_RE,
    FIRST_INDEX,
    OPENALEX_BASE,
    OPENALEX_ID_RE,
    S2_BASE,
    S2_HEX_ID_RE,
    S2_PAPER_FIELDS,
    STOPWORDS,
    WORD_TOKEN_RE,
    YEAR_TOKEN_RE,
    PaperRecord,
    Provider,
    _deduplicate_papers,
    _log_warn,
    _normalize_doi,
)
from _lib.mp_client import (
    extract_mp_formula_from_osti_title,
    format_mp_inline_summary,
    lookup_mp_materials,
)
from _lib.openaire_auth import has_openaire_credentials
from _lib.openaire_client import (
    lookup_openaire_paper,
    lookup_scholexplorer_links,
)
from _lib.parsers import (
    _parse_arxiv_entry,
    _parse_crossref_work,
    _parse_openalex_work,
    _parse_s2_paper,
)
from _lib.render import _format_author_label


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
    if is_s2_disabled_for_process():
        return None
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
    year_ok = not expected_years or (
        record.year is not None and any(abs(record.year - y) <= 1 for y in expected_years)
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
            q_params = urllib.parse.urlencode({"query.bibliographic": q_text, "rows": "5"})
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
            target_id = embedded_doi or ident
            direct_rec = _lookup_by_exact_id(target_id, provider=provider, timeout=timeout)
            if direct_rec is not None:
                if not effective_verify or _record_matches_verification(
                    direct_rec, effective_verify
                ):
                    if not direct_rec.pdf_url:
                        oaire_lookup = lookup_openaire_paper(target_id, timeout=timeout)
                        if oaire_lookup.green_oa_urls:
                            direct_rec = replace(
                                direct_rec,
                                pdf_url=next(iter(oaire_lookup.green_oa_urls)),
                                is_open_access=True,
                            )
                    if (
                        direct_rec.doi
                        and direct_rec.doi.startswith("10.17188/")
                        and _get_env_secret("MP_API_KEY")
                    ):
                        osti_formula = extract_mp_formula_from_osti_title(direct_rec.title)
                        if osti_formula:
                            mp_recs = lookup_mp_materials([osti_formula], timeout=timeout)
                            mp_text = format_mp_inline_summary(mp_recs)
                            if mp_text:
                                direct_rec = replace(direct_rec, mp_summary=mp_text)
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
