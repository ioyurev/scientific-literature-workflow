"""OpenAIRE OAuth2/OIDC/AAI token management and authenticated JSON transport."""

from __future__ import annotations

import base64
import http.client
import json
import os
import ssl
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .http_client import _get_env_secret, urlopen_read_with_retry
from .models import (
    OPENAIRE_AAI_TOKEN_URL,
    OPENAIRE_OIDC_TOKEN_URL,
    _get_cache_root,
    _log_warn,
)

OPENAIRE_TIMEOUT = 35.0
OPENAIRE_TOKEN_EXPIRY_BUFFER = 60.0
OPENAIRE_DEFAULT_EXPIRES_IN = 3600
OPENAIRE_SESSION_FILENAME = "openaire_session.json"
USER_AGENT = "ScientificLiteratureWorkflow/1.1 (mailto:research-agent@example.org)"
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
    refresh_token: str | None = None


@dataclass(frozen=True)
class _AaiExchangeResult:
    access_token: str | None = None
    expires_in: int = OPENAIRE_DEFAULT_EXPIRES_IN
    refresh_token: str | None = None
    rejected: bool = False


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
            rf_raw = payload.get("refresh_token")
            rf_clean = rf_raw.strip() if isinstance(rf_raw, str) and rf_raw.strip() else None
            if isinstance(token, str) and token.strip() and isinstance(exp, (int, float)):
                return OpenAireSession(
                    access_token=token.strip(),
                    expires_at=float(exp),
                    refresh_token=rf_clean,
                )
    except (OSError, json.JSONDecodeError):
        pass
    return None


def _save_session_cache(
    access_token: str,
    expires_in: int,
    *,
    refresh_token: str | None = None,
) -> None:
    path = _get_session_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        expires_at = time.time() + float(expires_in)
        data: dict[str, Any] = {
            "access_token": access_token,
            "expires_at": expires_at,
            "saved_at": time.time(),
        }
        if refresh_token and refresh_token.strip():
            data["refresh_token"] = refresh_token.strip()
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
        if err.code in (400, 401, 403, 410):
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


def _exchange_aai_refresh_token(refresh_token: str) -> _AaiExchangeResult:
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
                new_rf = data.get("refresh_token")
                rf_clean = new_rf.strip() if isinstance(new_rf, str) and new_rf.strip() else None
                return _AaiExchangeResult(
                    access_token=acc_tok.strip(),
                    expires_in=exp_in,
                    refresh_token=rf_clean,
                )
    except urllib.error.HTTPError as err:
        if err.code in (400, 401, 403, 410):
            return _AaiExchangeResult(rejected=True)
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
    return _AaiExchangeResult()


def get_openaire_access_token(*, force_refresh: bool = False) -> str | None:
    """Obtain active OpenAIRE access token according to credential hierarchy.

    1. Checks cached openaire_session.json (if valid and not force_refresh).
    2. Uses OIDC client_credentials (OPENAIRE_CLIENT_ID + OPENAIRE_CLIENT_SECRET).
    3. Uses cached rotated refresh_token or OPENAIRE_REFRESH_TOKEN via AAI endpoint.
    4. Falls back to static OPENAIRE_API_TOKEN.
    5. Returns None if unconfigured or expired (Graph v4 works unauthenticated at 60 req/h).
    """
    global _AAI_REFRESH_FAILED_IN_PROCESS
    cached = _load_session_cache()
    if (
        not force_refresh
        and cached is not None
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

    env_rf = _get_env_secret("OPENAIRE_REFRESH_TOKEN")
    rf_candidates: list[str] = []
    if cached is not None and cached.refresh_token:
        rf_candidates.append(cached.refresh_token)
    if env_rf and env_rf not in rf_candidates:
        rf_candidates.append(env_rf)

    if rf_candidates and not _AAI_REFRESH_FAILED_IN_PROCESS:
        for idx, rf_candidate in enumerate(rf_candidates):
            res = _exchange_aai_refresh_token(rf_candidate)
            if res.access_token:
                persisted_rf = res.refresh_token or (
                    cached.refresh_token if cached is not None else None
                )
                _save_session_cache(
                    res.access_token,
                    res.expires_in,
                    refresh_token=persisted_rf,
                )
                return res.access_token
            if res.rejected:
                if idx + 1 < len(rf_candidates):
                    continue
                _AAI_REFRESH_FAILED_IN_PROCESS = True
                _clear_session_cache()
                _log_warn(
                    "OpenAIRE refresh token rejected. "
                    "Using unauthenticated OpenAIRE Graph v4 (60 req/h) for this run; "
                    "configure OPENAIRE_CLIENT_ID/SECRET or renew OPENAIRE_REFRESH_TOKEN."
                )
                break
            break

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
    if cached is None:
        return False
    return bool(cached.refresh_token or (cached.access_token and cached.expires_at > time.time()))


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
            new_token = get_openaire_access_token(force_refresh=True)
            if not new_token:
                _clear_session_cache()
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
