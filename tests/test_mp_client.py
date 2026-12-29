"""Unit tests for Materials Project Summary API client and formula parser."""

from __future__ import annotations

import io
import json
import os
import sys
import urllib.error
from pathlib import Path
from typing import Any, Self

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from _lib.citation_resolver import run_paper_lookup
from _lib.models import Provider
from _lib.mp_client import (
    count_atoms_in_formula,
    extract_mp_formula_from_osti_title,
    formulas_equivalent,
    lookup_mp_materials,
)
from _lib.render import _render_mp_markdown


class _MockResponse:
    def __init__(self, payload: dict[str, Any], status: int = 200) -> None:
        self.status = status
        self._bytes = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._bytes

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        _ = args


@pytest.fixture(autouse=True)
def _isolate_env_files(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Isolate MP tests from real .env files and disk cache."""
    monkeypatch.setenv("LIT_SEARCH_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("MP_API_KEY", raising=False)

    def _env_only(*names: str) -> str:
        for name in names:
            val = os.environ.get(name, "").strip()
            if val:
                return val
        return ""

    monkeypatch.setattr("_lib.http_client._get_env_secret", _env_only)
    monkeypatch.setattr("_lib.mp_client._get_env_secret", _env_only)
    monkeypatch.setattr("_lib.citation_resolver._get_env_secret", _env_only)


# Keep reference so vulture recognizes pytest autouse fixture usage
_ = _isolate_env_files


def test_formula_counting_with_parentheses_and_equivalence() -> None:
    assert count_atoms_in_formula("Sm2(SO4)3") == 17
    assert count_atoms_in_formula("Sm5(SiO4)3O") == 21
    assert count_atoms_in_formula("Sm10S19") == 29
    assert formulas_equivalent("Sm2O2S", "Sm2SO2") is True
    assert formulas_equivalent("Sm10S19", "MnF4") is False
    assert (
        extract_mp_formula_from_osti_title("Materials Data on Sm10S19 by Materials Project")
        == "Sm10S19"
    )


def test_lookup_mp_by_formula_calculates_fu_and_z(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MP_API_KEY", "test-mp-key-123")  # pragma: allowlist secret

    def mock_urlopen(req: Any, timeout: float = 20.0) -> _MockResponse:
        _ = timeout
        assert "formula=Sm2%28SO4%293" in req.full_url
        assert req.headers.get("X-api-key") == "test-mp-key-123"
        return _MockResponse(
            {
                "data": [
                    {
                        "material_id": "mp-aaacqulg",
                        "formula_pretty": "Sm2(SO4)3",
                        "band_gap": 6.2645,
                        "is_gap_direct": False,
                        "formation_energy_per_atom": -2.6222,
                        "energy_above_hull": 0.0,
                        "volume": 460.24,
                        "nsites": 34,
                        "symmetry": {
                            "crystal_system": "Monoclinic",
                            "symbol": "C2/c",
                            "number": 15,
                        },
                    }
                ]
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)
    recs = lookup_mp_materials(["Sm2(SO4)3"])
    assert len(recs) == 1
    first = next(iter(recs))
    assert first.material_id == "mp-aaacqulg"
    assert first.z_fu == 2
    assert first.formation_energy_kj_per_mol_fu is not None
    assert round(first.formation_energy_kj_per_mol_fu, 1) == -4301.1
    md = _render_mp_markdown(recs)
    assert "mp-aaacqulg" in md
    assert "Z=2" in md


def test_legacy_mp_id_mismatch_falls_back_to_expected_formula(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MP_API_KEY", "test-mp-key-123")  # pragma: allowlist secret
    seen_urls: list[str] = []

    def mock_urlopen(req: Any, timeout: float = 20.0) -> _MockResponse:
        _ = timeout
        seen_urls.append(req.full_url)
        if "material_ids=mp-541103" in req.full_url:
            return _MockResponse(
                {
                    "data": [
                        {
                            "material_id": "mp-aaabeulr",
                            "formula_pretty": "MnF4",
                            "band_gap": 1.3254,
                            "is_gap_direct": False,
                            "formation_energy_per_atom": -2.396,
                            "energy_above_hull": 0.0,
                            "volume": 470.45,
                            "nsites": 40,
                            "symmetry": {
                                "crystal_system": "Tetragonal",
                                "symbol": "I4_1/a",
                                "number": 88,
                            },
                        }
                    ]
                }
            )
        if "formula=Sm10S19" in req.full_url:
            return _MockResponse(
                {
                    "data": [
                        {
                            "material_id": "mp-aaaaappe",
                            "formula_pretty": "Sm10S19",
                            "band_gap": 0.4965,
                            "is_gap_direct": False,
                            "formation_energy_per_atom": -2.1281,
                            "energy_above_hull": 0.0,
                            "volume": 1243.71,
                            "nsites": 58,
                            "symmetry": {
                                "crystal_system": "Tetragonal",
                                "symbol": "P4_2/n",
                                "number": 86,
                            },
                        }
                    ]
                }
            )
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b""))

    monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)
    recs = lookup_mp_materials(["mp-541103"], expect_formula="Sm10S19")
    assert len(recs) == 1
    first = next(iter(recs))
    assert first.material_id == "mp-aaaaappe"
    assert first.mismatch_warning is not None
    assert "MnF4" in first.mismatch_warning
    assert len(seen_urls) == 2


def test_paper_lookup_enriches_osti_mp_doi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MP_API_KEY", "test-mp-key-123")  # pragma: allowlist secret
    monkeypatch.setattr(
        "_lib.citation_resolver._lookup_openalex_raw",
        lambda _ident, _to: {
            "id": "https://openalex.org/W1",
            "title": "Materials Data on Sm10S19 by Materials Project",
            "doi": "https://doi.org/10.17188/1187188",
            "publication_year": 2020,
            "authorships": [],
            "primary_location": {"source": {"display_name": "OSTI OAI"}},
        },
    )
    monkeypatch.setattr("_lib.citation_resolver._lookup_s2_single", lambda _i, _t: None)
    monkeypatch.setattr("_lib.citation_resolver._lookup_crossref_single", lambda _i, _t: None)
    monkeypatch.setattr(
        "_lib.citation_resolver.lookup_openaire_paper",
        lambda _i, timeout: type("R", (), {"green_oa_urls": ()})(),
    )
    from _lib.mp_client import MpSummaryRecord

    sample_mp = MpSummaryRecord(
        material_id="mp-aaaaappe",
        formula="Sm10S19",
        crystal_system="Tetragonal",
        spacegroup_symbol="P4_2/n",
        spacegroup_number=86,
        nsites=58,
        z_fu=2,
        volume=1243.71,
        band_gap=0.4965,
        is_gap_direct=False,
        formation_energy_per_atom=-2.1281,
        formation_energy_kj_per_mol_fu=-5954.47,
        energy_above_hull=0.0,
    )
    monkeypatch.setattr(
        "_lib.citation_resolver.lookup_mp_materials", lambda _t, timeout=20.0: [sample_mp]
    )
    records = run_paper_lookup(
        identifiers=["10.17188/1187188"],
        provider=Provider.OPENALEX,
        verify_text=None,
        timeout=10.0,
    )
    assert len(records) == 1
    first = next(iter(records))
    assert first.mp_summary is not None
    assert "mp-aaaaappe" in first.mp_summary
    assert "0.496 eV (indirect)" in first.mp_summary
