"""Tests for skill-local cache root resolution in _lib.models."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from _lib import models as models_mod


def test_cache_root_ignores_cwd_with_git_and_pyproject(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'dummy'\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LIT_SEARCH_CACHE_DIR", raising=False)

    expected = (
        Path(__file__).resolve().parent.parent
        / ".lit_search_cache"
        / "lit_search"
    )
    assert models_mod._get_cache_root() == expected


def test_cache_root_respects_env_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom_dir = tmp_path / "custom_cache"
    monkeypatch.setenv("LIT_SEARCH_CACHE_DIR", str(custom_dir))

    assert models_mod._get_cache_root() == custom_dir


def test_cache_root_falls_back_to_tempdir_without_skill_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".git").mkdir()
    fake_models = tmp_path / "isolated" / "_lib" / "models.py"
    fake_models.parent.mkdir(parents=True)
    fake_models.write_text("", encoding="utf-8")

    monkeypatch.delenv("LIT_SEARCH_CACHE_DIR", raising=False)
    monkeypatch.setattr(models_mod, "__file__", str(fake_models))

    expected = Path(tempfile.gettempdir()) / "lit_search_cache"
    assert models_mod._get_cache_root() == expected


def test_crossref_and_openalex_extract_biblio_and_funders_and_render() -> None:
    from _lib.models import _merge_records
    from _lib.providers import _parse_crossref_work, _parse_openalex_work
    from _lib.render import _format_paper_markdown

    cr_item = {
        "title": ["Y4GeO8:Er3+,Yb3+ up-conversion phosphors"],
        "author": [{"given": "Yihang", "family": "Chen"}],
        "container-title": ["Journal of Rare Earths"],
        "DOI": "10.1016/j.jre.2021.06.007",
        "volume": "39",
        "issue": "12",
        "page": "1512-1519",
        "issued": {"date-parts": [[2021]]},
        "funder": [
            {
                "name": "Ministry of Science and Higher Education",
                "award": ["FEWZ-2024-0052"],
            }
        ],
    }
    oa_item = {
        "title": "Y4GeO8:Er3+,Yb3+ up-conversion phosphors",
        "publication_year": 2021,
        "doi": "https://doi.org/10.1016/j.jre.2021.06.007",
        "biblio": {
            "volume": "39",
            "issue": "12",
            "first_page": "1512",
            "last_page": "1519",
        },
        "grants": [
            {
                "funder_display_name": "Russian Science Foundation",
                "award_id": "25-79-10050",
            }
        ],
    }

    cr_rec = _parse_crossref_work(cr_item)
    oa_rec = _parse_openalex_work(oa_item)
    assert cr_rec is not None
    assert oa_rec is not None
    assert cr_rec.volume == "39"
    assert cr_rec.issue == "12"
    assert cr_rec.pages == "1512-1519"
    assert cr_rec.funders == (
        "Ministry of Science and Higher Education [FEWZ-2024-0052]",
    )
    assert oa_rec.pages == "1512-1519"
    assert oa_rec.funders == ("Russian Science Foundation [25-79-10050]",)

    merged = _merge_records(cr_rec, oa_rec)
    assert len(merged.funders) == 2
    md = _format_paper_markdown(merged, 1, compact=False)
    assert "Vol. 39, No. 12, P. 1512-1519" in md
    assert "Funding / Grants:" in md
    assert "FEWZ-2024-0052" in md
    assert "25-79-10050" in md


def test_pdf_term_hit_summary_scans_all_pages_beyond_truncation() -> None:
    from _lib.models import PdfExtractResult, PdfPageExtract
    from _lib.pdf_reader import _summarize_pdf_term_hits
    from _lib.render import _render_pdf_extract_markdown

    pages = [
        PdfPageExtract(page_number=1, text="Introduction " + ("A" * 400) + " FIR method"),
        PdfPageExtract(page_number=2, text="Experimental section without target numbers"),
        PdfPageExtract(page_number=5, text="Maximum sensitivity 0.0087 K-1 at 588 K was found."),
    ]
    summaries = _summarize_pdf_term_hits(
        pages, {1, 2, 5}, ("FIR", "588 K", "nonexistent_token")
    )
    assert len(summaries) == 3

    by_term = {s.term: s for s in summaries}
    assert by_term["FIR"].total_hits == 1
    assert by_term["FIR"].pages == (1,)
    assert by_term["588 K"].total_hits == 1
    assert by_term["588 K"].pages == (5,)
    assert "[p.5]" in next(iter(by_term["588 K"].snippets))
    assert by_term["nonexistent_token"].total_hits == 0
    assert by_term["nonexistent_token"].pages == ()

    res = PdfExtractResult(
        source="dummy.pdf",
        total_pages=5,
        extracted_pages=(pages[models_mod.FIRST_INDEX],),
        truncated=True,
        cached_pdf_path="dummy.pdf",
        term_summaries=summaries,
    )
    md = _render_pdf_extract_markdown(res)
    assert "### Query Term Hit Summary (100% of selected pages scanned)" in md
    assert "- `588 K`: **1 hits** (pages: 5)" in md
    assert "- `nonexistent_token`: **0 hits**" in md
