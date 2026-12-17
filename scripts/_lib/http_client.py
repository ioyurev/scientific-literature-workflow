"""HTTP/TLS transport with retries, disk caching, and API credential helpers."""

from __future__ import annotations

import hashlib
import http.client
import inspect
import json
import os
import ssl
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from _lib.models import (
    FIRST_INDEX,
    HTTP_CACHE_TTL_SECONDS,
    LAST_INDEX,
    S2_BASE,
    USER_AGENT,
    WILEY_TDM_BASE,
    _get_cache_root,
    _log_warn,
    is_bypass_cache,
)

_S2_DISABLED_FOR_PROCESS = False
_WILEY_DISABLED_FOR_PROCESS = False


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
    if not is_binary_pdf_req and not is_bypass_cache():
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
