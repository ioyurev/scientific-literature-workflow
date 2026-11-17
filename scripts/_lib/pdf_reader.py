"""Page-level text extraction from local or Open Access remote PDFs."""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import urllib.parse
from pathlib import Path

from _lib.models import (
    FIRST_INDEX,
    LAST_INDEX,
    OPENALEX_BASE,
    PDF_PAGES_CACHE_VERSION,
    WHITESPACE_RE,
    WILEY_DOI_PREFIXES,
    WILEY_TDM_BASE,
    PdfExtractResult,
    PdfPageExtract,
    _clean_text,
    _get_cache_root,
    _http_get_bytes,
    _http_get_json,
    _log_warn,
    _normalize_doi,
    _term_matches_text,
    _wiley_headers,
    is_bypass_cache,
)

from .openaire_client import lookup_openaire_green_oa_urls


def _parse_page_spec(spec: str | None, total_pages: int) -> list[int]:
    if not spec or not spec.strip():
        return list(range(1, total_pages + 1))
    pages: set[int] = set()
    for part in spec.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            bounds = token.split("-", maxsplit=1)
            start_str = bounds[FIRST_INDEX].strip()
            end_str = bounds[LAST_INDEX].strip()
            if start_str.isdigit() and end_str.isdigit():
                start_p = max(1, int(start_str))
                end_p = min(total_pages, int(end_str))
                for p in range(start_p, end_p + 1):
                    pages.add(p)
        elif token.isdigit():
            page_num = int(token)
            if 1 <= page_num <= total_pages:
                pages.add(page_num)
    return sorted(pages)


def _fetch_wiley_tdm_pdf(source_or_doi: str, timeout: float) -> bytes | None:
    wiley_hdrs = _wiley_headers()
    if not wiley_hdrs:
        return None

    cleaned = source_or_doi.strip()
    if cleaned.startswith(WILEY_TDM_BASE):
        tdm_url = cleaned
    else:
        doi = _normalize_doi(cleaned)
        if not doi:
            return None
        if not doi.startswith(WILEY_DOI_PREFIXES) and "wiley.com" not in cleaned.lower():
            return None
        encoded_doi = urllib.parse.quote(doi, safe="")
        tdm_url = f"{WILEY_TDM_BASE}/{encoded_doi}"

    headers = {"Accept": "application/pdf,*/*"}
    for key in wiley_hdrs:
        headers[key] = wiley_hdrs[key]

    raw = _http_get_bytes(url=tdm_url, timeout=timeout, extra_headers=headers)
    if raw is not None and raw.startswith(b"%PDF-"):
        return raw
    return None


def _fetch_oa_pdf_bytes_for_doi(source_or_doi: str, timeout: float) -> bytes | None:
    wiley_bytes = _fetch_wiley_tdm_pdf(source_or_doi, timeout)
    if wiley_bytes is not None:
        return wiley_bytes

    doi = _normalize_doi(source_or_doi)
    if not doi:
        return None
    encoded_doi = urllib.parse.quote(f"https://doi.org/{doi}", safe=":/")
    work = _http_get_json(url=f"{OPENALEX_BASE}/works/{encoded_doi}", timeout=timeout)

    candidate_urls: list[str] = []
    if work:
        locations = work.get("locations")
        if isinstance(locations, list):
            for loc in locations:
                if isinstance(loc, dict):
                    src_obj = loc.get("source")
                    src_type = src_obj.get("type") if isinstance(src_obj, dict) else None
                    pdf_u = _clean_text(loc.get("pdf_url"))
                    if pdf_u and pdf_u.startswith(("https://", "http://")):
                        if src_type == "repository" and pdf_u not in candidate_urls:
                            candidate_urls.insert(0, pdf_u)
                        elif pdf_u not in candidate_urls:
                            candidate_urls.append(pdf_u)

        for key in ("best_oa_location", "primary_location"):
            loc_obj = work.get(key)
            if isinstance(loc_obj, dict):
                pdf_u = _clean_text(loc_obj.get("pdf_url"))
                if (
                    pdf_u
                    and pdf_u.startswith(("https://", "http://"))
                    and pdf_u not in candidate_urls
                ):
                    candidate_urls.append(pdf_u)

        for cand_url in candidate_urls:
            raw = _http_get_bytes(
                url=cand_url,
                timeout=timeout,
                extra_headers={"Accept": "application/pdf,*/*"},
            )
            if raw is not None and raw.startswith(b"%PDF-"):
                return raw

    # Fallback: query OpenAIRE for Green OA repository copies
    green_oa_urls = lookup_openaire_green_oa_urls(doi, timeout=timeout)
    for green_url in green_oa_urls:
        if green_url in candidate_urls:
            continue
        raw_green = _http_get_bytes(
            url=green_url,
            timeout=timeout,
            extra_headers={"Accept": "application/pdf,*/*"},
        )
        if raw_green is not None and raw_green.startswith(b"%PDF-"):
            return raw_green

    return None


SLUG_CLEAN_RE = re.compile(r"[^a-z0-9._-]+")


def _compute_pdf_cache_key(cleaned_source: str) -> str:
    if not cleaned_source.startswith(("https://", "http://")):
        local_p = Path(cleaned_source)
        if local_p.is_file():
            stat = local_p.stat()
            fingerprint = f"{local_p.resolve()}:{stat.st_size}:{stat.st_mtime_ns}"
            h = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:16]
            return f"local_{local_p.stem[:40]}_{h}"

    doi = _normalize_doi(cleaned_source)
    if doi:
        slug = SLUG_CLEAN_RE.sub("_", doi.lower()).strip("_")[:60]
        h = hashlib.sha256(doi.encode("utf-8")).hexdigest()[:10]
        return f"doi_{slug}_{h}"

    h = hashlib.sha256(cleaned_source.encode("utf-8")).hexdigest()[:20]
    return f"url_{h}"


def _load_cached_pages(pages_cache_path: Path) -> list[PdfPageExtract] | None:
    if is_bypass_cache() or not pages_cache_path.is_file():
        return None
    try:
        payload = json.loads(pages_cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("version") != PDF_PAGES_CACHE_VERSION:
        return None
    raw_pages = payload.get("pages")
    if not isinstance(raw_pages, list):
        return None
    pages: list[PdfPageExtract] = []
    for item in raw_pages:
        if isinstance(item, dict):
            p_num = item.get("page_number")
            p_txt = item.get("text")
            if isinstance(p_num, int) and isinstance(p_txt, str):
                pages.append(PdfPageExtract(page_number=p_num, text=p_txt))
    return pages if pages else None


def _save_cached_pages(
    pages_cache_path: Path,
    *,
    source: str,
    pages: list[PdfPageExtract],
) -> None:
    try:
        pages_cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": PDF_PAGES_CACHE_VERSION,
            "source": source,
            "pages": [
                {"page_number": p.page_number, "text": p.text} for p in pages
            ],
        }
        tmp_path = pages_cache_path.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )
        tmp_path.replace(pages_cache_path)
    except OSError:
        pass


def run_pdf_text(
    *,
    source: str,
    pages_spec: str | None,
    query_terms: tuple[str, ...],
    max_chars: int,
    timeout: float,
) -> PdfExtractResult:
    cleaned_source = source.strip()
    cache_dir = _get_cache_root() / "pdf"
    cache_key = _compute_pdf_cache_key(cleaned_source)
    pdf_cache_path = cache_dir / f"{cache_key}.pdf"
    pages_cache_path = cache_dir / f"{cache_key}.pages.json"

    local_file = (
        Path(cleaned_source)
        if not cleaned_source.startswith(("https://", "http://"))
        and Path(cleaned_source).is_file()
        else None
    )
    resolved_pdf_path = str(local_file.resolve()) if local_file else str(pdf_cache_path)

    all_pages = _load_cached_pages(pages_cache_path)
    if all_pages is None:
        raw_bytes: bytes | None = None
        if local_file is not None:
            raw_bytes = local_file.read_bytes()
        elif not is_bypass_cache() and pdf_cache_path.is_file():
            try:
                cached_b = pdf_cache_path.read_bytes()
                if cached_b.startswith(b"%PDF-"):
                    raw_bytes = cached_b
            except OSError:
                pass

        if raw_bytes is None:
            if not cleaned_source.startswith(("https://", "http://")) and _normalize_doi(
                cleaned_source
            ):
                raw_bytes = _fetch_oa_pdf_bytes_for_doi(cleaned_source, timeout)
                if raw_bytes is None:
                    _log_warn(
                        f"No accessible Open Access PDF mirror found for DOI '{cleaned_source}'."
                    )
                    sys.exit(2)
            elif cleaned_source.startswith(("https://", "http://")):
                if "wiley.com" in cleaned_source.lower():
                    raw_bytes = _fetch_wiley_tdm_pdf(cleaned_source, timeout)
                if raw_bytes is None or not raw_bytes.startswith(b"%PDF-"):
                    raw_bytes = _http_get_bytes(
                        url=cleaned_source,
                        timeout=timeout,
                        extra_headers={"Accept": "application/pdf,*/*"},
                    )
                if raw_bytes is None or not raw_bytes.startswith(b"%PDF-"):
                    raw_bytes = _fetch_oa_pdf_bytes_for_doi(cleaned_source, timeout)
                if raw_bytes is None or not raw_bytes.startswith(b"%PDF-"):
                    _log_warn(
                        f"Source '{source}' did not return a valid PDF stream "
                        "(publisher HTTP 403 / Cloudflare challenge). "
                        "Use 'zotero-cli read' if the item is in local Zotero, or ask the user for the PDF."
                    )
                    sys.exit(2)
            else:
                _log_warn(f"Local PDF file not found: {source}")
                sys.exit(2)

            if local_file is None and raw_bytes.startswith(b"%PDF-"):
                try:
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    tmp_pdf = pdf_cache_path.with_suffix(".tmp")
                    tmp_pdf.write_bytes(raw_bytes)
                    tmp_pdf.replace(pdf_cache_path)
                except OSError:
                    pass

        try:
            import pypdf  # type: ignore[import-not-found]
        except ImportError:
            _log_warn(
                "pypdf is required for 'pdf-text'. Invoke via: "
                "uv run --script .agents/skills/scientific-literature-workflow/scripts/lit_search.py pdf-text ..."
            )
            sys.exit(1)

        reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
        all_pages = []
        for idx in range(len(reader.pages)):
            raw_text = reader.pages[idx].extract_text() or ""
            cleaned_txt = WHITESPACE_RE.sub(" ", raw_text).strip()
            all_pages.append(PdfPageExtract(page_number=idx + 1, text=cleaned_txt))
        _save_cached_pages(pages_cache_path, source=cleaned_source, pages=all_pages)

    total_pages = len(all_pages)
    selected_set = set(_parse_page_spec(pages_spec, total_pages))

    extracted: list[PdfPageExtract] = []
    accumulated_chars = 0
    truncated = False

    for page_item in all_pages:
        if page_item.page_number not in selected_set or not page_item.text:
            continue
        if query_terms and not any(
            _term_matches_text(t, page_item.text) for t in query_terms
        ):
            continue

        remaining = max_chars - accumulated_chars
        if remaining <= 0:
            truncated = True
            break
        text_slice = page_item.text
        if len(text_slice) > remaining:
            text_slice = text_slice[:remaining]
            truncated = True
        extracted.append(
            PdfPageExtract(page_number=page_item.page_number, text=text_slice)
        )
        accumulated_chars += len(text_slice)
        if truncated:
            break

    return PdfExtractResult(
        source=source,
        total_pages=total_pages,
        extracted_pages=tuple(extracted),
        truncated=truncated,
        cached_pdf_path=resolved_pdf_path,
    )
