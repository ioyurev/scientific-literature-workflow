"""Materials Project Summary API v0.88+ client and stoichiometry helpers."""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass

from _lib.http_client import _get_env_secret, _http_get_json
from _lib.models import (
    EV_TO_KJ_PER_MOL,
    MP_SUMMARY_BASE,
    MP_SUMMARY_FIELDS,
    _log_warn,
)

MP_ID_RE = re.compile(r"^mp-[a-z0-9]+$", re.IGNORECASE)
_FORMULA_TOKEN_RE = re.compile(r"([A-Z][a-z]?)(\d*)|(\()|(\))(\d*)")
_OSTI_TITLE_RE = re.compile(
    r"^Materials Data on\s+([A-Za-z0-9()]+)\s+by Materials Project",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MpSummaryRecord:
    """Structured record returned by the Materials Project Summary API."""

    material_id: str
    formula: str
    crystal_system: str | None
    spacegroup_symbol: str | None
    spacegroup_number: int | None
    nsites: int | None
    z_fu: int | None
    volume: float | None
    band_gap: float | None
    is_gap_direct: bool | None
    formation_energy_per_atom: float | None
    formation_energy_kj_per_mol_fu: float | None
    energy_above_hull: float | None
    requested_legacy_id: str | None = None
    mismatch_warning: str | None = None


def parse_formula_counts(formula: str) -> dict[str, int]:
    """Parse chemical formula with optional parentheses into element counts."""
    cleaned = formula.strip().replace(" ", "")
    if not cleaned:
        return {}
    stack: list[dict[str, int]] = [{}]
    for match in _FORMULA_TOKEN_RE.finditer(cleaned):
        elem = match.group(1)
        count_str = match.group(2)
        open_paren = match.group(3)
        close_paren = match.group(4)
        mult_str = match.group(5)
        if elem:
            count = int(count_str) if count_str else 1
            current = stack.pop()
            current[elem] = current.get(elem, 0) + count
            stack.append(current)
        elif open_paren:
            stack.append({})
        elif close_paren:
            if len(stack) == 1:
                continue
            mult = int(mult_str) if mult_str else 1
            group = stack.pop()
            parent = stack.pop()
            for sym, cnt in group.items():
                parent[sym] = parent.get(sym, 0) + cnt * mult
            stack.append(parent)
    return stack.pop() if len(stack) == 1 else {}


def count_atoms_in_formula(formula: str) -> int:
    """Return total atom count per formula unit (handling parentheses like Sm2(SO4)3)."""
    return sum(parse_formula_counts(formula).values())


def formulas_equivalent(first: str, second: str) -> bool:
    """Compare two formulas by canonical element stoichiometry (e.g. Sm2O2S == Sm2SO2)."""
    counts_a = parse_formula_counts(first)
    counts_b = parse_formula_counts(second)
    return bool(counts_a) and counts_a == counts_b


def extract_mp_formula_from_osti_title(title: str) -> str | None:
    """Extract composition token from standard Materials Project OSTI dataset title."""
    match = _OSTI_TITLE_RE.search(title.strip())
    return match.group(1) if match else None


def _parse_mp_summary_item(
    item: dict[str, object],
    *,
    requested_legacy_id: str | None = None,
    mismatch_warning: str | None = None,
) -> MpSummaryRecord | None:
    material_id = str(item.get("material_id") or "").strip()
    formula = str(item.get("formula_pretty") or "").strip()
    if not material_id or not formula:
        return None

    sym_raw = item.get("symmetry")
    sym = sym_raw if isinstance(sym_raw, dict) else {}
    crystal_system = str(sym["crystal_system"]).strip() if sym.get("crystal_system") else None
    sg_symbol = str(sym["symbol"]).strip() if sym.get("symbol") else None
    sg_num_raw = sym.get("number")
    sg_number = int(sg_num_raw) if isinstance(sg_num_raw, int) else None

    nsites_raw = item.get("nsites")
    nsites = int(nsites_raw) if isinstance(nsites_raw, int) else None
    atoms_per_fu = count_atoms_in_formula(formula)
    z_fu = (
        (nsites // atoms_per_fu)
        if (nsites and atoms_per_fu > 0 and nsites % atoms_per_fu == 0)
        else None
    )

    vol_raw = item.get("volume")
    volume = float(vol_raw) if isinstance(vol_raw, (int, float)) else None

    bg_raw = item.get("band_gap")
    band_gap = float(bg_raw) if isinstance(bg_raw, (int, float)) else None
    is_direct_raw = item.get("is_gap_direct")
    is_gap_direct = bool(is_direct_raw) if isinstance(is_direct_raw, bool) else None

    ef_raw = item.get("formation_energy_per_atom")
    ef_atom = float(ef_raw) if isinstance(ef_raw, (int, float)) else None
    ef_fu = (
        ef_atom * float(atoms_per_fu) * EV_TO_KJ_PER_MOL
        if (ef_atom is not None and atoms_per_fu > 0)
        else None
    )

    ehull_raw = item.get("energy_above_hull")
    e_hull = float(ehull_raw) if isinstance(ehull_raw, (int, float)) else None

    return MpSummaryRecord(
        material_id=material_id,
        formula=formula,
        crystal_system=crystal_system,
        spacegroup_symbol=sg_symbol,
        spacegroup_number=sg_number,
        nsites=nsites,
        z_fu=z_fu,
        volume=volume,
        band_gap=band_gap,
        is_gap_direct=is_gap_direct,
        formation_energy_per_atom=ef_atom,
        formation_energy_kj_per_mol_fu=ef_fu,
        energy_above_hull=e_hull,
        requested_legacy_id=requested_legacy_id,
        mismatch_warning=mismatch_warning,
    )


def _fetch_mp_summary(
    query_params: dict[str, str],
    *,
    api_key: str,
    timeout: float,
) -> list[dict[str, object]]:
    params = dict(query_params)
    params["_fields"] = MP_SUMMARY_FIELDS
    url = f"{MP_SUMMARY_BASE}?{urllib.parse.urlencode(params)}"
    payload = _http_get_json(
        url=url,
        timeout=timeout,
        extra_headers={"X-API-KEY": api_key},
    )
    if not payload:
        return []
    data = payload.get("data")
    if not isinstance(data, list):
        return []
    return [row for row in data if isinstance(row, dict)]


def lookup_mp_materials(
    targets: list[str],
    *,
    expect_formula: str | None = None,
    timeout: float = 20.0,
) -> list[MpSummaryRecord]:
    """Query Materials Project Summary API by formula or MP ID with legacy redirect checks."""
    api_key = _get_env_secret("MP_API_KEY")
    if not api_key:
        _log_warn("MP_API_KEY is not configured in environment or .env.")
        return []

    records: list[MpSummaryRecord] = []
    for raw_target in targets:
        target = raw_target.strip()
        if not target:
            continue
        if MP_ID_RE.match(target):
            rows = _fetch_mp_summary(
                {"material_ids": target},
                api_key=api_key,
                timeout=timeout,
            )
            parsed_row = (
                _parse_mp_summary_item(next(iter(rows)), requested_legacy_id=target)
                if rows
                else None
            )
            if parsed_row is not None:
                if expect_formula and not formulas_equivalent(parsed_row.formula, expect_formula):
                    warn = (
                        f"Requested MP ID '{target}' resolved to '{parsed_row.formula}' "
                        f"({parsed_row.material_id}), which mismatches expected '{expect_formula}'."
                    )
                    _log_warn(warn)
                    fallback_rows = _fetch_mp_summary(
                        {"formula": expect_formula},
                        api_key=api_key,
                        timeout=timeout,
                    )
                    for row in fallback_rows:
                        rec = _parse_mp_summary_item(
                            row,
                            requested_legacy_id=target,
                            mismatch_warning=warn,
                        )
                        if rec is not None:
                            records.append(rec)
                    continue
                records.append(parsed_row)
                continue

            _log_warn(f"No Materials Project record returned for ID '{target}'.")
            if expect_formula:
                fallback_rows = _fetch_mp_summary(
                    {"formula": expect_formula},
                    api_key=api_key,
                    timeout=timeout,
                )
                for row in fallback_rows:
                    rec = _parse_mp_summary_item(
                        row,
                        requested_legacy_id=target,
                        mismatch_warning=f"Legacy MP ID '{target}' returned 0 records; queried by formula '{expect_formula}'.",
                    )
                    if rec is not None:
                        records.append(rec)
            continue

        rows = _fetch_mp_summary({"formula": target}, api_key=api_key, timeout=timeout)
        formula_recs: list[MpSummaryRecord] = []
        for row in rows:
            rec = _parse_mp_summary_item(row)
            if rec is not None:
                formula_recs.append(rec)
        formula_recs.sort(
            key=lambda r: (
                r.energy_above_hull if r.energy_above_hull is not None else 999.0,
                r.material_id,
            )
        )
        records.extend(formula_recs)
    return records


def format_mp_inline_summary(records: list[MpSummaryRecord]) -> str | None:
    """Format top Materials Project record into a compact one-line summary for paper cards."""
    if not records:
        return None
    top = next(iter(records))
    sg = f"{top.spacegroup_symbol}" if top.spacegroup_symbol else "?"
    z_part = f", Z={top.z_fu}" if top.z_fu is not None else ""
    gap_kind = "direct" if top.is_gap_direct else "indirect"
    gap_part = f", E_g={top.band_gap:.3f} eV ({gap_kind})" if top.band_gap is not None else ""
    ef_part = (
        f", dHf(0K)={top.formation_energy_per_atom:.4f} eV/atom "
        f"({top.formation_energy_kj_per_mol_fu:.1f} kJ/mol f.u.)"
        if (
            top.formation_energy_per_atom is not None
            and top.formation_energy_kj_per_mol_fu is not None
        )
        else ""
    )
    hull_part = (
        f", E_hull={top.energy_above_hull:.4f} eV/atom" if top.energy_above_hull is not None else ""
    )
    extra = f" (+{len(records) - 1} polymorphs)" if len(records) > 1 else ""
    return f"{top.material_id} ({top.formula}, {sg}{z_part}{gap_part}{ef_part}{hull_part}){extra}"
