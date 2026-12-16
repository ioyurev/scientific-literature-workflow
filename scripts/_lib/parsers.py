"""Record parsers for OpenAlex, Semantic Scholar, Crossref, and arXiv payloads."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

from _lib.models import (
    ARXIV_NS,
    ATOM_NS,
    FIRST_INDEX,
    LAST_INDEX,
    PaperRecord,
    Provider,
    _clean_text,
    _normalize_doi,
)


def _reconstruct_openalex_abstract(inverted: dict[str, Any] | None) -> str | None:
    if not inverted or not isinstance(inverted, dict):
        return None
    position_map: dict[int, str] = {}
    for word in inverted:
        positions = inverted[word]
        if isinstance(positions, list):
            for pos in positions:
                if isinstance(pos, int):
                    position_map[pos] = word
    if not position_map:
        return None
    ordered_words = [position_map[pos] for pos in sorted(position_map)]
    return _clean_text(" ".join(ordered_words))


def _parse_openalex_work(item: dict[str, Any]) -> PaperRecord | None:
    title = _clean_text(item.get("title") or item.get("display_name"))
    if not title:
        return None

    authors: list[str] = []
    authorships = item.get("authorships")
    if isinstance(authorships, list):
        for auth in authorships:
            if isinstance(auth, dict):
                author_obj = auth.get("author")
                if isinstance(author_obj, dict):
                    name = _clean_text(author_obj.get("display_name"))
                    if name:
                        authors.append(name)

    year_raw = item.get("publication_year")
    year = int(year_raw) if isinstance(year_raw, int) else None

    venue: str | None = None
    primary_loc = item.get("primary_location")
    if isinstance(primary_loc, dict):
        src_obj = primary_loc.get("source")
        if isinstance(src_obj, dict):
            venue = _clean_text(src_obj.get("display_name"))

    doi = _normalize_doi(item.get("doi"))
    url = f"https://doi.org/{doi}" if doi else _clean_text(item.get("id"))

    pdf_url: str | None = None
    best_oa = item.get("best_oa_location")
    if isinstance(best_oa, dict):
        pdf_url = _clean_text(best_oa.get("pdf_url"))
    if not pdf_url and isinstance(primary_loc, dict):
        pdf_url = _clean_text(primary_loc.get("pdf_url"))
    oa_info = item.get("open_access")
    is_oa = False
    if isinstance(oa_info, dict):
        is_oa = bool(oa_info.get("is_oa"))
        if not pdf_url:
            pdf_url = _clean_text(oa_info.get("oa_url"))

    cited_raw = item.get("cited_by_count")
    citation_count = int(cited_raw) if isinstance(cited_raw, int) else None

    abstract = _reconstruct_openalex_abstract(item.get("abstract_inverted_index"))
    raw_id = _clean_text(item.get("id"))
    short_id = raw_id.rsplit("/", maxsplit=1)[LAST_INDEX] if raw_id else None

    vol: str | None = None
    iss: str | None = None
    pages_str: str | None = None
    biblio = item.get("biblio")
    if isinstance(biblio, dict):
        vol = _clean_text(str(biblio["volume"])) if biblio.get("volume") else None
        iss = _clean_text(str(biblio["issue"])) if biblio.get("issue") else None
        fp = _clean_text(str(biblio["first_page"])) if biblio.get("first_page") else None
        lp = _clean_text(str(biblio["last_page"])) if biblio.get("last_page") else None
        if fp and lp and fp != lp:
            pages_str = f"{fp}-{lp}"
        else:
            pages_str = fp or lp

    funders_list: list[str] = []
    grants_raw = item.get("grants")
    if isinstance(grants_raw, list):
        for g_obj in grants_raw:
            if isinstance(g_obj, dict):
                f_name = _clean_text(g_obj.get("funder_display_name")) or ""
                award = _clean_text(g_obj.get("award_id")) or ""
                if f_name and award:
                    label = f"{f_name} [{award}]"
                else:
                    label = f_name or award
                if label and label not in funders_list:
                    funders_list.append(label)

    return PaperRecord(
        title=title,
        authors=tuple(authors),
        year=year,
        venue=venue,
        doi=doi,
        url=url,
        pdf_url=pdf_url,
        citation_count=citation_count,
        influential_citation_count=None,
        is_open_access=is_oa or bool(pdf_url),
        abstract=abstract,
        tldr=None,
        source=Provider.OPENALEX.value,
        external_id=short_id,
        volume=vol,
        issue=iss,
        pages=pages_str,
        funders=tuple(funders_list),
    )


def _parse_s2_paper(item: dict[str, Any]) -> PaperRecord | None:
    title = _clean_text(item.get("title"))
    if not title:
        return None

    authors: list[str] = []
    raw_authors = item.get("authors")
    if isinstance(raw_authors, list):
        for author in raw_authors:
            if isinstance(author, dict):
                name = _clean_text(author.get("name"))
                if name:
                    authors.append(name)

    year_raw = item.get("year")
    year = int(year_raw) if isinstance(year_raw, int) else None
    venue = _clean_text(item.get("venue"))

    ext_ids = item.get("externalIds")
    doi: str | None = None
    arxiv_id: str | None = None
    if isinstance(ext_ids, dict):
        doi = _normalize_doi(ext_ids.get("DOI"))
        raw_arxiv = ext_ids.get("ArXiv")
        if isinstance(raw_arxiv, str) and raw_arxiv.strip():
            arxiv_id = raw_arxiv.strip()

    pdf_url: str | None = None
    oa_pdf = item.get("openAccessPdf")
    if isinstance(oa_pdf, dict):
        pdf_url = _clean_text(oa_pdf.get("url"))
    if not pdf_url and arxiv_id:
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"

    url = f"https://doi.org/{doi}" if doi else _clean_text(item.get("url"))
    if not url and arxiv_id:
        url = f"https://arxiv.org/abs/{arxiv_id}"

    cit_raw = item.get("citationCount")
    citation_count = int(cit_raw) if isinstance(cit_raw, int) else None
    inf_raw = item.get("influentialCitationCount")
    influential_count = int(inf_raw) if isinstance(inf_raw, int) else None

    tldr_text: str | None = None
    tldr_obj = item.get("tldr")
    if isinstance(tldr_obj, dict):
        tldr_text = _clean_text(tldr_obj.get("text"))

    return PaperRecord(
        title=title,
        authors=tuple(authors),
        year=year,
        venue=venue,
        doi=doi,
        url=url,
        pdf_url=pdf_url,
        citation_count=citation_count,
        influential_citation_count=influential_count,
        is_open_access=bool(item.get("isOpenAccess")) or bool(pdf_url),
        abstract=_clean_text(item.get("abstract")),
        tldr=tldr_text,
        source=Provider.S2.value,
        external_id=_clean_text(item.get("paperId")),
    )


def _extract_crossref_year(item: dict[str, Any]) -> int | None:
    for key in ("published-print", "published-online", "issued", "created"):
        block = item.get(key)
        if isinstance(block, dict):
            date_parts = block.get("date-parts")
            if isinstance(date_parts, list) and date_parts:
                first_part = date_parts[FIRST_INDEX]
                if isinstance(first_part, list) and first_part:
                    year_val = first_part[FIRST_INDEX]
                    if isinstance(year_val, int):
                        return year_val
    return None


def _parse_crossref_work(item: dict[str, Any]) -> PaperRecord | None:
    titles = item.get("title")
    title_raw = (
        titles[FIRST_INDEX]
        if isinstance(titles, list) and titles and isinstance(titles[FIRST_INDEX], str)
        else None
    )
    title = _clean_text(title_raw)
    if not title:
        return None

    authors: list[str] = []
    raw_authors = item.get("author")
    if isinstance(raw_authors, list):
        for author in raw_authors:
            if isinstance(author, dict):
                given = _clean_text(author.get("given")) or ""
                family = _clean_text(author.get("family")) or ""
                full_name = f"{given} {family}".strip()
                if full_name:
                    authors.append(full_name)

    containers = item.get("container-title")
    venue = (
        _clean_text(containers[FIRST_INDEX])
        if isinstance(containers, list) and containers and isinstance(containers[FIRST_INDEX], str)
        else None
    )

    doi = _normalize_doi(item.get("DOI"))
    url = f"https://doi.org/{doi}" if doi else _clean_text(item.get("URL"))

    pdf_url: str | None = None
    links = item.get("link")
    if isinstance(links, list):
        for link_obj in links:
            if isinstance(link_obj, dict):
                ctype = str(link_obj.get("content-type", "")).lower()
                if "pdf" in ctype:
                    pdf_url = _clean_text(link_obj.get("URL"))
                    if pdf_url:
                        break

    cit_raw = item.get("is-referenced-by-count")
    citation_count = int(cit_raw) if isinstance(cit_raw, int) else None

    vol = _clean_text(str(item["volume"])) if item.get("volume") else None
    iss = _clean_text(str(item["issue"])) if item.get("issue") else None
    raw_page = item.get("page") or item.get("article-number")
    pages_str = _clean_text(str(raw_page)) if raw_page else None

    funders_list: list[str] = []
    raw_funders = item.get("funder")
    if isinstance(raw_funders, list):
        for f_obj in raw_funders:
            if isinstance(f_obj, dict):
                f_name = _clean_text(f_obj.get("name")) or ""
                awards_raw = f_obj.get("award")
                awards: list[str] = []
                if isinstance(awards_raw, list):
                    for aw in awards_raw:
                        aw_clean = _clean_text(str(aw))
                        if aw_clean and aw_clean not in awards:
                            awards.append(aw_clean)
                if f_name and awards:
                    label = f"{f_name} [{', '.join(awards)}]"
                else:
                    label = f_name or ", ".join(awards)
                if label and label not in funders_list:
                    funders_list.append(label)

    return PaperRecord(
        title=title,
        authors=tuple(authors),
        year=_extract_crossref_year(item),
        venue=venue,
        doi=doi,
        url=url,
        pdf_url=pdf_url,
        citation_count=citation_count,
        influential_citation_count=None,
        is_open_access=bool(pdf_url),
        abstract=_clean_text(item.get("abstract")),
        tldr=None,
        source=Provider.CROSSREF.value,
        external_id=doi,
        volume=vol,
        issue=iss,
        pages=pages_str,
        funders=tuple(funders_list),
    )


def _parse_arxiv_entry(entry: ET.Element) -> PaperRecord | None:
    title = _clean_text(entry.findtext(f"{ATOM_NS}title"))
    if not title:
        return None

    authors: list[str] = []
    for author_el in entry.findall(f"{ATOM_NS}author"):
        name = _clean_text(author_el.findtext(f"{ATOM_NS}name"))
        if name:
            authors.append(name)

    published = _clean_text(entry.findtext(f"{ATOM_NS}published"))
    year: int | None = None
    if published and len(published) >= 4 and published[:4].isdigit():
        year = int(published[:4])

    entry_id = _clean_text(entry.findtext(f"{ATOM_NS}id"))
    arxiv_short = entry_id.rsplit("/abs/", maxsplit=1)[LAST_INDEX] if entry_id else None

    pdf_url: str | None = None
    for link_el in entry.findall(f"{ATOM_NS}link"):
        if link_el.attrib.get("title") == "pdf" or link_el.attrib.get("type") == "application/pdf":
            pdf_url = _clean_text(link_el.attrib.get("href"))
            break
    if not pdf_url and arxiv_short:
        pdf_url = f"https://arxiv.org/pdf/{arxiv_short}.pdf"

    doi = _normalize_doi(entry.findtext(f"{ARXIV_NS}doi"))
    journal_ref = _clean_text(entry.findtext(f"{ARXIV_NS}journal_ref"))
    venue = journal_ref or "arXiv preprint"
    url = f"https://doi.org/{doi}" if doi else entry_id

    return PaperRecord(
        title=title,
        authors=tuple(authors),
        year=year,
        venue=venue,
        doi=doi,
        url=url,
        pdf_url=pdf_url,
        citation_count=None,
        influential_citation_count=None,
        is_open_access=True,
        abstract=_clean_text(entry.findtext(f"{ATOM_NS}summary")),
        tldr=None,
        source=Provider.ARXIV.value,
        external_id=f"arXiv:{arxiv_short}" if arxiv_short else None,
    )
