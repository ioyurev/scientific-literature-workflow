"""OpenAIRE Graph API v4, ScholeXplorer v3, and AAI token client."""

from __future__ import annotations

import base64
import http.client
import json
import os
import re
import ssl
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import (
    OPENAIRE_AAI_TOKEN_URL,
    OPENAIRE_BASE,
    OPENAIRE_OIDC_TOKEN_URL,
    SCHOLEXPLORER_BASE,
    PaperRecord,
    Provider,
    SearchParams,
    SortBy,
    _clean_text,
    _get_cache_root,
    _get_env_secret,
    _http_get_bytes,
    _log_warn,
    _normalize_doi,
    urlopen_read_with_retry,
)

OPENAIRE_TIMEOUT = 35.0
OPENAIRE_TOKEN_EXPIRY_BUFFER = 60.0
OPENAIRE_DEFAULT_EXPIRES_IN = 3600
OPENAIRE_SESSION_FILENAME = "openaire_session.json"
USER_AGENT = "ScientificLiteratureWorkflow/1.1 (mailto:research-agent@example.org)"
CCDC_NUMBER_RE = re.compile(r"\b(?:CCDC|CSD)\s*[-:]?\s*(\d{5,8})\b", re.IGNORECASE)
_AAI_REFRESH_FAILED_IN_PROCESS = False
_OIDC_CLIENT_FAILED_IN_PROCESS = False


def reset_openaire_runtime_state() -> None:
    global _AAI_REFRESH_FAILED_IN_PROCESS, _OIDC_CLIENT_FAILED_IN_PROCESS
    _AAI_REFRESH_FAILED_IN_PROCESS = False
    _OIDC_CLIENT_FAILED_IN_PROCESS = False


@dataclass(frozen=True)
class OpenAireSession:
    access_token: str
    expires_at: float


@dataclass(frozen=True)
class OpenAirePaperLookup:
    paper: PaperRecord | None
    green_oa_urls: tuple[str, ...]
    datasets: tuple[PaperRecord, ...]


def _get_session_cache_path() -> Path:
    return _get_cache_root() / OPENAIRE_SESSION_FILENAME


def _load_session_cache() -> OpenAireSession | None:
    path = _get_session_cache_path()
    if not path.is_file():
        return None
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
        payload = json.loads(raw)
        if isinstance(payload, dict):
            token = payload.get("access_token")
            exp = payload.get("expires_at")
            if isinstance(token, str) and token.strip() and isinstance(exp, (int, float)):
                return OpenAireSession(access_token=token.strip(), expires_at=float(exp))
    except (OSError, json.JSONDecodeError):
        pass
    return None


def _save_session_cache(access_token: str, expires_in: int) -> None:
    path = _get_session_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        expires_at = time.time() + float(expires_in)
        data = {
            "access_token": access_token,
            "expires_at": expires_at,
            "saved_at": time.time(),
        }
        serialized = json.dumps(data, indent=2)
        tmp_dir = path.parent
        with tempfile.NamedTemporaryFile("w", dir=tmp_dir, delete=False, encoding="utf-8") as tf:
            tf.write(serialized)
            tf.flush()
            os.fsync(tf.fileno())
            tmp_name = tf.name
        Path(tmp_name).replace(path)
    except OSError as err:
        _log_warn(f"Failed to atomically persist OpenAIRE session cache: {err}")


def _clear_session_cache() -> None:
    path = _get_session_cache_path()
    try:
        if path.is_file():
            path.unlink(missing_ok=True)
    except OSError:
        pass


def _exchange_oidc_client_credentials(client_id: str, client_secret: str) -> str | None:
    global _OIDC_CLIENT_FAILED_IN_PROCESS
    if _OIDC_CLIENT_FAILED_IN_PROCESS:
        return None
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode("ascii")
    body = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode("ascii")
    req = urllib.request.Request(
        url=OPENAIRE_OIDC_TOKEN_URL,
        data=body,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": f"Basic {basic}",
        },
        method="POST",
    )
    try:
        raw_bytes = urlopen_read_with_retry(req, timeout=15.0, max_attempts=2)
        data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        if isinstance(data, dict):
            acc_tok = data.get("access_token")
            if isinstance(acc_tok, str) and acc_tok.strip():
                exp_in = int(data.get("expires_in", OPENAIRE_DEFAULT_EXPIRES_IN))
                _save_session_cache(acc_tok.strip(), exp_in)
                return acc_tok.strip()
    except urllib.error.HTTPError as err:
        if err.code in (400, 401, 403):
            _OIDC_CLIENT_FAILED_IN_PROCESS = True
        _log_warn(f"Failed to obtain OpenAIRE OIDC client token: HTTP {err.code}")
    except (
        urllib.error.URLError,
        ssl.SSLError,
        TimeoutError,
        http.client.HTTPException,
        OSError,
        json.JSONDecodeError,
    ) as err:
        _log_warn(f"Failed to obtain OpenAIRE OIDC client token: {err}")
    return None


def get_openaire_access_token(*, force_refresh: bool = False) -> str | None:
    """Obtain active OpenAIRE access token according to credential hierarchy.

    1. Checks cached openaire_session.json (if valid and not force_refresh).
    2. Uses OIDC client_credentials (OPENAIRE_CLIENT_ID + OPENAIRE_CLIENT_SECRET).
    3. Uses OPENAIRE_REFRESH_TOKEN to fetch fresh access_token via AAI endpoint.
    4. Falls back to static OPENAIRE_API_TOKEN.
    5. Returns None if unconfigured or expired (Graph v4 works unauthenticated at 60 req/h).
    """
    global _AAI_REFRESH_FAILED_IN_PROCESS
    if not force_refresh:
        cached = _load_session_cache()
        if (
            cached is not None
            and cached.access_token
            and cached.expires_at > time.time() + OPENAIRE_TOKEN_EXPIRY_BUFFER
        ):
            return cached.access_token

    client_id = _get_env_secret("OPENAIRE_CLIENT_ID")
    client_secret = _get_env_secret("OPENAIRE_CLIENT_SECRET")
    if client_id and client_secret:
        oidc_tok = _exchange_oidc_client_credentials(client_id, client_secret)
        if oidc_tok:
            return oidc_tok

    refresh_token = _get_env_secret("OPENAIRE_REFRESH_TOKEN")
    if refresh_token and not _AAI_REFRESH_FAILED_IN_PROCESS:
        encoded_rf = urllib.parse.quote(refresh_token)
        url = f"{OPENAIRE_AAI_TOKEN_URL}?refreshToken={encoded_rf}"
        req = urllib.request.Request(
            url=url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            method="GET",
        )
        try:
            raw_bytes = urlopen_read_with_retry(req, timeout=15.0, max_attempts=2)
            data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
            if isinstance(data, dict):
                acc_tok = data.get("access_token")
                if isinstance(acc_tok, str) and acc_tok.strip():
                    exp_in = int(data.get("expires_in", OPENAIRE_DEFAULT_EXPIRES_IN))
                    _save_session_cache(acc_tok.strip(), exp_in)
                    return acc_tok.strip()
        except urllib.error.HTTPError as err:
            if err.code in (400, 401, 403):
                _AAI_REFRESH_FAILED_IN_PROCESS = True
                _clear_session_cache()
                _log_warn(
                    f"OpenAIRE refresh token rejected (HTTP {err.code}). "
                    "Using unauthenticated OpenAIRE Graph v4 (60 req/h) for this run; "
                    "configure OPENAIRE_CLIENT_ID/SECRET or renew OPENAIRE_REFRESH_TOKEN."
                )
            else:
                _log_warn(f"Failed to refresh OpenAIRE access token via AAI: {err}")
        except (
            urllib.error.URLError,
            ssl.SSLError,
            TimeoutError,
            http.client.HTTPException,
            OSError,
            json.JSONDecodeError,
        ) as err:
            _log_warn(f"Failed to refresh OpenAIRE access token via AAI: {err}")

    api_token = _get_env_secret("OPENAIRE_API_TOKEN")
    if api_token:
        return api_token

    return None


def has_openaire_credentials() -> bool:
    """Check if any OpenAIRE credentials are configured or cached."""
    if (
        (_get_env_secret("OPENAIRE_CLIENT_ID") and _get_env_secret("OPENAIRE_CLIENT_SECRET"))
        or _get_env_secret("OPENAIRE_REFRESH_TOKEN")
        or _get_env_secret("OPENAIRE_API_TOKEN")
    ):
        return True
    cached = _load_session_cache()
    return bool(cached is not None and cached.access_token and cached.expires_at > time.time())


def _openaire_request_json(url: str, *, timeout: float = OPENAIRE_TIMEOUT) -> dict[str, Any] | None:
    """Perform HTTP GET against OpenAIRE with token auth and automatic 401 retry."""
    token = get_openaire_access_token()
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url=url, headers=headers, method="GET")
    try:
        data = urlopen_read_with_retry(req, timeout=timeout)
        parsed = json.loads(data.decode("utf-8", errors="replace"))
        return parsed if isinstance(parsed, dict) else None
    except urllib.error.HTTPError as exc:
        if exc.code == 401 and token:
            _log_warn(
                "HTTP 401 Unauthorized for OpenAIRE API: invalidating session token and retrying."
            )
            _clear_session_cache()
            new_token = get_openaire_access_token(force_refresh=True)
            retry_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
            if new_token:
                retry_headers["Authorization"] = f"Bearer {new_token}"
            retry_req = urllib.request.Request(url=url, headers=retry_headers, method="GET")
            try:
                retry_data = urlopen_read_with_retry(retry_req, timeout=timeout)
                retry_parsed = json.loads(retry_data.decode("utf-8", errors="replace"))
                return retry_parsed if isinstance(retry_parsed, dict) else None
            except (
                urllib.error.HTTPError,
                urllib.error.URLError,
                ssl.SSLError,
                TimeoutError,
                http.client.HTTPException,
                OSError,
                json.JSONDecodeError,
            ) as retry_err:
                _log_warn(f"Retry after 401 failed for {url}: {retry_err}")
                return None
        _log_warn(f"OpenAIRE HTTP {exc.code} for URL: {url}")
        return None
    except (
        urllib.error.URLError,
        ssl.SSLError,
        TimeoutError,
        http.client.HTTPException,
        OSError,
        json.JSONDecodeError,
    ) as exc:
        _log_warn(f"OpenAIRE network error for {url}: {exc}")
        return None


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
