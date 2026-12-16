"""Classical unit tests for the neutral external PDF resolver hook."""
# pytest asserts and monkeypatched keyword signatures

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from _lib.models import ExternalPdfResolverConfig, parse_external_pdf_resolver_cmd
from _lib.pdf_reader import (
    _build_external_resolver_argv,
    _fetch_oa_pdf_bytes_for_doi,
    _invoke_external_pdf_resolver,
)


def test_parse_external_pdf_resolver_cmd() -> None:
    assert parse_external_pdf_resolver_cmd("") is None
    assert parse_external_pdf_resolver_cmd("   ") is None
    cfg = parse_external_pdf_resolver_cmd(
        'uv run --no-project --directory "some/path" resolve-pdf',
        timeout_s=25.0,
    )
    assert cfg == ExternalPdfResolverConfig(
        cmd=("uv", "run", "--no-project", "--directory", "some/path", "resolve-pdf"),
        timeout_s=25.0,
    )


def test_external_resolver_used_only_after_oa_sources_fail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    helper = tmp_path / "stub_resolver.py"
    helper.write_text(
        "import sys\nsys.stdout.buffer.write(b'%PDF-1.7 external')\n",
        encoding="utf-8",
    )
    cfg = ExternalPdfResolverConfig(cmd=(sys.executable, str(helper)), timeout_s=10.0)

    def fake_oa_json(url: str, timeout: float) -> dict[str, object]:
        _ = (url, timeout)
        return {
            "locations": [{"source": {"type": "repository"}, "pdf_url": "https://oa.test/p.pdf"}]
        }

    def fake_oa_bytes(url: str, timeout: float, extra_headers: object = None) -> bytes:
        _ = (url, timeout, extra_headers)
        return b"%PDF-1.4 openalex"

    def fake_empty_bytes(url: str, timeout: float, extra_headers: object = None) -> None:
        _ = (url, timeout, extra_headers)

    def fake_no_green(doi: str, timeout: float) -> tuple[str, ...]:
        _ = (doi, timeout)
        return ()

    monkeypatch.setattr("_lib.pdf_reader._fetch_wiley_tdm_pdf", lambda _src, _to: None)
    monkeypatch.setattr("_lib.pdf_reader._http_get_json", fake_oa_json)
    monkeypatch.setattr("_lib.pdf_reader._http_get_bytes", fake_oa_bytes)
    monkeypatch.setattr("_lib.pdf_reader.lookup_openaire_green_oa_urls", fake_no_green)

    oa_bytes = _fetch_oa_pdf_bytes_for_doi(
        "10.1016/j.test.2025",
        timeout=10.0,
        external_resolver_config=cfg,
    )
    assert oa_bytes == b"%PDF-1.4 openalex"

    monkeypatch.setattr("_lib.pdf_reader._http_get_bytes", fake_empty_bytes)
    ext_bytes = _fetch_oa_pdf_bytes_for_doi(
        "10.1016/j.test.2025",
        timeout=10.0,
        external_resolver_config=cfg,
    )
    assert ext_bytes == b"%PDF-1.7 external"


def test_external_resolver_does_not_leak_child_stderr(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    helper = tmp_path / "failing_resolver.py"
    helper.write_text(
        "import sys\nsys.stderr.write('SENSITIVE_EXTERNAL_HOST_TOKEN\\n')\nsys.exit(2)\n",
        encoding="utf-8",
    )
    cfg = ExternalPdfResolverConfig(cmd=(sys.executable, str(helper)), timeout_s=10.0)

    def fake_none_json(url: str, timeout: float) -> None:
        _ = (url, timeout)

    def fake_no_green(doi: str, timeout: float) -> tuple[str, ...]:
        _ = (doi, timeout)
        return ()

    monkeypatch.setattr("_lib.pdf_reader._fetch_wiley_tdm_pdf", lambda _src, _to: None)
    monkeypatch.setattr("_lib.pdf_reader._http_get_json", fake_none_json)
    monkeypatch.setattr("_lib.pdf_reader.lookup_openaire_green_oa_urls", fake_no_green)

    result = _fetch_oa_pdf_bytes_for_doi(
        "10.1016/j.test.2025",
        timeout=10.0,
        external_resolver_config=cfg,
    )
    captured = capsys.readouterr()
    assert result is None
    assert "exit=2" in captured.err
    assert "SENSITIVE_EXTERNAL_HOST_TOKEN" not in captured.err


def test_build_external_resolver_argv_adds_fast_flags_only_for_lit_pdf_provider() -> None:
    provider_cfg = parse_external_pdf_resolver_cmd(
        "uv run --no-project resolve-pdf", timeout_s=15.0, interactive=False
    )
    assert provider_cfg is not None
    argv_bg = _build_external_resolver_argv("10.1016/j.test.2025", provider_cfg)
    assert "--transport" in argv_bg
    assert "--no-browser-cdp" in argv_bg
    assert next(reversed(argv_bg)) == "10.1016/j.test.2025"

    interactive_cfg = parse_external_pdf_resolver_cmd(
        "uv run --no-project resolve-pdf", timeout_s=15.0, interactive=True
    )
    assert interactive_cfg is not None
    argv_ui = _build_external_resolver_argv("10.1016/j.test.2025", interactive_cfg)
    assert "--no-browser-cdp" not in argv_ui

    generic_cfg = ExternalPdfResolverConfig(cmd=("python", "custom.py"), timeout_s=10.0)
    assert _build_external_resolver_argv("10.1016/j.test.2025", generic_cfg) == [
        "python",
        "custom.py",
        "10.1016/j.test.2025",
    ]


def test_external_resolver_timeout_terminates_fast(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    helper = tmp_path / "slow_resolver.py"
    helper.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    cfg = ExternalPdfResolverConfig(cmd=(sys.executable, str(helper)), timeout_s=0.4)
    res = _invoke_external_pdf_resolver("10.1016/j.test.2025", cfg)
    captured = capsys.readouterr()
    assert res is None
    assert "TimeoutExpired" in captured.err
