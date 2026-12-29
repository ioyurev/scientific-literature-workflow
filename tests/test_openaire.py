"""Unit and integration tests for OpenAIRE Graph, ScholeXplorer, and AAI client modules."""

from __future__ import annotations

import io
import json
import os
import sys
import time
import types
import urllib.error
from pathlib import Path
from typing import Any, Self

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from _lib.citation_resolver import run_paper_lookup
from _lib.http_client import (
    _http_get_bytes,
    is_s2_disabled_for_process,
    reset_process_provider_flags,
)
from _lib.models import (
    S2_CIT_FIELDS,
    S2_REF_FIELDS,
    PaperRecord,
    Provider,
    SearchParams,
    SortBy,
)
from _lib.openaire_auth import (
    _load_session_cache,
    _openaire_request_json,
    _save_session_cache,
    get_openaire_access_token,
    has_openaire_credentials,
    reset_openaire_runtime_state,
)
from _lib.openaire_client import (
    OpenAirePaperLookup,
    _parse_openaire_record,
    lookup_openaire_green_oa_urls,
    lookup_openaire_paper,
    lookup_scholexplorer_links,
    search_openaire,
)
from _lib.pdf_reader import _fetch_oa_pdf_bytes_for_doi
from _lib.providers import _run_single_query

SAMPLE_OPENAIRE_ITEM = {
    "id": "doi_dedup___::901fef681a41530f0bae36880db42d0b",
    "mainTitle": "Preparation of samarimm(ii) sulfide by the reaction of samarium(II) bis[bis(trimethylsilyl)amide]",
    "authors": [
        {
            "fullName": "O. V. Andreev",
            "name": "O. V.",
            "surname": "Andreev",
            "pid": None,
        },
        {
            "fullName": "M. N. Bochkarev",
            "name": "M. N.",
            "surname": "Bochkarev",
            "pid": {"id": {"scheme": "orcid", "value": "0000-0002-0440-5334"}},
        },
    ],
    "publicationDate": "1995-02-01",
    "publisher": "Springer Science and Business Media LLC",
    "container": {
        "name": "Russian Chemical Bulletin",
        "issnPrinted": "1066-5285",
        "vol": "44",
        "sp": "233",
        "ep": "235",
    },
    "pids": [{"scheme": "doi", "value": "10.1007/bf00702127"}],
    "descriptions": [
        "<p>X-ray amorphous samarium(II) sulfide was prepared by the reaction of H2S with Sm(II) compound.</p>"
    ],
    "bestAccessRight": {"code": "c_abf2", "label": "OPEN"},
    "indicators": {
        "citationImpact": {
            "citationCount": 5,
        }
    },
    "instances": [
        {
            "accessRight": {"code": "c_14cb", "label": "CLOSED"},
            "urls": ["https://doi.org/10.1007/bf00702127"],
            "hostedBy": {"value": "Russian Chemical Bulletin"},
        },
        {
            "accessRight": {"code": "c_abf2", "label": "OPEN"},
            "urls": ["https://repository.utmn.ru/bitstream/handle/123/paper.pdf"],
            "hostedBy": {"value": "University of Tyumen Repository"},
        },
    ],
}

SAMPLE_SCHOLEXPLORER_PAYLOAD = {
    "total": 3,
    "result": [
        {
            "RelationshipType": {
                "Name": "IsSupplementTo",
                "SubType": "isSupplementedBy",
            },
            "target": {
                "Type": "dataset",
                "Title": "Crystallographic data for samarium compound (CCDC 1845123)",
                "Publisher": [{"name": "Cambridge Crystallographic Data Centre"}],
                "Identifier": [
                    {
                        "ID": "10.5517/ccdc.csd.cc12345",
                        "IDScheme": "doi",
                        "IDURL": "https://doi.org/10.5517/ccdc.csd.cc12345",
                    },
                ],
            },
        },
        {
            "RelationshipType": {"Name": "IsDocumentedBy", "SubType": "documents"},
            "target": {
                "Type": "software",
                "Title": "XRD analysis tool for samarium sulfides",
                "Publisher": [{"name": "Zenodo"}],
                "Identifier": [
                    {
                        "ID": "10.5281/zenodo.9999999",
                        "IDScheme": "doi",
                        "IDURL": "https://doi.org/10.5281/zenodo.9999999",
                    },
                ],
            },
        },
        {
            "RelationshipType": {"Name": "IsRelatedTo", "SubType": "cites"},
            "target": {
                "Type": "publication",
                "Title": "Previous study on SmS",
                "Publisher": [{"name": "Physical Review B"}],
                "Identifier": [
                    {
                        "ID": "10.1103/physrevb.1.1",
                        "IDScheme": "doi",
                        "IDURL": "https://doi.org/10.1103/physrevb.1.1",
                    },
                ],
            },
        },
    ],
}


class MockHTTPResponse:
    def __init__(self, data: dict[str, Any] | bytes, status: int = 200) -> None:
        self.status = status
        if isinstance(data, bytes):
            self._bytes = data
        else:
            self._bytes = json.dumps(data).encode("utf-8")

    def read(self) -> bytes:
        return self._bytes

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: types.TracebackType | None,
    ) -> None:
        _ = (exc_type, exc_val, exc_tb)


@pytest.fixture(autouse=True)
def _isolate_env_files(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent unit tests from reading real .env credential files on disk."""
    for name in (
        "OPENAIRE_CLIENT_ID",
        "OPENAIRE_CLIENT_SECRET",
        "OPENAIRE_REFRESH_TOKEN",
        "OPENAIRE_API_TOKEN",
        "S2_API_KEY",
        "WILEY_TDM_TOKEN",
        "WILEY_TDM_CLIENT_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)

    def _env_only(*names: str) -> str:
        for name in names:
            val = os.environ.get(name, "").strip()
            if val:
                return val
        return ""

    monkeypatch.setattr("_lib.http_client._get_env_secret", _env_only)
    monkeypatch.setattr("_lib.openaire_auth._get_env_secret", _env_only)


# Keep pytest autouse fixture referenced for vulture.
_ = _isolate_env_files


def test_token_caching_and_atomic_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reset_openaire_runtime_state()
    session_file = tmp_path / "openaire_session.json"
    monkeypatch.setattr("_lib.openaire_auth._get_session_cache_path", lambda: session_file)
    monkeypatch.setenv("OPENAIRE_REFRESH_TOKEN", "mock_refresh_token_xyz")
    monkeypatch.delenv("OPENAIRE_API_TOKEN", raising=False)

    network_calls = 0

    def mock_urlopen(req: Any, timeout: float = 15.0) -> MockHTTPResponse:
        nonlocal network_calls
        network_calls += 1
        return MockHTTPResponse({"access_token": "mocked_bearer_123", "expires_in": 3600})

    monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

    # First call: triggers AAI network exchange
    tok1 = get_openaire_access_token()
    assert tok1 == "mocked_bearer_123"
    assert network_calls == 1

    # Verify atomic session file creation
    assert session_file.is_file()
    session_data = json.loads(session_file.read_text(encoding="utf-8"))
    assert session_data["access_token"] == "mocked_bearer_123"
    assert session_data["expires_at"] > time.time() + 3500

    # Second call: served strictly from session cache without network request
    tok2 = get_openaire_access_token()
    assert tok2 == "mocked_bearer_123"
    assert network_calls == 1

    # Check has_openaire_credentials
    assert has_openaire_credentials() is True


def test_session_cache_expiration_and_force_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_openaire_runtime_state()
    session_file = tmp_path / "openaire_session.json"
    monkeypatch.setattr("_lib.openaire_auth._get_session_cache_path", lambda: session_file)
    monkeypatch.setenv("OPENAIRE_REFRESH_TOKEN", "mock_refresh_token_xyz")

    # Save expired session token
    _save_session_cache("expired_token", -10)
    cached = _load_session_cache()
    assert cached is not None
    assert cached.expires_at < time.time()

    network_calls = 0

    def mock_urlopen(req: Any, timeout: float = 15.0) -> MockHTTPResponse:
        nonlocal network_calls
        network_calls += 1
        return MockHTTPResponse({"access_token": "newly_refreshed_bearer_456", "expires_in": 3600})

    monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

    tok = get_openaire_access_token()
    assert tok == "newly_refreshed_bearer_456"
    assert network_calls == 1


def test_http_401_recovery_and_invalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_openaire_runtime_state()
    session_file = tmp_path / "openaire_session.json"
    monkeypatch.setattr("_lib.openaire_auth._get_session_cache_path", lambda: session_file)
    monkeypatch.setenv("OPENAIRE_REFRESH_TOKEN", "valid_rf_token")

    # Start with stale cached access token
    _save_session_cache("stale_token", 3600)

    request_attempts = 0

    def mock_urlopen(req: Any, timeout: float = 35.0) -> MockHTTPResponse:
        nonlocal request_attempts
        request_attempts += 1
        url = req.full_url
        if "getAccessToken" in url:
            return MockHTTPResponse({"access_token": "fresh_token_789", "expires_in": 3600})
        # Graph API request
        auth_hdr = req.headers.get("Authorization")
        if auth_hdr == "Bearer stale_token":
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, io.BytesIO(b"Token expired"))
        if auth_hdr == "Bearer fresh_token_789":
            return MockHTTPResponse({"header": {"numFound": 1}, "results": [SAMPLE_OPENAIRE_ITEM]})
        raise urllib.error.HTTPError(url, 500, "Unexpected", {}, io.BytesIO(b"Error"))

    monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

    data = _openaire_request_json("https://api.openaire.eu/graph/v4/research-products?search=test")
    assert data is not None
    assert data.get("header", {}).get("numFound") == 1
    # 1st call: Graph (401), 2nd call: AAI (refresh), 3rd call: Graph with fresh token (200)
    assert request_attempts == 3

    # Verify session file was updated with fresh token
    updated_session = _load_session_cache()
    assert updated_session is not None
    assert updated_session.access_token == "fresh_token_789"


def test_source_all_conditional_inclusion(monkeypatch: pytest.MonkeyPatch) -> None:
    params = SearchParams(
        queries=("samarium sulfide",),
        provider=Provider.ALL,
        limit=5,
        year_from=None,
        year_to=None,
        sort_by=SortBy.RELEVANCE,
        require_terms=(),
        exclude_terms=(),
        author_filter=None,
        compact=False,
        timeout=10.0,
    )

    openaire_called = False

    def mock_search_openaire(p: SearchParams, query: str | None = None) -> list[PaperRecord]:
        _ = (p, query)
        nonlocal openaire_called
        openaire_called = True
        return []

    monkeypatch.setattr("_lib.providers.search_openaire", mock_search_openaire)
    monkeypatch.setattr("_lib.providers._search_openalex_single", lambda _q, _p: [])
    monkeypatch.setattr("_lib.providers._search_s2_single", lambda _q, _p: [])
    monkeypatch.setattr("_lib.providers._search_crossref_single", lambda _q, _p: [])
    monkeypatch.setattr("_lib.providers._search_arxiv_single", lambda _q, _p: [])

    # Case A: has_openaire_credentials() is False -> openaire is NOT invoked in Provider.ALL
    monkeypatch.setattr("_lib.providers.has_openaire_credentials", lambda: False)
    _run_single_query("samarium sulfide", params)
    assert openaire_called is False

    # Case B: has_openaire_credentials() is True -> openaire IS invoked in Provider.ALL
    monkeypatch.setattr("_lib.providers.has_openaire_credentials", lambda: True)
    _run_single_query("samarium sulfide", params)
    assert openaire_called is True

    # Case C: Provider.OPENAIRE is always invoked
    openaire_called = False
    monkeypatch.setattr("_lib.providers.has_openaire_credentials", lambda: False)
    single_p = SearchParams(
        queries=("samarium sulfide",),
        provider=Provider.OPENAIRE,
        limit=5,
        year_from=None,
        year_to=None,
        sort_by=SortBy.RELEVANCE,
        require_terms=(),
        exclude_terms=(),
        author_filter=None,
        compact=False,
        timeout=10.0,
    )
    _run_single_query("samarium sulfide", single_p)
    assert openaire_called is True


def test_parse_openaire_record_and_paper_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _parse_openaire_record(SAMPLE_OPENAIRE_ITEM)
    assert rec is not None
    assert rec.doi == "10.1007/bf00702127"
    assert "Preparation of samarimm(ii) sulfide" in rec.title
    assert rec.year == 1995
    assert rec.venue == "Russian Chemical Bulletin"
    assert rec.citation_count == 5
    assert rec.is_open_access is True
    assert rec.pdf_url == "https://repository.utmn.ru/bitstream/handle/123/paper.pdf"
    assert "O. V. Andreev" in rec.authors
    assert rec.abstract is not None
    assert "<p>" not in rec.abstract  # Cleaned HTML

    # Test lookup_openaire_paper
    def mock_openaire_request(url: str, timeout: float = 35.0) -> dict[str, Any]:
        return {"header": {"numFound": 1}, "results": [SAMPLE_OPENAIRE_ITEM]}

    monkeypatch.setattr("_lib.openaire_client._openaire_request_json", mock_openaire_request)

    lookup = lookup_openaire_paper("10.1007/bf00702127")
    assert isinstance(lookup, OpenAirePaperLookup)
    assert lookup.paper is not None
    assert lookup.paper.doi == "10.1007/bf00702127"
    assert len(lookup.green_oa_urls) == 1
    assert (
        next(iter(lookup.green_oa_urls))
        == "https://repository.utmn.ru/bitstream/handle/123/paper.pdf"
    )

    # Test lookup_openaire_green_oa_urls directly
    green_urls = lookup_openaire_green_oa_urls("10.1007/bf00702127")
    assert green_urls == ("https://repository.utmn.ru/bitstream/handle/123/paper.pdf",)


def test_parse_scholexplorer_links(monkeypatch: pytest.MonkeyPatch) -> None:
    raw_bytes = json.dumps(SAMPLE_SCHOLEXPLORER_PAYLOAD).encode("utf-8")
    monkeypatch.setattr("_lib.openaire_client._http_get_bytes", lambda url, timeout: raw_bytes)

    links = lookup_scholexplorer_links("10.1515/znb-2018-0170")
    assert len(links) == 3
    links_iter = iter(links)

    # Link 1: CCDC dataset with structure ID
    dataset_link = next(links_iter)
    assert dataset_link.source == "scholexplorer"
    assert dataset_link.doi == "10.5517/ccdc.csd.cc12345"
    assert "1845123" in dataset_link.structure_ids
    assert "Cambridge Crystallographic Data Centre [dataset]" in dataset_link.venue
    assert "Scholix link" in str(dataset_link.resolution_note)

    # Link 2: Software link
    software_link = next(links_iter)
    assert software_link.source == "scholexplorer"
    assert software_link.doi == "10.5281/zenodo.9999999"
    assert "Zenodo [software]" in software_link.venue


def test_pdf_text_green_oa_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Wiley TDM returns None
    monkeypatch.setattr("_lib.pdf_reader._fetch_wiley_tdm_pdf", lambda _src, _to: None)
    # 2. OpenAlex returns record without accessible PDF
    mock_oa_work = {
        "locations": [
            {
                "source": {"type": "journal"},
                "pdf_url": "https://publisher.com/paywalled.pdf",
            }
        ],
        "best_oa_location": None,
        "primary_location": None,
    }
    monkeypatch.setattr("_lib.pdf_reader._http_get_json", lambda url, timeout: mock_oa_work)

    def mock_get_bytes(url: str, timeout: float, extra_headers: Any = None) -> bytes | None:
        if url == "https://publisher.com/paywalled.pdf":
            return None  # Paywalled
        if url == "https://open-repository.edu/green_paper.pdf":
            return b"%PDF-1.4 OpenAIRE Green OA fulltext content"
        return None

    monkeypatch.setattr("_lib.pdf_reader._http_get_bytes", mock_get_bytes)

    # 3. OpenAIRE returns Green OA URL
    monkeypatch.setattr(
        "_lib.pdf_reader.lookup_openaire_green_oa_urls",
        lambda doi, timeout: ("https://open-repository.edu/green_paper.pdf",),
    )

    pdf_bytes = _fetch_oa_pdf_bytes_for_doi("10.1007/bf00702127", timeout=10.0)
    assert pdf_bytes is not None
    assert pdf_bytes.startswith(b"%PDF-1.4")
    assert b"OpenAIRE Green OA" in pdf_bytes


def test_paper_lookup_enrichment_with_openaire_and_scholexplorer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_paper = PaperRecord(
        title="Sample Study",
        authors=("Author, A.",),
        year=2020,
        venue="Journal of Physics",
        doi="10.1007/bf00702127",
        url="https://doi.org/10.1007/bf00702127",
        pdf_url=None,  # Missing PDF initially
        citation_count=10,
        influential_citation_count=None,
        is_open_access=False,
        abstract=None,
        tldr=None,
        source="crossref",
        external_id="10.1007/bf00702127",
    )

    # Mock _lookup_by_exact_id to return base_paper
    monkeypatch.setattr(
        "_lib.citation_resolver._lookup_by_exact_id",
        lambda _ident, provider, timeout: base_paper,
    )

    # Mock OpenAIRE lookup to supply Green OA repository PDF
    mock_lookup = OpenAirePaperLookup(
        paper=base_paper,
        green_oa_urls=("https://repo.example.org/green.pdf",),
        datasets=(),
    )
    monkeypatch.setattr(
        "_lib.citation_resolver.lookup_openaire_paper",
        lambda _ident, timeout: mock_lookup,
    )

    # Mock DataCite and ScholeXplorer datasets
    dc_dataset = PaperRecord(
        title="DataCite Raw Data",
        authors=(),
        year=2020,
        venue="Dryad [dataset]",
        doi="10.5061/dryad.123",
        url="https://doi.org/10.5061/dryad.123",
        pdf_url=None,
        citation_count=None,
        influential_citation_count=None,
        is_open_access=True,
        abstract=None,
        tldr=None,
        source="datacite",
        external_id="10.5061/dryad.123",
    )
    sx_dataset = PaperRecord(
        title="ScholeXplorer Structure CCDC 999999",
        authors=(),
        year=2020,
        venue="CCDC [dataset]",
        doi="10.5517/ccdc.999999",
        url="https://doi.org/10.5517/ccdc.999999",
        pdf_url=None,
        citation_count=None,
        influential_citation_count=None,
        is_open_access=True,
        abstract=None,
        tldr=None,
        source="scholexplorer",
        external_id="10.5517/ccdc.999999",
        structure_ids=("999999",),
    )

    monkeypatch.setattr(
        "_lib.citation_resolver.find_related_datacite_datasets",
        lambda _ident, timeout: [dc_dataset],
    )
    monkeypatch.setattr(
        "_lib.citation_resolver.lookup_scholexplorer_links",
        lambda _ident, timeout: [sx_dataset],
    )

    records = run_paper_lookup(
        identifiers=["10.1007/bf00702127"],
        provider=Provider.ALL,
        verify_text=None,
        include_datasets=True,
        timeout=10.0,
    )

    assert len(records) == 3
    main_paper = next(iter(records))
    # Enriched with Green OA PDF from OpenAIRE
    assert main_paper.pdf_url == "https://repo.example.org/green.pdf"
    assert main_paper.is_open_access is True

    # Datasets combined from DataCite and ScholeXplorer
    dataset_titles = [r.title for r in records[1:]]
    assert "DataCite Raw Data" in dataset_titles
    assert "ScholeXplorer Structure CCDC 999999" in dataset_titles


def test_openaire_v4_filter_names_and_aai_400_cached_in_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_openaire_runtime_state()
    session_file = tmp_path / "openaire_session.json"
    monkeypatch.setattr("_lib.openaire_auth._get_session_cache_path", lambda: session_file)
    monkeypatch.setenv("OPENAIRE_REFRESH_TOKEN", "revoked_token")
    monkeypatch.delenv("OPENAIRE_CLIENT_ID", raising=False)
    monkeypatch.delenv("OPENAIRE_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("OPENAIRE_API_TOKEN", raising=False)

    aai_calls = 0
    seen_urls: list[str] = []

    def mock_urlopen(req: Any, timeout: float = 20.0) -> MockHTTPResponse:
        nonlocal aai_calls
        url = req.full_url
        seen_urls.append(url)
        if "getAccessToken" in url:
            aai_calls += 1
            raise urllib.error.HTTPError(url, 400, "Bad Request", {}, io.BytesIO(b"invalid_grant"))
        return MockHTTPResponse({"header": {"numFound": 1}, "results": [SAMPLE_OPENAIRE_ITEM]})

    monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

    assert get_openaire_access_token() is None
    assert get_openaire_access_token() is None
    assert aai_calls == 1

    lookup = lookup_openaire_paper("10.1007/bf00702127")
    assert lookup.paper is not None
    assert any("filter=pid%3A10.1007/bf00702127" in u for u in seen_urls)

    params = SearchParams(
        queries=("Sm2S3",),
        provider=Provider.OPENAIRE,
        limit=5,
        year_from=2020,
        year_to=2025,
        sort_by=SortBy.CITATIONS,
        require_terms=(),
        exclude_terms=(),
        author_filter=None,
        compact=False,
        timeout=10.0,
    )
    recs = search_openaire(params, query="Sm2S3")
    assert len(recs) == 1
    search_url = next(reversed(seen_urls))
    assert "fromPublicationYear%3A2020" in search_url
    assert "toPublicationYear%3A2025" in search_url
    assert "sort=citationCount%3Adesc" in search_url


def test_openaire_oidc_client_credentials_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_openaire_runtime_state()
    session_file = tmp_path / "openaire_session.json"
    monkeypatch.setattr("_lib.openaire_auth._get_session_cache_path", lambda: session_file)
    monkeypatch.setenv("OPENAIRE_CLIENT_ID", "demo-client")
    monkeypatch.setenv("OPENAIRE_CLIENT_SECRET", "demo-secret")  # pragma: allowlist secret
    monkeypatch.delenv("OPENAIRE_REFRESH_TOKEN", raising=False)

    def mock_urlopen(req: Any, timeout: float = 15.0) -> MockHTTPResponse:
        oidc_suffix = "aai.openaire.eu/auth/realms/openaire/protocol/openid-connect/token"
        assert oidc_suffix in req.full_url
        assert req.headers.get("Authorization", "").startswith("Basic ")
        return MockHTTPResponse({"access_token": "oidc_tok_999", "expires_in": 3600})

    monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)
    tok = get_openaire_access_token()
    assert tok == "oidc_tok_999"


def test_aai_refresh_token_rotation_and_env_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_openaire_runtime_state()
    session_file = tmp_path / "openaire_session.json"
    monkeypatch.setattr("_lib.openaire_auth._get_session_cache_path", lambda: session_file)
    monkeypatch.setenv("OPENAIRE_REFRESH_TOKEN", "rf_env_1")

    seen_rf: list[str] = []

    def mock_urlopen(req: Any, timeout: float = 15.0) -> MockHTTPResponse:
        seen_rf.append(req.full_url)
        if "refreshToken=rf_env_1" in req.full_url:
            if len(seen_rf) == 1:
                return MockHTTPResponse(
                    {"access_token": "acc_1", "expires_in": 3600, "refresh_token": "rf_rot_2"}
                )
            return MockHTTPResponse(
                {"access_token": "acc_4", "expires_in": 3600, "refresh_token": "rf_rot_4"}
            )
        if "refreshToken=rf_rot_2" in req.full_url:
            return MockHTTPResponse(
                {"access_token": "acc_2", "expires_in": 3600, "refresh_token": "rf_rot_3"}
            )
        if "refreshToken=rf_rot_3" in req.full_url:
            raise urllib.error.HTTPError(
                req.full_url, 400, "Bad Request", {}, io.BytesIO(b"expired_rotated")
            )
        raise AssertionError(f"Unexpected URL: {req.full_url}")

    monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

    assert get_openaire_access_token() == "acc_1"
    cached_1 = _load_session_cache()
    assert cached_1 is not None
    assert cached_1.refresh_token == "rf_rot_2"

    # Force expiry of access_token and verify rotated rf_rot_2 is preferred over .env rf_env_1
    _save_session_cache("acc_1", -10, refresh_token="rf_rot_2")  # noqa: S106
    assert get_openaire_access_token() == "acc_2"
    _, second_url = seen_rf
    assert "refreshToken=rf_rot_2" in second_url

    # Force expiry again and reject rf_rot_3 -> fallback to rf_env_1 succeeds
    _save_session_cache("acc_2", -10, refresh_token="rf_rot_3")  # noqa: S106
    assert get_openaire_access_token() == "acc_4"
    cached_4 = _load_session_cache()
    assert cached_4 is not None
    assert cached_4.refresh_token == "rf_rot_4"


def test_http_401_recovery_preserves_rotated_refresh_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_openaire_runtime_state()
    session_file = tmp_path / "openaire_session.json"
    monkeypatch.setattr("_lib.openaire_auth._get_session_cache_path", lambda: session_file)
    _save_session_cache("stale_acc", 3600, refresh_token="rf_cached_only")  # noqa: S106
    assert has_openaire_credentials() is True

    def mock_urlopen(req: Any, timeout: float = 35.0) -> MockHTTPResponse:
        if "getAccessToken" in req.full_url:
            assert "refreshToken=rf_cached_only" in req.full_url
            return MockHTTPResponse(
                {"access_token": "acc_new", "expires_in": 3600, "refresh_token": "rf_cached_2"}
            )
        if req.headers.get("Authorization") == "Bearer stale_acc":
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))
        return MockHTTPResponse({"header": {"numFound": 1}, "results": [SAMPLE_OPENAIRE_ITEM]})

    monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)
    data = _openaire_request_json("https://api.openaire.eu/graph/v4/research-products?search=test")
    assert data is not None
    updated = _load_session_cache()
    assert updated is not None
    assert updated.refresh_token == "rf_cached_2"


def test_openaire_oidc_410_cached_in_process_and_falls_back_to_aai(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_openaire_runtime_state()
    session_file = tmp_path / "openaire_session.json"
    monkeypatch.setattr("_lib.openaire_auth._get_session_cache_path", lambda: session_file)
    monkeypatch.setenv("OPENAIRE_CLIENT_ID", "demo-client")
    monkeypatch.setenv("OPENAIRE_CLIENT_SECRET", "demo-secret")  # pragma: allowlist secret
    monkeypatch.setenv("OPENAIRE_REFRESH_TOKEN", "rf_fallback")

    oidc_calls = 0

    def mock_urlopen(req: Any, timeout: float = 15.0) -> MockHTTPResponse:
        nonlocal oidc_calls
        oidc_suffix = "aai.openaire.eu/auth/realms/openaire/protocol/openid-connect/token"
        if oidc_suffix in req.full_url:
            oidc_calls += 1
            raise urllib.error.HTTPError(req.full_url, 410, "Gone", {}, io.BytesIO(b"410 Gone"))
        if "getAccessToken" in req.full_url:
            return MockHTTPResponse({"access_token": "acc_aai", "expires_in": 3600})
        raise AssertionError(f"Unexpected URL: {req.full_url}")

    monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)
    assert get_openaire_access_token(force_refresh=True) == "acc_aai"
    assert get_openaire_access_token(force_refresh=True) == "acc_aai"
    assert oidc_calls == 1


def test_s2_fields_exclude_tldr_and_403_disables_s2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_process_provider_flags()
    monkeypatch.setenv("LIT_SEARCH_CACHE_DIR", str(tmp_path))
    assert "tldr" not in S2_REF_FIELDS
    assert "tldr" not in S2_CIT_FIELDS

    def mock_urlopen(req: Any, timeout: float = 10.0) -> MockHTTPResponse:
        raise urllib.error.HTTPError(
            req.full_url, 403, "Forbidden", {}, io.BytesIO(b'{"message":"Forbidden"}')
        )

    monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)
    assert (
        _http_get_bytes(
            url="https://api.semanticscholar.org/graph/v1/paper/DOI:10.1007/x",
            timeout=5.0,
        )
        is None
    )
    assert is_s2_disabled_for_process() is True
    reset_process_provider_flags()
