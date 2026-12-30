"""Page-level text extraction from local or Open Access remote PDFs."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

from _lib.http_client import (
    _http_get_bytes,
    _http_get_json,
    _wiley_headers,
    is_wiley_disabled_for_process,
)
from _lib.models import (
    FIRST_INDEX,
    LAST_INDEX,
    OPENALEX_BASE,
    PDF_PAGES_CACHE_VERSION,
    WHITESPACE_RE,
    WILEY_DOI_PREFIXES,
    WILEY_TDM_BASE,
    ExternalPdfResolverConfig,
    PdfExtractResult,
    PdfPageExtract,
    PdfTermHitSummary,
    _clean_text,
    _get_cache_root,
    _log_warn,
    _normalize_doi,
    _term_matches_text,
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
    if is_wiley_disabled_for_process():
        return None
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


def _build_external_resolver_argv(
    doi: str,
    config: ExternalPdfResolverConfig,
) -> list[str]:
    return [*config.cmd, doi]


def _terminate_process_tree(proc: subprocess.Popen[bytes]) -> None:
    if os.name == "nt":
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=5.0,
                check=False,
            )
    with contextlib.suppress(OSError):
        proc.kill()
    for pipe in (proc.stdout, proc.stderr):
        if pipe is not None:
            with contextlib.suppress(OSError):
                pipe.close()
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        proc.wait(timeout=3.0)


def _invoke_external_pdf_resolver(
    doi: str,
    config: ExternalPdfResolverConfig,
) -> bytes | None:
    cmd_args = _build_external_resolver_argv(doi, config)
    try:
        proc = subprocess.Popen(
            cmd_args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as exc:
        _log_warn(f"External PDF resolver failed for DOI '{doi}' ({type(exc).__name__}).")
        return None
    try:
        comm_result = proc.communicate(timeout=config.timeout_s)
        stdout_bytes = next(iter(comm_result), b"")
    except subprocess.TimeoutExpired:
        _terminate_process_tree(proc)
        _log_warn(f"External PDF resolver failed for DOI '{doi}' (TimeoutExpired).")
        return None
    if proc.returncode == 0 and stdout_bytes.startswith(b"%PDF-"):
        return stdout_bytes
    _log_warn(f"External PDF resolver could not retrieve DOI '{doi}' (exit={proc.returncode}).")
    return None


def _fetch_oa_pdf_bytes_for_doi(
    source_or_doi: str,
    timeout: float,
    *,
    external_resolver_config: ExternalPdfResolverConfig | None = None,
) -> bytes | None:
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

    if external_resolver_config is not None:
        ext_bytes = _invoke_external_pdf_resolver(doi, external_resolver_config)
        if ext_bytes is not None:
            return ext_bytes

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
    return pages or None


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
            "pages": [{"page_number": p.page_number, "text": p.text} for p in pages],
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
    external_resolver_config: ExternalPdfResolverConfig | None = None,
) -> PdfExtractResult:
    cleaned_source = source.strip()
    cache_dir = _get_cache_root() / "pdf"
    cache_key = _compute_pdf_cache_key(cleaned_source)
    pdf_cache_path = cache_dir / f"{cache_key}.pdf"
    pages_cache_path = cache_dir / f"{cache_key}.pages.json"

    local_file = (
        Path(cleaned_source)
        if not cleaned_source.startswith(("https://", "http://")) and Path(cleaned_source).is_file()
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
                raw_bytes = _fetch_oa_pdf_bytes_for_doi(
                    cleaned_source,
                    timeout,
                    external_resolver_config=external_resolver_config,
                )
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
                    raw_bytes = _fetch_oa_pdf_bytes_for_doi(
                        cleaned_source,
                        timeout,
                        external_resolver_config=external_resolver_config,
                    )
                if raw_bytes is None or not raw_bytes.startswith(b"%PDF-"):
                    if _normalize_doi(cleaned_source) is None:
                        _log_warn(
                            f"Source '{source}' did not return a valid PDF stream and contains no DOI, "
                            "so DOI-based fallbacks (OA mirrors, Wiley TDM, PDF_RESOLVER_CMD) were skipped. "
                            "Re-run with the article DOI instead of the publisher URL, "
                            "use 'zotero-cli read' if available locally, or ask the user for the PDF."
                        )
                    else:
                        _log_warn(
                            f"Source '{source}' did not return a valid PDF stream "
                            "and DOI-based fallbacks yielded no accessible PDF. "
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
            import pypdf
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
    summaries = (
        _summarize_pdf_term_hits(all_pages, selected_set, query_terms) if query_terms else ()
    )

    extracted: list[PdfPageExtract] = []
    accumulated_chars = 0
    truncated = False

    for page_item in all_pages:
        if page_item.page_number not in selected_set or not page_item.text:
            continue
        if query_terms and not any(_term_matches_text(t, page_item.text) for t in query_terms):
            continue

        remaining = max_chars - accumulated_chars
        if remaining <= 0:
            truncated = True
            break
        text_slice = page_item.text
        if len(text_slice) > remaining:
            text_slice = text_slice[:remaining]
            truncated = True
        extracted.append(PdfPageExtract(page_number=page_item.page_number, text=text_slice))
        accumulated_chars += len(text_slice)
        if truncated:
            break

    return PdfExtractResult(
        source=source,
        total_pages=total_pages,
        extracted_pages=tuple(extracted),
        truncated=truncated,
        cached_pdf_path=resolved_pdf_path,
        term_summaries=summaries,
    )


def _summarize_pdf_term_hits(
    all_pages: list[PdfPageExtract],
    selected_set: set[int],
    query_terms: tuple[str, ...],
) -> tuple[PdfTermHitSummary, ...]:
    out: list[PdfTermHitSummary] = []
    for term in query_terms:
        cleaned = term.strip()
        if not cleaned:
            continue
        pat = re.compile(re.escape(cleaned), re.IGNORECASE)
        hit_pages: list[int] = []
        snippets: list[str] = []
        total_hits = 0
        for page_item in all_pages:
            if page_item.page_number not in selected_set or not page_item.text:
                continue
            if not _term_matches_text(cleaned, page_item.text):
                continue
            matches = list(pat.finditer(page_item.text))
            page_count = len(matches) if matches else 1
            total_hits += page_count
            hit_pages.append(page_item.page_number)
            for m in matches:
                if len(snippets) >= 4:
                    break
                start = max(0, m.start() - 100)
                end = min(len(page_item.text), m.end() + 140)
                ctx = WHITESPACE_RE.sub(" ", page_item.text[start:end]).strip()
                snippets.append(f"[p.{page_item.page_number}] {ctx}")
        out.append(
            PdfTermHitSummary(
                term=cleaned,
                total_hits=total_hits,
                pages=tuple(hit_pages),
                snippets=tuple(snippets),
            )
        )
    return tuple(out)
