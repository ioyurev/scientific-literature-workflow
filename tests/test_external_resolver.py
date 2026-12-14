"""Classical unit tests for the neutral external PDF resolver hook."""
# ruff: noqa: S101, ARG005  # pytest asserts and monkeypatched keyword signatures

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
from _lib.pdf_reader import _fetch_oa_pdf_bytes_for_doi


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

    monkeypatch.setattr("_lib.pdf_reader._fetch_wiley_tdm_pdf", lambda src, to: None)
    monkeypatch.setattr(
        "_lib.pdf_reader._http_get_json",
        lambda url, timeout: {
            "locations": [{"source": {"type": "repository"}, "pdf_url": "https://oa.test/p.pdf"}]
        },
    )
    monkeypatch.setattr(
        "_lib.pdf_reader._http_get_bytes",
        lambda url, timeout, extra_headers=None: b"%PDF-1.4 openalex",
    )
    monkeypatch.setattr("_lib.pdf_reader.lookup_openaire_green_oa_urls", lambda doi, timeout: ())

    oa_bytes = _fetch_oa_pdf_bytes_for_doi(
        "10.1016/j.test.2025",
        timeout=10.0,
        external_resolver_config=cfg,
    )
    assert oa_bytes == b"%PDF-1.4 openalex"

    monkeypatch.setattr("_lib.pdf_reader._http_get_bytes", lambda url, timeout, extra_headers=None: None)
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

    monkeypatch.setattr("_lib.pdf_reader._fetch_wiley_tdm_pdf", lambda src, to: None)
    monkeypatch.setattr("_lib.pdf_reader._http_get_json", lambda url, timeout: None)
    monkeypatch.setattr("_lib.pdf_reader.lookup_openaire_green_oa_urls", lambda doi, timeout: ())

    result = _fetch_oa_pdf_bytes_for_doi(
        "10.1016/j.test.2025",
        timeout=10.0,
        external_resolver_config=cfg,
    )
    captured = capsys.readouterr()
    assert result is None
    assert "exit=2" in captured.err
    assert "SENSITIVE_EXTERNAL_HOST_TOKEN" not in captured.err
