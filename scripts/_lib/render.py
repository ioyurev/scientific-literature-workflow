"""Markdown formatting and terminal/file output emitters."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from _lib.models import (
    COMPACT_SNIPPET_CHARS,
    FIRST_INDEX,
    LAST_INDEX,
    GraphMode,
    GraphResult,
    PaperRecord,
    PdfExtractResult,
    _log_warn,
)

if TYPE_CHECKING:
    from _lib.mp_client import MpSummaryRecord


def _format_author_label(authors: tuple[str, ...], year: int | None) -> str:
    year_str = str(year) if year is not None else "n.d."
    if not authors:
        return f"Unknown, {year_str}"
    first_author = authors[FIRST_INDEX]
    if len(authors) == 1:
        return f"{first_author}, {year_str}"
    if len(authors) == 2:
        return f"{first_author} & {authors[LAST_INDEX]}, {year_str}"
    return f"{first_author} et al., {year_str}"


def _format_paper_markdown(
    record: PaperRecord,
    index: int,
    *,
    compact: bool = False,
) -> str:
    label = _format_author_label(record.authors, record.year)
    headline = f"{label} — {record.title}"
    if record.url:
        title_line = f"{index}. 🔗 **[{headline}]({record.url})**"
    else:
        title_line = f"{index}. **{headline}**"

    meta_parts: list[str] = []
    if record.venue:
        meta_parts.append(f"Venue: *{record.venue}*")
    bib_tokens: list[str] = []
    if record.volume:
        bib_tokens.append(f"Vol. {record.volume}")
    if record.issue:
        bib_tokens.append(f"No. {record.issue}")
    if record.pages:
        bib_tokens.append(f"P. {record.pages}")
    if bib_tokens:
        meta_parts.append(", ".join(bib_tokens))
    if record.doi:
        meta_parts.append(f"DOI: `{record.doi}`")
    if record.citation_count is not None:
        cit_str = f"Citations: {record.citation_count}"
        if record.influential_citation_count is not None:
            cit_str = f"{cit_str} (influential: {record.influential_citation_count})"
        meta_parts.append(cit_str)
    if record.query_overlap is not None:
        meta_parts.append(f"Query overlap: {record.query_overlap}")
    if record.seed_overlap is not None:
        meta_parts.append(f"Seed overlap: {record.seed_overlap}")
    if record.is_influential_edge:
        meta_parts.append("Influential citation: yes")
    if record.citation_intents:
        meta_parts.append(f"Intents: {', '.join(record.citation_intents)}")
    if record.structure_ids:
        meta_parts.append(f"Structure IDs: `{', '.join(record.structure_ids)}`")
    meta_parts.append(f"Source: `{record.source}`")
    if record.pdf_url:
        meta_parts.append(f"[Open Access PDF]({record.pdf_url})")

    lines = [title_line]
    if record.resolution_note:
        lines.append(f"   - ⚠️ **{record.resolution_note}**")
    lines.append(f"   - {' | '.join(meta_parts)}")
    if record.authors and not compact:
        lines.append(f"   - **Authors:** {', '.join(record.authors[:8])}")
    if record.funders and not compact:
        lines.append(f"   - **Funding / Grants:** {'; '.join(record.funders[:6])}")
    if record.mp_summary:
        lines.append(f"   - **Materials Project Summary:** `{record.mp_summary}`")
    if record.tldr:
        lines.append(f"   - **TLDR (navigational):** {record.tldr}")
    if record.abstract:
        if compact:
            if not record.tldr:
                snippet = record.abstract[:COMPACT_SNIPPET_CHARS]
                suffix = "..." if len(record.abstract) > COMPACT_SNIPPET_CHARS else ""
                lines.append(f"   - **Snippet (navigational):** {snippet}{suffix}")
        else:
            lines.append(f"   - **Abstract (navigational):** {record.abstract}")
    return "\n".join(lines)


def _render_records_markdown(
    title: str,
    records: list[PaperRecord],
    *,
    compact: bool = False,
) -> str:
    banner = (
        "> **[NAVIGATION ONLY — NOT FULL-TEXT EVIDENCE]** Metadata, abstracts, and TLDRs "
        "below are for Stage 2 source triage only. Full texts must be loaded before citing "
        "or claiming verified parameters.\n"
    )
    lines = [banner, f"## {title} ({len(records)} results)\n"]
    if not records:
        lines.append("_No matching records found._\n")
        return "\n".join(lines)

    for idx in range(len(records)):
        lines.append(_format_paper_markdown(records[idx], idx + 1, compact=compact))
        lines.append("")
    return "\n".join(lines)


def _render_graph_markdown(graph: GraphResult, mode: GraphMode) -> str:
    sections: list[str] = [
        _render_records_markdown("Seed Works", list(graph.seeds)),
    ]
    if mode in (GraphMode.PRIOR, GraphMode.BOTH):
        sections.append(
            _render_records_markdown(
                "Prior Works (Foundational / Referenced by Seeds)",
                list(graph.prior_works),
            )
        )
    if mode in (GraphMode.DERIVATIVE, GraphMode.BOTH):
        sections.append(
            _render_records_markdown(
                "Derivative Works (Citing the Seeds)",
                list(graph.derivative_works),
            )
        )
    return "\n".join(sections)


def _render_pdf_extract_markdown(result: PdfExtractResult) -> str:
    lines = [
        (
            f"## Full-Text Extract: {result.source} "
            f"(extracted {len(result.extracted_pages)} of {result.total_pages} pages)"
        )
    ]
    if result.cached_pdf_path:
        lines.append(f"- **Cached PDF:** `{result.cached_pdf_path}`")
    lines.append("")
    if result.term_summaries:
        lines.append("### Query Term Hit Summary (100% of selected pages scanned)")
        for item in result.term_summaries:
            if item.total_hits == 0:
                lines.append(f"- `{item.term}`: **0 hits**")
            else:
                p_str = ", ".join(str(p) for p in item.pages[:15])
                if len(item.pages) > 15:
                    p_str = f"{p_str}, ... ({len(item.pages)} pages)"
                lines.append(f"- `{item.term}`: **{item.total_hits} hits** (pages: {p_str})")
                for sn in item.snippets:
                    lines.append(f"  - {sn}")
        lines.append("")
    if not result.extracted_pages:
        lines.append("_No matching text extracted from the specified pages._\n")
        return "\n".join(lines)
    for page in result.extracted_pages:
        lines.append(f"### Page {page.page_number}")
        lines.append(page.text)
        lines.append("")
    if result.truncated:
        lines.append(
            "_...[Output truncated at --max-chars limit; use --pages or --query to narrow scope]..._\n"
        )
    return "\n".join(lines)


def _render_mp_markdown(records: list[MpSummaryRecord]) -> str:
    lines = [f"## Materials Project Summary ({len(records)} records)\n"]
    if not records:
        lines.append("_No matching Materials Project records found._\n")
        return "\n".join(lines)

    for idx, rec in enumerate(records, start=1):
        sg = rec.spacegroup_symbol or "?"
        sg_num = f" (#{rec.spacegroup_number})" if rec.spacegroup_number is not None else ""
        cs = f", {rec.crystal_system}" if rec.crystal_system else ""
        lines.append(f"{idx}. **`{rec.material_id}`** — **{rec.formula}** (`{sg}`{sg_num}{cs})")
        if rec.mismatch_warning:
            lines.append(f"   - ⚠️ **{rec.mismatch_warning}**")
        elif rec.requested_legacy_id and rec.requested_legacy_id != rec.material_id:
            lines.append(f"   - **Requested ID:** `{rec.requested_legacy_id}`")
        details: list[str] = []
        if rec.nsites is not None:
            z_txt = f", Z={rec.z_fu}" if rec.z_fu is not None else ""
            details.append(f"nsites: `{rec.nsites}`{z_txt}")
        if rec.volume is not None:
            details.append(f"V: `{rec.volume:.2f}` Å³")
        if rec.band_gap is not None:
            gap_kind = "direct" if rec.is_gap_direct else "indirect"
            details.append(f"E_g: `{rec.band_gap:.4f}` eV ({gap_kind})")
        if rec.formation_energy_per_atom is not None:
            kj_txt = (
                f" (`{rec.formation_energy_kj_per_mol_fu:.2f}` kJ/mol f.u.)"
                if rec.formation_energy_kj_per_mol_fu is not None
                else ""
            )
            details.append(f"ΔfH°(0 K): `{rec.formation_energy_per_atom:.4f}` eV/atom{kj_txt}")
        if rec.energy_above_hull is not None:
            details.append(f"E_hull: `{rec.energy_above_hull:.4f}` eV/atom")
        if details:
            lines.append(f"   - {' | '.join(details)}")
        lines.append("")
    return "\n".join(lines)


def _emit_output(text: str, output_path: Path | None) -> None:
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(text, encoding="utf-8")
        _log_warn(f"Wrote output to {output_path}")
    else:
        sys.stdout.write(text)
        if not text.endswith("\n"):
            sys.stdout.write("\n")
