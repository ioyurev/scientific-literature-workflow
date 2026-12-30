"""Classical unit tests for the neutral external PDF resolver hook."""
# pytest asserts and monkeypatched keyword signatures

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from _lib.models import ExternalPdfResolverConfig, parse_external_pdf_resolver_cmd
from _lib.pdf_reader import (
    _build_external_resolver_argv,
    _fetch_oa_pdf_bytes_for_doi,
    _invoke_external_pdf_resolver,
    run_pdf_text,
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


def test_build_external_resolver_argv_appends_doi() -> None:
    cfg = parse_external_pdf_resolver_cmd("python custom.py --flag", timeout_s=15.0)
    assert cfg is not None
    assert _build_external_resolver_argv("10.1016/j.test.2025", cfg) == [
        "python",
        "custom.py",
        "--flag",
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


def test_pdf_text_url_without_doi_skips_fallbacks_and_guides_to_doi(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    marker = tmp_path / "resolver_invoked.marker"
    helper = tmp_path / "marker_resolver.py"
    helper.write_text(
        f"from pathlib import Path\nimport sys\nPath({str(marker)!r}).write_text('called')\nsys.exit(2)\n",
        encoding="utf-8",
    )
    cfg = ExternalPdfResolverConfig(cmd=(sys.executable, str(helper)), timeout_s=10.0)
    monkeypatch.setenv("LIT_SEARCH_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(
        "_lib.pdf_reader._http_get_bytes", lambda url, timeout, extra_headers=None: None
    )

    with pytest.raises(SystemExit) as exc_info:
        run_pdf_text(
            source="https://publisher.example/science/article/pii/ABC123/pdf",
            pages_spec=None,
            query_terms=(),
            max_chars=500,
            timeout=5.0,
            external_resolver_config=cfg,
        )

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert not marker.exists()
    assert "contains no DOI" in captured.err
    assert "article DOI" in captured.err


def test_pdf_text_url_with_doi_runs_doi_fallback_without_no_doi_hint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    marker = tmp_path / "resolver_invoked.marker"
    helper = tmp_path / "marker_resolver.py"
    helper.write_text(
        f"from pathlib import Path\nimport sys\nPath({str(marker)!r}).write_text('called')\nsys.exit(2)\n",
        encoding="utf-8",
    )
    cfg = ExternalPdfResolverConfig(cmd=(sys.executable, str(helper)), timeout_s=10.0)
    monkeypatch.setenv("LIT_SEARCH_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr("_lib.pdf_reader._fetch_wiley_tdm_pdf", lambda _src, _to: None)
    monkeypatch.setattr(
        "_lib.pdf_reader._http_get_bytes", lambda url, timeout, extra_headers=None: None
    )
    monkeypatch.setattr("_lib.pdf_reader._http_get_json", lambda url, timeout: None)
    monkeypatch.setattr("_lib.pdf_reader.lookup_openaire_green_oa_urls", lambda doi, timeout: ())

    with pytest.raises(SystemExit) as exc_info:
        run_pdf_text(
            source="https://publisher.example/doi/10.1016/j.test.2025/pdf",
            pages_spec=None,
            query_terms=(),
            max_chars=500,
            timeout=5.0,
            external_resolver_config=cfg,
        )

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert marker.exists()
    assert "contains no DOI" not in captured.err
    assert "DOI-based fallbacks yielded no accessible PDF" in captured.err
