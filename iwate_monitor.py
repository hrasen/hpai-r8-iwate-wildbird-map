"""Iwate Prefecture wild bird HPAI monitor, reconciler, and static map generator."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sys
from pathlib import Path
from typing import Any

import requests

from common import (
    IWATE_MUNICIPALITIES,
    IWATE_PREF_URL,
    MOE_INDEX_URL,
    REQUEST_HEADERS,
    STATUS_CONFIRMED,
    STATUS_LABELS,
    STATUS_NEGATIVE,
    STATUS_PENDING,
    atomic_write_json,
    atomic_write_text,
    format_month_day,
    is_empty_or_dash,
    is_non_bird_sample_type,
    normalize_compact,
    normalize_text,
    now_jst_iso,
)
from iwate_parse import (
    parse_iwate_pref_html,
    parse_moe_index_html,
    parse_moe_pdf,
)

SCRIPT_DIR = Path(__file__).resolve().parent

DATA_JSON_NAME = "iwate_r8_wildbird_data.json"
STATE_JSON_NAME = "iwate_state.json"
MANUAL_OVERRIDES_NAME = "manual_overrides.json"
GEOJSON_NAME = "iwate_municipalities.geojson"
TEMPLATE_HTML_NAME = "iwate_map_template.html"
OUTPUT_HTML_NAME = "index.html"

DISCREPANCY_LABELS = {
    "collection_date": "回収日（収容日）",
    "municipality": "市町村",
    "species": "種名（鳥の種類）",
    "positive_count": "陽性羽数（陽性個体数）",
    "rapid_test_result": "簡易検査結果",
    "gene_test_result": "遺伝子検査結果",
    "pathogenicity_result": "病原性・最終判定",
    "zone_designated": "重点区域 指定日",
    "zone_lifted": "重点区域 解除日",
}


def setup_logger() -> logging.Logger:
    logger = logging.getLogger("iwate_monitor")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
        )
        logger.addHandler(handler)
    return logger


logger = setup_logger()


def fetch_text(url: str, timeout: int = 30) -> str:
    resp = requests.get(url, headers=REQUEST_HEADERS, timeout=timeout)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"
    return resp.text


def fetch_bytes(url: str, timeout: int = 45) -> bytes:
    resp = requests.get(url, headers=REQUEST_HEADERS, timeout=timeout)
    resp.raise_for_status()
    return resp.content


def _is_negative_or_indeterminate(text: str) -> bool:
    c = normalize_compact(text)
    if not c:
        return False
    return ("陰性" in c) or ("判定不能" in c) or ("高病原性でない" in c)


def _is_high_path_confirmed(text: str) -> bool:
    c = normalize_compact(text)
    if not c:
        return False
    if _is_negative_or_indeterminate(c):
        return False
    if "低病原性" in c:
        return False
    return "高病原性" in c


def classify_status(moe_row: dict[str, Any] | None, pref_row: dict[str, Any] | None) -> str:
    """Classify into confirmed / pending / negative (DESIGN.md §2).

    MOE final_result & gene_pathogenicity are authoritative.
    '低病原性' is never classified as confirmed.
    '陰性（高病原性でない...）' is strictly negative (never misclassified as confirmed).
    """
    if moe_row:
        final_res = moe_row.get("final_result", "")
        gene_path = moe_row.get("gene_pathogenicity", "")
        if _is_negative_or_indeterminate(final_res) or _is_negative_or_indeterminate(gene_path):
            return STATUS_NEGATIVE
        if _is_high_path_confirmed(final_res) or _is_high_path_confirmed(gene_path):
            return STATUS_CONFIRMED

    if pref_row:
        pref_path = pref_row.get("pathogenicity_result", "")
        pref_gene = pref_row.get("gene_test_result", "")
        if _is_negative_or_indeterminate(pref_path) or _is_negative_or_indeterminate(pref_gene):
            return STATUS_NEGATIVE
        if _is_high_path_confirmed(pref_path):
            return STATUS_CONFIRMED

    return STATUS_PENDING


def _rapid_polarity(val: str) -> str:
    c = normalize_compact(val)
    if not c:
        return ""
    if "陽性" in c:
        return "positive"
    if "陰性" in c:
        return "negative"
    if "検査中" in c:
        return "pending"
    return c


def _compute_discrepancies(
    pref_row: dict[str, Any] | None, moe_row: dict[str, Any] | None
) -> dict[str, dict[str, str]]:
    """Record substantive disagreements when BOTH sources report non-empty conflicting values."""
    if not pref_row or not moe_row:
        return {}

    diffs: dict[str, dict[str, str]] = {}

    if (
        pref_row.get("collection_date")
        and moe_row.get("collection_date")
        and pref_row["collection_date"] != moe_row["collection_date"]
    ):
        diffs["collection_date"] = {
            "label": DISCREPANCY_LABELS["collection_date"],
            "pref": format_month_day(pref_row["collection_date"]),
            "moe": format_month_day(moe_row["collection_date"]),
        }

    if (
        pref_row.get("municipality")
        and moe_row.get("municipality")
        and pref_row["municipality"] != moe_row["municipality"]
    ):
        diffs["municipality"] = {
            "label": DISCREPANCY_LABELS["municipality"],
            "pref": pref_row["municipality"],
            "moe": moe_row["municipality"],
        }

    if (
        pref_row.get("species")
        and moe_row.get("species")
        and normalize_compact(pref_row["species"]) != normalize_compact(moe_row["species"])
    ):
        diffs["species"] = {
            "label": DISCREPANCY_LABELS["species"],
            "pref": pref_row["species"],
            "moe": moe_row["species"],
        }

    if (
        pref_row.get("positive_count") is not None
        and moe_row.get("positive_count") is not None
        and pref_row["positive_count"] != moe_row["positive_count"]
    ):
        if is_non_bird_sample_type(moe_row.get("sample_type")):
            diffs["positive_count"] = {
                "label": "検体数・検出数",
                "pref": pref_row.get("positive_count_raw") or f"{pref_row['positive_count']}検体",
                "moe": moe_row.get("positive_count_raw") or f"{moe_row['positive_count']}検体",
            }
        else:
            diffs["positive_count"] = {
                "label": DISCREPANCY_LABELS["positive_count"],
                "pref": f"{pref_row['positive_count']}羽",
                "moe": f"{moe_row['positive_count']}羽",
            }

    p_rapid = pref_row.get("rapid_test_result", "")
    m_rapid = moe_row.get("rapid_test_result", "")
    if p_rapid and m_rapid and _rapid_polarity(p_rapid) != _rapid_polarity(m_rapid):
        diffs["rapid_test_result"] = {
            "label": DISCREPANCY_LABELS["rapid_test_result"],
            "pref": p_rapid,
            "moe": m_rapid,
        }

    p_gene = pref_row.get("gene_test_result", "")
    m_gene = moe_row.get("ha_subtype", "")
    if p_gene and m_gene and p_gene != "検査中" and m_gene != "検査中":
        pg_c = normalize_compact(p_gene)
        mg_c = normalize_compact(m_gene)
        # Compatible if one contains the other's subtype token (e.g. 'H5亜型陽性' vs 'H5亜型')
        if pg_c != mg_c and not (mg_c in pg_c or pg_c in mg_c):
            diffs["gene_test_result"] = {
                "label": DISCREPANCY_LABELS["gene_test_result"],
                "pref": p_gene,
                "moe": m_gene,
            }

    p_path = pref_row.get("pathogenicity_result", "")
    m_final = moe_row.get("final_result", "") or moe_row.get("gene_pathogenicity", "")
    if p_path and m_final and p_path != "検査中" and m_final != "検査中":
        p_neg = _is_negative_or_indeterminate(p_path)
        m_neg = _is_negative_or_indeterminate(m_final)
        p_hi = _is_high_path_confirmed(p_path)
        m_hi = _is_high_path_confirmed(m_final)
        if (p_neg != m_neg) or (p_hi != m_hi):
            diffs["pathogenicity_result"] = {
                "label": DISCREPANCY_LABELS["pathogenicity_result"],
                "pref": p_path,
                "moe": m_final,
            }

    if (
        pref_row.get("zone_designated")
        and moe_row.get("zone_designated")
        and pref_row["zone_designated"] != moe_row["zone_designated"]
    ):
        diffs["zone_designated"] = {
            "label": DISCREPANCY_LABELS["zone_designated"],
            "pref": pref_row.get("zone_designated_display") or pref_row["zone_designated"],
            "moe": moe_row.get("zone_designated_display") or moe_row["zone_designated"],
        }

    if pref_row.get("zone_lifted_date") and moe_row.get("zone_lifted_date"):
        if (
            pref_row["zone_lifted_date"] != moe_row["zone_lifted_date"]
            or pref_row.get("zone_lifted_status") != moe_row.get("zone_lifted_status")
        ):
            diffs["zone_lifted"] = {
                "label": DISCREPANCY_LABELS["zone_lifted"],
                "pref": pref_row.get("zone_lifted_display") or pref_row["zone_lifted_raw"],
                "moe": moe_row.get("zone_lifted_display") or moe_row["zone_lifted_raw"],
            }

    return diffs


def _load_manual_overrides(path: Path) -> dict[str, Any]:
    """Read manual_overrides.json in read-only mode (never modify it)."""
    if not path.exists():
        return {"cases": {}}
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} の形式が不正です（JSONオブジェクトではありません）")
    cases = data.get("cases", {})
    if not isinstance(cases, dict):
        raise ValueError(f"{path.name} の 'cases' はオブジェクトである必要があります")
    return data


def _parse_case_no_int(val: Any) -> int | None:
    """Parse an explicit numeric case number (int or digit string), returning None if absent/unnumbered."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    s = normalize_compact(str(val))
    if not s or not s.isdigit():
        return None
    return int(s)


def _has_conflicting_pref_no(m_row: dict[str, Any], p_row: dict[str, Any]) -> bool:
    """Return True if both MOE and Pref rows carry explicit prefectural case numbers that disagree."""
    m_pno = _parse_case_no_int(m_row.get("moe_pref_case_no"))
    p_pno = _parse_case_no_int(p_row.get("pref_no"))
    return m_pno is not None and p_pno is not None and m_pno != p_pno


def _parse_attribute_manual_key(key: str) -> tuple[str, str, str] | None:
    """Parse attribute-based manual override key into (municipality_code, collection_date, species_norm).

    Supported forms (all matched statelessly by (municipality_code, collection_date, species) only):
    - 'case:<municipality_code>:<YYYY-MM-DD>:<species>'
    - 'case:<municipality_code>:<YYYY-MM-DD>:<species>:<seq>' (trailing seq ignored)
    - '<municipality_code>:<YYYY-MM-DD>:<species>' (legacy 3-part key)
    """
    if not key or key.startswith(("moe:", "pref:")):
        return None
    parts = key.split(":")
    if parts[0] == "case":
        if len(parts) == 4:
            _, muni_code, col_date, species = parts
        elif len(parts) == 5 and parts[4].isdigit():
            _, muni_code, col_date, species, _ = parts
        else:
            return None
    elif len(parts) == 3:
        muni_code, col_date, species = parts
    else:
        return None
    if muni_code not in IWATE_MUNICIPALITIES:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", col_date):
        return None
    sp_norm = normalize_compact(species)
    if not sp_norm:
        return None
    return (muni_code, col_date, sp_norm)


def _build_manual_override_obj(matched_key: str, entry: dict[str, Any]) -> dict[str, Any]:
    links = entry.get("links") or []
    clean_links = [
        {"label": str(item.get("label", "")), "url": str(item.get("url", ""))}
        for item in links
        if isinstance(item, dict) and item.get("url")
    ]
    return {
        "matched_key": matched_key,
        "note": str(entry.get("note", "") or ""),
        "links": clean_links,
        "verified_at": str(entry.get("verified_at", "") or ""),
    }


def _match_manual_key_records(key: str, records: list[dict[str, Any]]) -> tuple[int, list[int]]:
    """Statelessly match a manual_overrides.json key against current records.

    Returns (priority, matching_record_indices) where priority is:
      1: 'moe:<domestic_no>' (official permanent key)
      2: 'pref:<pref_no>' (official permanent key)
      3: attribute key ('case:<muni>:<date>:<species>' / legacy 3-part / trailing ':seq' ignored)
      4: unrecognized key (always 0 matches)
    """
    if key.startswith("moe:"):
        mno = _parse_case_no_int(key[4:])
        if mno is None:
            return (1, [])
        return (1, [i for i, rec in enumerate(records) if rec.get("moe_case_no") == mno])

    if key.startswith("pref:"):
        pno_raw = normalize_compact(key[5:])
        if not pno_raw:
            return (2, [])
        pno_int = _parse_case_no_int(pno_raw)
        if pno_int is not None:
            return (
                2,
                [
                    i
                    for i, rec in enumerate(records)
                    if _parse_case_no_int(rec.get("pref_no")) == pno_int
                ],
            )
        return (
            2,
            [
                i
                for i, rec in enumerate(records)
                if normalize_compact(rec.get("pref_no")) == pno_raw
            ],
        )

    attr = _parse_attribute_manual_key(key)
    if attr is not None:
        muni_code, col_date, sp_norm = attr
        return (
            3,
            [
                i
                for i, rec in enumerate(records)
                if rec["municipality_code"] == muni_code
                and rec["collection_date"] == col_date
                and normalize_compact(rec["species"]) == sp_norm
            ],
        )

    return (4, [])


def _rows_compatible_unnumbered(m_row: dict[str, Any], p_row: dict[str, Any]) -> bool:
    """Return True if an unmatched MOE row and Pref row are compatible candidates.

    Compatibility conditions:
      1. No conflicting explicit prefectural case numbers.
      2. No status contradiction: Pref lists positive/pending cases only, so an MOE row
         that is negative or has a finalized zone lift ('解除') is NEVER compatible with
         a non-negative (or unlifted) Pref row without explicit case number agreement.
      3. Same (municipality_code, collection_date, species).
      4. For positive_count and zone_designated: if BOTH rows have non-empty values, they must agree;
         if EITHER or BOTH are blank/None, they are treated as compatible (cannot exclude a blank candidate).
    """
    if _has_conflicting_pref_no(m_row, p_row):
        return False
    m_status = classify_status(m_row, None)
    p_status = classify_status(None, p_row)
    m_lifted = m_row.get("zone_lifted_status") == "解除"
    if (m_status == STATUS_NEGATIVE or m_lifted) and p_status != STATUS_NEGATIVE:
        return False
    if (
        m_row["municipality_code"] != p_row["municipality_code"]
        or m_row["collection_date"] != p_row["collection_date"]
        or normalize_compact(m_row["species"]) != normalize_compact(p_row["species"])
    ):
        return False
    m_cnt = m_row.get("positive_count")
    p_cnt = p_row.get("positive_count")
    if m_cnt is not None and p_cnt is not None and m_cnt != p_cnt:
        return False
    m_des = m_row.get("zone_designated") or ""
    p_des = p_row.get("zone_designated") or ""
    if m_des and p_des and m_des != p_des:
        return False
    return True


def _match_previous_by_official_no(
    items: list[dict[str, Any]],
    prev_cases: list[dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    """Match current items to prev_cases strictly 1-to-1 using official published numbers ONLY.

    Unnumbered rows are never tracked across runs. No attribute fallbacks are used.
    Levels:
      1. moe_case_no (strict 1-to-1, excluding conflicting moe_pref_case_no/pref_no)
      2. moe_pref_case_no / pref_no (strict 1-to-1; handles domestic no duplication/correction)
    """
    if not items or not prev_cases:
        return {}

    prev_meta: list[dict[str, Any]] = []
    for pc in prev_cases:
        p_moe = _parse_case_no_int(pc.get("moe_case_no"))
        p_pref = _parse_case_no_int(pc.get("pref_no"))
        p_mpref = _parse_case_no_int(pc.get("moe_pref_case_no"))
        prev_meta.append(
            {
                "raw": pc,
                "moe": p_moe,
                "eff_pref": p_pref if p_pref is not None else p_mpref,
            }
        )

    item_meta: list[dict[str, Any]] = []
    for it in items:
        i_moe = _parse_case_no_int(it.get("moe_case_no"))
        i_pref = _parse_case_no_int(it.get("pref_no"))
        i_mpref = _parse_case_no_int(it.get("moe_pref_case_no"))
        item_meta.append(
            {
                "moe": i_moe,
                "eff_pref": i_pref if i_pref is not None else i_mpref,
            }
        )

    matched: dict[int, dict[str, Any]] = {}
    used_items: set[int] = set()
    used_prev: set[int] = set()

    def _run_level(key_field: str, check_pref_conflict: bool) -> None:
        cur_groups: dict[int, list[int]] = {}
        prev_groups: dict[int, list[int]] = {}
        for i_idx, im in enumerate(item_meta):
            if i_idx in used_items:
                continue
            k = im[key_field]
            if k is not None:
                cur_groups.setdefault(k, []).append(i_idx)
        for p_idx, pm in enumerate(prev_meta):
            if p_idx in used_prev:
                continue
            k = pm[key_field]
            if k is not None:
                prev_groups.setdefault(k, []).append(p_idx)

        for k, cur_list in cur_groups.items():
            prev_list = prev_groups.get(k)
            if not prev_list or len(cur_list) != 1 or len(prev_list) != 1:
                continue
            i_idx = cur_list[0]
            p_idx = prev_list[0]
            if check_pref_conflict:
                i_ep = item_meta[i_idx]["eff_pref"]
                p_ep = prev_meta[p_idx]["eff_pref"]
                if i_ep is not None and p_ep is not None and i_ep != p_ep:
                    continue
            matched[i_idx] = prev_meta[p_idx]["raw"]
            used_items.add(i_idx)
            used_prev.add(p_idx)

    # Level 1: MOE domestic case number
    _run_level("moe", check_pref_conflict=True)
    # Level 2: Prefectural case number (pref_no or moe_pref_case_no)
    _run_level("eff_pref", check_pref_conflict=False)

    return matched


def _record_warning(warnings: list[str], message: str) -> None:
    if message not in warnings:
        warnings.append(message)
        logger.warning("%s", message)


def merge_sources(
    pref_data: dict[str, Any],
    moe_data: dict[str, Any],
    prev_cases: list[dict[str, Any]],
    manual_overrides: dict[str, Any],
    warnings_out: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Reconcile Iwate Prefecture table and MOE PDF rows strictly 1-to-1 without guessing."""
    warnings: list[str] = warnings_out if warnings_out is not None else []
    pref_rows = list(pref_data.get("rows", []))
    moe_rows = list(moe_data.get("iwate_rows", []))

    matched_pref_indices: set[int] = set()
    moe_to_pref: dict[int, int] = {}

    def _run_source_pass(moe_key_fn: Any, pref_key_fn: Any, check_conflict: bool = True) -> None:
        m_groups: dict[Any, list[int]] = {}
        p_groups: dict[Any, list[int]] = {}
        for m_idx, m_row in enumerate(moe_rows):
            if m_idx in moe_to_pref:
                continue
            k = moe_key_fn(m_row)
            if k is not None:
                m_groups.setdefault(k, []).append(m_idx)
        for p_idx, p_row in enumerate(pref_rows):
            if p_idx in matched_pref_indices:
                continue
            k = pref_key_fn(p_row)
            if k is not None:
                p_groups.setdefault(k, []).append(p_idx)

        for k, m_list in m_groups.items():
            p_list = p_groups.get(k)
            if not p_list:
                continue
            # Build compatibility edges (excluding conflicting explicit pref_no)
            m_compat: dict[int, list[int]] = {mi: [] for mi in m_list}
            p_compat: dict[int, list[int]] = {pi: [] for pi in p_list}
            for mi in m_list:
                for pi in p_list:
                    if check_conflict and _has_conflicting_pref_no(moe_rows[mi], pref_rows[pi]):
                        continue
                    m_compat[mi].append(pi)
                    p_compat[pi].append(mi)

            # Pair ONLY strictly unique 1-to-1 compatible nodes (deg(m)==1 and deg(p)==1)
            for mi, compat_ps in m_compat.items():
                if len(compat_ps) == 1:
                    pi = compat_ps[0]
                    if len(p_compat[pi]) == 1 and mi not in moe_to_pref and pi not in matched_pref_indices:
                        moe_to_pref[mi] = pi
                        matched_pref_indices.add(pi)

    # Pass 1a: moe_pref_case_no == pref_no AND same municipality_code (strict 1-to-1 only)
    _run_source_pass(
        lambda r: (_parse_case_no_int(r.get("moe_pref_case_no")), r["municipality_code"])
        if _parse_case_no_int(r.get("moe_pref_case_no")) is not None
        else None,
        lambda r: (_parse_case_no_int(r.get("pref_no")), r["municipality_code"])
        if _parse_case_no_int(r.get("pref_no")) is not None
        else None,
        check_conflict=False,
    )

    # Pass 1b: moe_pref_case_no == pref_no AND same (collection_date, species) (strict 1-to-1 only)
    _run_source_pass(
        lambda r: (
            _parse_case_no_int(r.get("moe_pref_case_no")),
            r["collection_date"],
            normalize_compact(r["species"]),
        )
        if _parse_case_no_int(r.get("moe_pref_case_no")) is not None
        else None,
        lambda r: (
            _parse_case_no_int(r.get("pref_no")),
            r["collection_date"],
            normalize_compact(r["species"]),
        )
        if _parse_case_no_int(r.get("pref_no")) is not None
        else None,
        check_conflict=False,
    )

    # Pass 2a: Bipartite compatibility matching for unmatched rows (Issue J)
    # Two rows are compatible if they share (municipality_code, collection_date, species),
    # have no conflicting pref_no, and agree on positive_count / zone_designated whenever BOTH are non-empty
    # (blank values are treated as compatible so blank candidates are NEVER excluded).
    # Only isolated 1-to-1 edges (deg(m)==1 and deg(p)==1) are paired.
    unmatched_m_indices = [m_idx for m_idx in range(len(moe_rows)) if m_idx not in moe_to_pref]
    unmatched_p_indices = [p_idx for p_idx in range(len(pref_rows)) if p_idx not in matched_pref_indices]
    m_compat_2a: dict[int, list[int]] = {mi: [] for mi in unmatched_m_indices}
    p_compat_2a: dict[int, list[int]] = {pi: [] for pi in unmatched_p_indices}
    for mi in unmatched_m_indices:
        for pi in unmatched_p_indices:
            if _rows_compatible_unnumbered(moe_rows[mi], pref_rows[pi]):
                m_compat_2a[mi].append(pi)
                p_compat_2a[pi].append(mi)

    for mi, compat_ps in m_compat_2a.items():
        if len(compat_ps) == 1:
            pi = compat_ps[0]
            if len(p_compat_2a[pi]) == 1 and mi not in moe_to_pref and pi not in matched_pref_indices:
                moe_to_pref[mi] = pi
                matched_pref_indices.add(pi)

    # Detect & report ANY remaining unmatched (Pref, MOE) rows sharing (municipality_code, collection_date, species)
    # without conflicting explicit prefectural numbers — regardless of count, zone_designated, or status/lift differences (Issues U, X).
    unmatched_m_by_triple: dict[tuple[str, str, str], list[int]] = {}
    unmatched_p_by_triple: dict[tuple[str, str, str], list[int]] = {}
    for m_idx, m_row in enumerate(moe_rows):
        if m_idx not in moe_to_pref:
            tk = (m_row["municipality_code"], m_row["collection_date"], normalize_compact(m_row["species"]))
            unmatched_m_by_triple.setdefault(tk, []).append(m_idx)
    for p_idx, p_row in enumerate(pref_rows):
        if p_idx not in matched_pref_indices:
            tk = (p_row["municipality_code"], p_row["collection_date"], normalize_compact(p_row["species"]))
            unmatched_p_by_triple.setdefault(tk, []).append(p_idx)

    def _fmt_moe_row_label(m_row: dict[str, Any]) -> str:
        if m_row.get("moe_case_no") is not None:
            return f"環境省公表行（国内{m_row['moe_case_no']}例目）"
        if m_row.get("moe_pref_case_no") is not None:
            return f"環境省公表行（県内{m_row['moe_pref_case_no']}例目）"
        return "環境省公表行（未採番）"

    for tk in sorted(set(unmatched_m_by_triple) & set(unmatched_p_by_triple)):
        m_list = unmatched_m_by_triple[tk]
        p_list = unmatched_p_by_triple[tk]
        cand_m = [mi for mi in m_list if any(not _has_conflicting_pref_no(moe_rows[mi], pref_rows[pi]) for pi in p_list)]
        cand_p = [pi for pi in p_list if any(not _has_conflicting_pref_no(moe_rows[mi], pref_rows[pi]) for mi in m_list)]
        if cand_m and cand_p:
            sample_m = moe_rows[cand_m[0]]
            reasons: list[str] = []
            has_count_diff = False
            has_des_diff = False
            has_status_diff = False
            for mi in cand_m:
                mr = moe_rows[mi]
                m_st = classify_status(mr, None)
                m_lift = mr.get("zone_lifted_status") == "解除"
                m_cnt = mr.get("positive_count")
                m_des = mr.get("zone_designated") or ""
                for pi in cand_p:
                    pr = pref_rows[pi]
                    if _has_conflicting_pref_no(mr, pr):
                        continue
                    p_st = classify_status(None, pr)
                    p_cnt = pr.get("positive_count")
                    p_des = pr.get("zone_designated") or ""
                    if m_cnt is not None and p_cnt is not None and m_cnt != p_cnt:
                        has_count_diff = True
                    if m_des and p_des and m_des != p_des:
                        has_des_diff = True
                    if (m_st == STATUS_NEGATIVE or m_lift) and p_st != STATUS_NEGATIVE:
                        has_status_diff = True
            if has_count_diff:
                reasons.append("羽数不一致")
            if has_des_diff:
                reasons.append("指定日不一致")
            if has_status_diff:
                reasons.append("状態・解除状況の不一致")
            if len(cand_m) > 1 or len(cand_p) > 1:
                reasons.append("複数候補あり")
            if not reasons:
                reasons.append("一意に突合不能")

            pref_desc = "・".join(
                f"県No.{pref_rows[pi]['pref_no']}" if pref_rows[pi].get("pref_no") else "県公表行"
                for pi in cand_p
            )
            moe_desc = "・".join(_fmt_moe_row_label(moe_rows[mi]) for mi in cand_m)
            _record_warning(
                warnings,
                f"要確認: 同一事例の可能性あり（{sample_m['municipality']} / {sample_m['collection_date']} / {sample_m['species']}: "
                f"{pref_desc} と {moe_desc}、{'・'.join(reasons)}のため自動突合を保留しました）",
            )

    pairs: list[tuple[dict[str, Any] | None, dict[str, Any] | None]] = []
    for m_idx, m_row in enumerate(moe_rows):
        p_idx = moe_to_pref.get(m_idx)
        pairs.append((m_row, pref_rows[p_idx] if p_idx is not None else None))

    for p_idx, p_row in enumerate(pref_rows):
        if p_idx not in matched_pref_indices:
            pairs.append((None, p_row))

    # Pre-extract core & detail attributes for global 1-to-1 previous-case matching & stable key assignment
    pair_items: list[dict[str, Any]] = []
    for m_row, p_row in pairs:
        if m_row and p_row:
            source_presence = "both"
        elif m_row:
            source_presence = "moe"
        else:
            source_presence = "pref"

        core = m_row or p_row
        assert core is not None
        positive_count = (
            m_row["positive_count"]
            if (m_row and m_row["positive_count"] is not None)
            else (p_row["positive_count"] if p_row else None)
        )
        positive_count_raw = (
            m_row["positive_count_raw"]
            if (m_row and m_row["positive_count_raw"])
            else (p_row["positive_count_raw"] if p_row else "")
        )
        rapid_test_result = (
            m_row["rapid_test_result"]
            if (m_row and m_row["rapid_test_result"])
            else (p_row["rapid_test_result"] if p_row else "")
        )
        rapid_test_date = m_row["rapid_test_date"] if m_row else ""
        rapid_test_date_raw = m_row["rapid_test_date_raw"] if m_row else ""
        zone_designated = (
            m_row["zone_designated"]
            if (m_row and m_row["zone_designated"])
            else (p_row["zone_designated"] if p_row else "")
        )
        zone_designated_display = (
            format_month_day(zone_designated)
            if zone_designated
            else (
                (m_row["zone_designated_raw"] if m_row else "")
                or (p_row["zone_designated_raw"] if p_row else "")
            )
        )
        if m_row and (m_row["zone_lifted_date"] or m_row["zone_lifted_raw"]):
            zone_lifted_date = m_row["zone_lifted_date"]
            zone_lifted_status = m_row["zone_lifted_status"]
            zone_lifted_display = m_row["zone_lifted_display"]
            zone_lifted_raw = m_row["zone_lifted_raw"]
        elif p_row and (p_row["zone_lifted_date"] or p_row["zone_lifted_raw"]):
            zone_lifted_date = p_row["zone_lifted_date"]
            zone_lifted_status = p_row["zone_lifted_status"]
            zone_lifted_display = p_row["zone_lifted_display"]
            zone_lifted_raw = p_row["zone_lifted_raw"]
        else:
            zone_lifted_date = ""
            zone_lifted_status = ""
            zone_lifted_display = ""
            zone_lifted_raw = ""

        pair_items.append(
            {
                "m_row": m_row,
                "p_row": p_row,
                "source_presence": source_presence,
                "municipality": core["municipality"],
                "municipality_code": core["municipality_code"],
                "collection_date": core["collection_date"],
                "species": core["species"],
                "sample_type": m_row["sample_type"] if m_row else "",
                "moe_case_no": m_row["moe_case_no"] if m_row else None,
                "moe_case_no_raw": m_row["moe_case_no_raw"] if m_row else "",
                "moe_pref_case_no": m_row["moe_pref_case_no"] if m_row else None,
                "moe_pref_case_no_raw": m_row["moe_pref_case_no_raw"] if m_row else "",
                "pref_no": p_row["pref_no"] if p_row else "",
                "positive_count": positive_count,
                "positive_count_raw": positive_count_raw,
                "rapid_test_result": rapid_test_result,
                "rapid_test_date": rapid_test_date,
                "rapid_test_date_raw": rapid_test_date_raw,
                "zone_designated": zone_designated,
                "zone_designated_display": zone_designated_display,
                "zone_lifted_date": zone_lifted_date,
                "zone_lifted_status": zone_lifted_status,
                "zone_lifted_display": zone_lifted_display,
                "zone_lifted_raw": zone_lifted_raw,
            }
        )

    # Cross-run matching by official published numbers ONLY (used solely for numbered negative pref_removed history)
    prev_matches = _match_previous_by_official_no(pair_items, prev_cases)

    # Build unified records (keys and manual overrides are assigned statelessly below)
    records: list[dict[str, Any]] = []

    pref_url = pref_data.get("source_url") or IWATE_PREF_URL
    moe_pdf_url = moe_data.get("source_pdf_url") or ""

    for idx, it in enumerate(pair_items):
        m_row = it["m_row"]
        p_row = it["p_row"]
        source_presence = it["source_presence"]
        municipality = it["municipality"]
        municipality_code = it["municipality_code"]
        collection_date = it["collection_date"]
        species = it["species"]
        moe_case_no = it["moe_case_no"]
        moe_case_no_raw = it["moe_case_no_raw"]
        moe_pref_case_no = it["moe_pref_case_no"]
        moe_pref_case_no_raw = it["moe_pref_case_no_raw"]
        pref_no = it["pref_no"]
        positive_count = it["positive_count"]
        positive_count_raw = it["positive_count_raw"]
        rapid_test_result = it["rapid_test_result"]

        prev_match = prev_matches.get(idx)
        status = classify_status(m_row, p_row)

        if p_row is not None:
            pref_listed = True
            pref_removed = False
        else:
            pref_listed = False
            pref_removed = False
            has_moe_official_no = (moe_case_no is not None) or (moe_pref_case_no is not None)
            if (
                status == STATUS_NEGATIVE
                and has_moe_official_no
                and prev_match is not None
                and (prev_match.get("pref_listed") or prev_match.get("pref_removed"))
                and prev_match.get("pref_no")
            ):
                pref_removed = True
                pref_no = str(prev_match["pref_no"])

        # Test & zone summary fields (source-faithful; empty stays empty)
        ha_subtype = m_row["ha_subtype"] if m_row else ""
        gene_pathogenicity = m_row["gene_pathogenicity"] if m_row else ""
        gene_test_date = m_row["gene_test_date"] if m_row else ""
        gene_test_date_raw = m_row["gene_test_date_raw"] if m_row else ""
        final_result = m_row["final_result"] if m_row else ""

        discrepancies = _compute_discrepancies(p_row, m_row)

        records.append(
            {
                "key": "",
                "status": status,
                "status_label": STATUS_LABELS[status],
                "collection_date": collection_date,
                "collection_date_display": format_month_day(collection_date),
                "municipality": municipality,
                "municipality_code": municipality_code,
                "species": species,
                "sample_type": it["sample_type"],
                "is_non_bird_sample": is_non_bird_sample_type(it["sample_type"]),
                "is_rare_species": m_row["is_rare_species"] if m_row else None,
                "rare_species_raw": m_row["rare_species_raw"] if m_row else "",
                "positive_count": positive_count,
                "positive_count_raw": positive_count_raw,
                "moe_case_no": moe_case_no,
                "moe_case_no_raw": moe_case_no_raw,
                "moe_pref_case_no": moe_pref_case_no,
                "moe_pref_case_no_raw": moe_pref_case_no_raw,
                "pref_no": pref_no,
                "pref_listed": pref_listed,
                "pref_removed": pref_removed,
                "source_presence": source_presence,
                "rapid_test_result": rapid_test_result,
                "rapid_test_date": it["rapid_test_date"],
                "rapid_test_date_raw": it["rapid_test_date_raw"],
                "ha_subtype": ha_subtype,
                "gene_pathogenicity": gene_pathogenicity,
                "gene_test_date": gene_test_date,
                "gene_test_date_raw": gene_test_date_raw,
                "final_result": final_result,
                "zone_designated": it["zone_designated"],
                "zone_designated_display": it["zone_designated_display"],
                "zone_lifted_date": it["zone_lifted_date"],
                "zone_lifted_status": it["zone_lifted_status"],
                "zone_lifted_display": it["zone_lifted_display"],
                "zone_lifted_raw": it["zone_lifted_raw"],
                "pref_raw": p_row,
                "moe_raw": m_row,
                "discrepancies": discrepancies,
                "source_urls": {
                    "pref": pref_url,
                    "moe_index": MOE_INDEX_URL,
                    "moe_pdf": moe_pdf_url,
                },
                "manual": None,
            }
        )

    # Sort deterministically before assigning display keys so suffix numbering is input-order independent
    def _sort_key_pre(rec: dict[str, Any]) -> tuple[Any, ...]:
        pno_int = _parse_case_no_int(rec["pref_no"])
        mno_int = rec["moe_case_no"]
        mpno_int = _parse_case_no_int(rec["moe_pref_case_no"])
        pos_cnt = rec["positive_count"] if rec["positive_count"] is not None else 999999
        return (
            rec["collection_date"],
            rec["municipality_code"],
            pno_int if pno_int is not None else 99999,
            mno_int if mno_int is not None else 99999,
            mpno_int if mpno_int is not None else 99999,
            rec["species"],
            pos_cnt,
            rec["sample_type"],
            rec["source_presence"],
            rec["rapid_test_result"],
            rec["zone_designated"],
            rec["zone_lifted_raw"],
            rec["rapid_test_date_raw"],
        )

    records.sort(key=_sort_key_pre)

    # Detect duplicate MOE domestic case numbers regardless of manual_overrides (Issue K)
    moe_no_counts: dict[int, int] = {}
    for rec in records:
        if rec["moe_case_no"] is not None:
            moe_no_counts[rec["moe_case_no"]] = moe_no_counts.get(rec["moe_case_no"], 0) + 1
    for mno, cnt in sorted(moe_no_counts.items()):
        if cnt >= 2:
            _record_warning(
                warnings,
                f"要確認: 環境省公表の国内{mno}例目（moe:{mno}）が複数件（{cnt}件）重複しています。"
                f"公表資料の誤記の可能性があるため確認してください。",
            )

    # Assign strictly unique display/DOM keys (Issues H, I, K):
    # - Confirmed: 'moe:<n>' (duplicates -> 'moe:<n>#dup2', 'moe:<n>#dup3', ...)
    # - Unconfirmed with pref_no: 'pref:<pref_no>' (duplicates -> 'pref:<pref_no>#dup2', ...)
    # - Unconfirmed MOE-only: 'case:<muni>:<date>:<species>' (duplicates -> '#2', '#3', ...)
    used_keys: set[str] = set()
    moe_seen: dict[int, int] = {}
    pref_seen: dict[str, int] = {}
    attr_seen: dict[str, int] = {}
    for rec in records:
        if rec["moe_case_no"] is not None:
            mno = rec["moe_case_no"]
            n = moe_seen.get(mno, 0) + 1
            moe_seen[mno] = n
            cand = f"moe:{mno}" if n == 1 else f"moe:{mno}#dup{n}"
        elif rec["pref_no"]:
            pno = rec["pref_no"]
            n = pref_seen.get(pno, 0) + 1
            pref_seen[pno] = n
            cand = f"pref:{pno}" if n == 1 else f"pref:{pno}#dup{n}"
        else:
            base = (
                f"case:{rec['municipality_code']}:{rec['collection_date']}:"
                f"{normalize_compact(rec['species'])}"
            )
            n = attr_seen.get(base, 0) + 1
            attr_seen[base] = n
            cand = base if n == 1 else f"{base}#{n}"
        if cand in used_keys:
            extra = 2
            while f"{cand}#{extra}" in used_keys:
                extra += 1
            cand = f"{cand}#{extra}"
        used_keys.add(cand)
        rec["key"] = cand

    # Stateless manual override evaluation (Issues H, I, K):
    # Every entry in manual_overrides.json is evaluated independently against current records.
    # Official permanent keys: 'moe:<domestic_no>' (prio 1), 'pref:<pref_no>' (prio 2).
    # Attribute keys: applied ONLY when matching exactly 1 current record (prio 3).
    # Any entry matching 0 or 2+ records is NEVER applied and ALWAYS emits a '要確認' warning on every run.
    cases_map = manual_overrides.get("cases", {})
    record_candidates: dict[int, list[tuple[int, str, dict[str, Any]]]] = {}
    for k, entry in cases_map.items():
        if not isinstance(entry, dict):
            continue
        prio, matching_r = _match_manual_key_records(k, records)
        if len(matching_r) == 0:
            _record_warning(
                warnings,
                f"要確認: 手動注記キー {k} は今回のデータに該当する事例がないため適用しませんでした。"
                f"番号が公表されたら moe:<国内例目> または pref:<県No.> キーに書き換えてください。",
            )
        elif len(matching_r) >= 2:
            _record_warning(
                warnings,
                f"要確認: 手動注記キー {k} は今回のデータで複数事例（{len(matching_r)}件）に該当するため適用しませんでした。"
                f"番号が公表されたら moe:<国内例目> または pref:<県No.> キーに書き換えてください。",
            )
        else:
            record_candidates.setdefault(matching_r[0], []).append((prio, k, entry))

    for r_idx, cands in sorted(record_candidates.items()):
        cands.sort(key=lambda x: (x[0], x[1]))
        _, win_k, win_entry = cands[0]
        records[r_idx]["manual"] = _build_manual_override_obj(win_k, win_entry)
        for _, unused_k, _ in cands[1:]:
            _record_warning(
                warnings,
                f"要確認: 手動注記キー {unused_k} は同一事例（{records[r_idx]['key']}）により優先度の高いキー {win_k} が適用されたため使用しませんでした。"
                f"不要な重複キーを整理してください。",
            )

    def _sort_key(rec: dict[str, Any]) -> tuple[Any, ...]:
        pno_int = int(rec["pref_no"]) if rec["pref_no"].isdigit() else 99999
        mno_int = rec["moe_case_no"] if rec["moe_case_no"] is not None else 99999
        return (
            rec["collection_date"],
            rec["municipality_code"],
            pno_int,
            mno_int,
            rec["species"],
            rec["key"],
        )

    records.sort(key=_sort_key)
    return records


def validate_against_previous(
    new_cases: list[dict[str, Any]], prev_cases: list[dict[str, Any]]
) -> None:
    """Fail-safe check using ONLY:
      (a) Official published number presence (MOE domestic/pref no & Pref no)
      (b) Per-source, per-(municipality_code, collection_date, species) unnumbered row counts
          (allowing unnumbered -> newly numbered promotions).
    """
    if not prev_cases:
        return

    def _has_moe_row(c: dict[str, Any]) -> bool:
        return (c.get("moe_raw") is not None) or (c.get("source_presence") in ("both", "moe"))

    def _has_pref_row(c: dict[str, Any]) -> bool:
        return (c.get("pref_raw") is not None) or (c.get("source_presence") in ("both", "pref"))

    def _row_triple(c: dict[str, Any], raw_key: str) -> tuple[str, str, str]:
        raw = c.get(raw_key)
        src = raw if isinstance(raw, dict) else c
        return (
            str(src.get("municipality_code") or ""),
            str(src.get("collection_date") or ""),
            normalize_compact(src.get("species")),
        )

    def _pref_no_key(val: Any) -> int | str | None:
        s = normalize_compact(val)
        if not s:
            return None
        n = _parse_case_no_int(s)
        return n if n is not None else s

    prev_moe_cases = [c for c in prev_cases if _has_moe_row(c)]
    new_moe_cases = [c for c in new_cases if _has_moe_row(c)]
    prev_pref_cases = [c for c in prev_cases if _has_pref_row(c)]
    new_pref_cases = [c for c in new_cases if _has_pref_row(c)]

    new_moe_nos: set[int] = set()
    new_moe_no_counts: dict[int, int] = {}
    new_moe_pref_nos: set[int] = set()
    new_moe_by_mno: dict[int, list[int]] = {}
    new_moe_by_mpref: dict[int, list[int]] = {}
    for ni, c in enumerate(new_moe_cases):
        mno = _parse_case_no_int(c.get("moe_case_no"))
        if mno is not None:
            new_moe_nos.add(mno)
            new_moe_no_counts[mno] = new_moe_no_counts.get(mno, 0) + 1
            new_moe_by_mno.setdefault(mno, []).append(ni)
        mpno = _parse_case_no_int(c.get("moe_pref_case_no"))
        if mpno is not None:
            new_moe_pref_nos.add(mpno)
            new_moe_by_mpref.setdefault(mpno, []).append(ni)

    new_pref_nos = {
        k for c in new_pref_cases if (k := _pref_no_key(c.get("pref_no"))) is not None
    }

    def _is_neg_or_lifted(c: dict[str, Any]) -> bool:
        return (
            c.get("status") == STATUS_NEGATIVE
            or c.get("zone_lifted_status") == "解除"
        )

    def _is_moe_only_neg_or_lifted(ni: int) -> bool:
        nc = new_moe_cases[ni]
        return nc.get("source_presence") == "moe" and _is_neg_or_lifted(nc)

    def _extract_zone_designated(c: dict[str, Any], raw_key: str) -> str:
        raw = c.get(raw_key)
        if isinstance(raw, dict) and raw.get("zone_designated"):
            return str(raw["zone_designated"])
        return str(c.get("zone_designated") or "")

    def _extract_sample_type(c: dict[str, Any], raw_key: str) -> str:
        raw = c.get(raw_key)
        if isinstance(raw, dict) and raw.get("sample_type"):
            return normalize_compact(raw["sample_type"])
        return normalize_compact(c.get("sample_type") or "")

    def _explainer_attrs_compatible(
        prev_case: dict[str, Any], new_case: dict[str, Any], prev_raw_key: str
    ) -> bool:
        p_des = _extract_zone_designated(prev_case, prev_raw_key)
        n_des = _extract_zone_designated(new_case, "moe_raw")
        if p_des and n_des and p_des != n_des:
            return False
        p_st = _extract_sample_type(prev_case, prev_raw_key)
        n_st = _extract_sample_type(new_case, "moe_raw")
        if p_st and n_st and p_st != n_st:
            return False
        return True

    # Reserve pre-existing unnumbered negative/lifted MOE rows so they can NEVER be reused
    # to explain a different vanished numbered case (Issue V).
    reserved_existing_neg_lifted_indices: set[int] = set()
    prev_existing_neg_lifted_unnum = [
        pc
        for pc in prev_moe_cases
        if _parse_case_no_int(pc.get("moe_case_no")) is None
        and _parse_case_no_int(pc.get("moe_pref_case_no")) is None
        and _is_neg_or_lifted(pc)
    ]
    # Pass 1: exact (triple, zone_designated, sample_type) match
    unmatched_prev_neg: list[dict[str, Any]] = []
    for pc in prev_existing_neg_lifted_unnum:
        p_triple = _row_triple(pc, "moe_raw")
        p_des = _extract_zone_designated(pc, "moe_raw")
        p_st = _extract_sample_type(pc, "moe_raw")
        matched_ni: int | None = None
        for ni, nc in enumerate(new_moe_cases):
            if ni in reserved_existing_neg_lifted_indices:
                continue
            if (
                _parse_case_no_int(nc.get("moe_case_no")) is not None
                or _parse_case_no_int(nc.get("moe_pref_case_no")) is not None
            ):
                continue
            if not _is_neg_or_lifted(nc):
                continue
            if (
                _row_triple(nc, "moe_raw") == p_triple
                and _extract_zone_designated(nc, "moe_raw") == p_des
                and _extract_sample_type(nc, "moe_raw") == p_st
            ):
                matched_ni = ni
                break
        if matched_ni is not None:
            reserved_existing_neg_lifted_indices.add(matched_ni)
        else:
            unmatched_prev_neg.append(pc)
    # Pass 2: fallback same-triple match for any remaining pre-existing neg/lifted unnumbered row
    for pc in unmatched_prev_neg:
        p_triple = _row_triple(pc, "moe_raw")
        for ni, nc in enumerate(new_moe_cases):
            if ni in reserved_existing_neg_lifted_indices:
                continue
            if (
                _parse_case_no_int(nc.get("moe_case_no")) is not None
                or _parse_case_no_int(nc.get("moe_pref_case_no")) is not None
            ):
                continue
            if not _is_neg_or_lifted(nc):
                continue
            if _row_triple(nc, "moe_raw") == p_triple:
                reserved_existing_neg_lifted_indices.add(ni)
                break

    # Track 1-row = 1-vanished-case consumption of negative/lifted MOE explainer rows (Issues P, Q, T, V)
    used_explainer_indices: set[int] = set()
    # Unnumbered MOE rows consumed to explain vanished NUMBERED MOE cases cannot also count toward
    # preserving previous unnumbered MOE row counts (Issue V: strict 1-row-1-role).
    used_for_numbered_moe_indices: set[int] = set()

    # (a) Independently verify every previously published official number per previous case:
    #     moe_case_no (domestic), moe_pref_case_no (MOE prefectural), and pref_no (Pref table).
    #     A single unmatched MOE-only negative/lifted row may explain at most ONE vanished previous case
    #     (covering that same case's domestic, MOE-pref, and pref numbers together, but never another case).
    for pc in prev_cases:
        has_moe = _has_moe_row(pc)
        has_pref = _has_pref_row(pc)
        p_moe = _parse_case_no_int(pc.get("moe_case_no")) if has_moe else None
        p_mpref = _parse_case_no_int(pc.get("moe_pref_case_no")) if has_moe else None
        p_pno_key = _pref_no_key(pc.get("pref_no")) if has_pref else None
        p_pno_int = p_pno_key if isinstance(p_pno_key, int) else None
        prev_was_numbered_moe = (p_moe is not None) or (p_mpref is not None)

        assigned_explainer: int | None = None

        def _claim_unnumbered_explainer(triple: tuple[str, str, str], prev_raw_key: str) -> int | None:
            nonlocal assigned_explainer
            if assigned_explainer is not None:
                nc = new_moe_cases[assigned_explainer]
                if (
                    assigned_explainer not in reserved_existing_neg_lifted_indices
                    and _is_moe_only_neg_or_lifted(assigned_explainer)
                    and _parse_case_no_int(nc.get("moe_case_no")) is None
                    and _parse_case_no_int(nc.get("moe_pref_case_no")) is None
                    and _row_triple(nc, "moe_raw") == triple
                    and _explainer_attrs_compatible(pc, nc, prev_raw_key)
                ):
                    if prev_was_numbered_moe:
                        used_for_numbered_moe_indices.add(assigned_explainer)
                    return assigned_explainer
            for ni, nc in enumerate(new_moe_cases):
                if ni in used_explainer_indices or ni in reserved_existing_neg_lifted_indices:
                    continue
                if not _is_moe_only_neg_or_lifted(ni):
                    continue
                if (
                    _parse_case_no_int(nc.get("moe_case_no")) is not None
                    or _parse_case_no_int(nc.get("moe_pref_case_no")) is not None
                ):
                    continue
                if _row_triple(nc, "moe_raw") == triple and _explainer_attrs_compatible(pc, nc, prev_raw_key):
                    assigned_explainer = ni
                    used_explainer_indices.add(ni)
                    if prev_was_numbered_moe:
                        used_for_numbered_moe_indices.add(ni)
                    return ni
            return None

        # (a-1a) Previously published MOE domestic case number (moe_case_no) — independent check (Issue T)
        if p_moe is not None and p_moe not in new_moe_nos:
            explained_moe = False
            # (O) Duplicate domestic number typo correction on the same moe_pref_case_no
            if p_mpref is not None:
                for ni in new_moe_by_mpref.get(p_mpref, []):
                    nc_mno = _parse_case_no_int(new_moe_cases[ni].get("moe_case_no"))
                    if (
                        nc_mno is not None
                        and nc_mno != p_moe
                        and new_moe_no_counts.get(nc_mno, 0) >= 2
                    ):
                        explained_moe = True
                        break
            # (P) Same moe_pref_case_no turned negative or lifted
            if not explained_moe and p_mpref is not None:
                for ni in new_moe_by_mpref.get(p_mpref, []):
                    if (ni not in used_explainer_indices or ni == assigned_explainer) and _is_neg_or_lifted(
                        new_moe_cases[ni]
                    ):
                        assigned_explainer = ni
                        used_explainer_indices.add(ni)
                        explained_moe = True
                        break
            # (P, V) Newly negative/lifted unmatched, unused unnumbered MOE row with compatible attributes
            if not explained_moe:
                if _claim_unnumbered_explainer(_row_triple(pc, "moe_raw"), "moe_raw") is not None:
                    explained_moe = True
            if not explained_moe:
                raise ValueError(
                    f"既出の環境省公表番号（国内{p_moe}例目 {pc.get('municipality')} {pc.get('species')}）が新データの環境省公表行から消失しました"
                )

        # (a-1b) Previously published MOE prefectural case number (moe_pref_case_no) — independent check (Issue T)
        if p_mpref is not None and p_mpref not in new_moe_pref_nos:
            explained_mpref = False
            if p_moe is not None:
                for ni in new_moe_by_mno.get(p_moe, []):
                    if (ni not in used_explainer_indices or ni == assigned_explainer) and _is_neg_or_lifted(
                        new_moe_cases[ni]
                    ):
                        assigned_explainer = ni
                        used_explainer_indices.add(ni)
                        explained_mpref = True
                        break
            if not explained_mpref:
                if _claim_unnumbered_explainer(_row_triple(pc, "moe_raw"), "moe_raw") is not None:
                    explained_mpref = True
            if not explained_mpref:
                raise ValueError(
                    f"既出の環境省公表番号（県内{p_mpref}例目 {pc.get('municipality')} {pc.get('species')}）が新データの環境省公表行から消失しました"
                )

        # (a-2) Previously published Pref number (pref_no) must still exist in current Pref rows,
        #       UNLESS explained by an unmatched ('source_presence == "moe"') negative/lifted MOE row
        #       consumed strictly 1-to-1 for this previous case (Issues P, Q, V).
        if p_pno_key is not None and p_pno_key not in new_pref_nos:
            explained_pref = False
            if assigned_explainer is not None and _is_moe_only_neg_or_lifted(assigned_explainer):
                explained_pref = True
            if not explained_pref:
                for ni, nc in enumerate(new_moe_cases):
                    if ni in used_explainer_indices:
                        continue
                    if not _is_moe_only_neg_or_lifted(ni):
                        continue
                    nc_mno = _parse_case_no_int(nc.get("moe_case_no"))
                    nc_mpno = _parse_case_no_int(nc.get("moe_pref_case_no"))
                    if (
                        (p_pno_int is not None and nc_mpno == p_pno_int)
                        or (p_mpref is not None and nc_mpno == p_mpref)
                        or (p_moe is not None and nc_mno == p_moe)
                    ):
                        assigned_explainer = ni
                        used_explainer_indices.add(ni)
                        explained_pref = True
                        break
            if not explained_pref and p_moe is None and p_mpref is None:
                if _claim_unnumbered_explainer(_row_triple(pc, "pref_raw"), "pref_raw") is not None:
                    explained_pref = True
            if not explained_pref:
                raise ValueError(
                    f"既出の県公表事例（No.{pc.get('pref_no')} {pc.get('municipality')} {pc.get('collection_date')} {pc.get('species')}）が陰性化していないのに県公表データから消失しました"
                )

    # (b-1) Unnumbered MOE rows: count per (municipality_code, collection_date, species),
    #       crediting newly numbered MOE rows in the same triple as promotions (Issue R),
    #       and EXCLUDING unnumbered rows already consumed to explain vanished numbered MOE cases (Issue V).
    prev_moe_nos = {
        n for c in prev_moe_cases if (n := _parse_case_no_int(c.get("moe_case_no"))) is not None
    }
    prev_moe_pref_nos = {
        n
        for c in prev_moe_cases
        if (n := _parse_case_no_int(c.get("moe_pref_case_no"))) is not None
    }

    prev_moe_unnum: dict[tuple[str, str, str], int] = {}
    for pc in prev_moe_cases:
        if (
            _parse_case_no_int(pc.get("moe_case_no")) is None
            and _parse_case_no_int(pc.get("moe_pref_case_no")) is None
        ):
            tk = _row_triple(pc, "moe_raw")
            prev_moe_unnum[tk] = prev_moe_unnum.get(tk, 0) + 1

    cur_moe_unnum: dict[tuple[str, str, str], int] = {}
    moe_promoted: dict[tuple[str, str, str], int] = {}
    for ni, nc in enumerate(new_moe_cases):
        n_moe = _parse_case_no_int(nc.get("moe_case_no"))
        n_mpref = _parse_case_no_int(nc.get("moe_pref_case_no"))
        tk = _row_triple(nc, "moe_raw")
        if n_moe is None and n_mpref is None:
            if ni in used_for_numbered_moe_indices:
                continue
            cur_moe_unnum[tk] = cur_moe_unnum.get(tk, 0) + 1
        else:
            is_newly_numbered = (n_moe is not None and n_moe not in prev_moe_nos) or (
                n_mpref is not None and n_mpref not in prev_moe_pref_nos
            )
            if is_newly_numbered:
                moe_promoted[tk] = moe_promoted.get(tk, 0) + 1

    for tk, prev_cnt in prev_moe_unnum.items():
        cur_cnt = cur_moe_unnum.get(tk, 0)
        prom_cnt = moe_promoted.get(tk, 0)
        if cur_cnt + prom_cnt < prev_cnt:
            muni_name = IWATE_MUNICIPALITIES.get(tk[0], tk[0])
            raise ValueError(
                f"環境省公表の無番号行が欠損しました（{muni_name} {tk[1]} {tk[2]}: 前回{prev_cnt}件 -> 今回{cur_cnt}件・新規採番{prom_cnt}件）"
            )

    # (b-2) Unnumbered Pref rows (if any): count per (municipality_code, collection_date, species),
    #       crediting newly numbered Pref rows in the same triple as promotions.
    prev_pref_nos = {
        k for c in prev_pref_cases if (k := _pref_no_key(c.get("pref_no"))) is not None
    }
    prev_pref_unnum: dict[tuple[str, str, str], int] = {}
    for pc in prev_pref_cases:
        if _pref_no_key(pc.get("pref_no")) is None:
            tk = _row_triple(pc, "pref_raw")
            prev_pref_unnum[tk] = prev_pref_unnum.get(tk, 0) + 1

    if prev_pref_unnum:
        cur_pref_unnum: dict[tuple[str, str, str], int] = {}
        pref_promoted: dict[tuple[str, str, str], int] = {}
        for nc in new_pref_cases:
            k = _pref_no_key(nc.get("pref_no"))
            tk = _row_triple(nc, "pref_raw")
            if k is None:
                cur_pref_unnum[tk] = cur_pref_unnum.get(tk, 0) + 1
            elif k not in prev_pref_nos:
                pref_promoted[tk] = pref_promoted.get(tk, 0) + 1

        for tk, prev_cnt in prev_pref_unnum.items():
            cur_cnt = cur_pref_unnum.get(tk, 0)
            prom_cnt = pref_promoted.get(tk, 0)
            if cur_cnt + prom_cnt < prev_cnt:
                muni_name = IWATE_MUNICIPALITIES.get(tk[0], tk[0])
                raise ValueError(
                    f"県公表の無番号行が欠損しました（{muni_name} {tk[1]} {tk[2]}: 前回{prev_cnt}件 -> 今回{cur_cnt}件・新規採番{prom_cnt}件）"
                )


def compute_canonical_hash(meta: dict[str, Any], cases: list[dict[str, Any]]) -> str:
    """Hash substantive data excluding checked_at and updated_at."""
    meta_for_hash = {
        k: v for k, v in meta.items() if k not in ("checked_at", "updated_at")
    }
    raw = json.dumps(
        {"meta": meta_for_hash, "cases": cases},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def load_and_validate_geojson(geojson_path: Path) -> dict[str, Any]:
    """Load iwate_municipalities.geojson and verify all 33 Iwate municipalities."""
    with geojson_path.open("r", encoding="utf-8") as f:
        gj = json.load(f)
    features = gj.get("features")
    if not isinstance(features, list) or len(features) != 33:
        raise ValueError(
            f"{geojson_path.name} の地物数が33ではありません: {len(features) if isinstance(features, list) else 'invalid'}"
        )
    found: dict[str, str] = {}
    for ft in features:
        props = ft.get("properties") or {}
        code = str(props.get("code", "")).strip()
        name = str(props.get("name", "")).strip()
        found[code] = name
    if found != IWATE_MUNICIPALITIES:
        raise ValueError(f"{geojson_path.name} の市町村コード・名称が岩手県33市町村と一致しません")
    return gj


def _replace_marker_block(html: str, name: str, js_assignment: str) -> str:
    pattern = re.compile(
        rf"/\*\s*{name}_START\s*\*/[\s\S]*?/\*\s*{name}_END\s*\*/",
        re.MULTILINE,
    )
    if not pattern.search(html):
        raise ValueError(f"テンプレートHTMLに /* {name}_START */ .. /* {name}_END */ が見つかりません")
    safe_js = js_assignment.replace("</", "<\\/")
    replacement = f"/* {name}_START */\n{safe_js}\n/* {name}_END */"
    return pattern.sub(lambda _: replacement, html, count=1)


def render_index_html(
    template_path: Path,
    cases: list[dict[str, Any]],
    meta: dict[str, Any],
    geojson: dict[str, Any],
) -> str:
    template = template_path.read_text(encoding="utf-8")
    data_js = "const DATA = " + json.dumps(cases, ensure_ascii=False, separators=(",", ":")) + ";"
    meta_js = "const META = " + json.dumps(meta, ensure_ascii=False, separators=(",", ":")) + ";"
    geo_js = (
        "const IWATE_GEOJSON = "
        + json.dumps(geojson, ensure_ascii=False, separators=(",", ":"))
        + ";"
    )
    html = _replace_marker_block(template, "DATA", data_js)
    html = _replace_marker_block(html, "META", meta_js)
    html = _replace_marker_block(html, "GEOJSON", geo_js)
    return html


def run_monitor(
    work_dir: Path,
    pref_html_path: Path | None = None,
    moe_index_html_path: Path | None = None,
    moe_pdf_path: Path | None = None,
    moe_as_of_override: str | None = None,
    moe_pdf_url_override: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Execute one full fetch -> parse -> reconcile -> validate -> atomic-write cycle."""
    data_json_path = work_dir / DATA_JSON_NAME
    state_json_path = work_dir / STATE_JSON_NAME
    manual_path = work_dir / MANUAL_OVERRIDES_NAME
    geojson_path = work_dir / GEOJSON_NAME
    template_path = work_dir / TEMPLATE_HTML_NAME
    output_html_path = work_dir / OUTPUT_HTML_NAME

    # Fallback to repo template/geojson when running in isolated test work_dir without copies
    if not geojson_path.exists() and (SCRIPT_DIR / GEOJSON_NAME).exists():
        geojson_path = SCRIPT_DIR / GEOJSON_NAME
    if not template_path.exists() and (SCRIPT_DIR / TEMPLATE_HTML_NAME).exists():
        template_path = SCRIPT_DIR / TEMPLATE_HTML_NAME

    # 1. Load previous data/state and read-only manual overrides
    prev_cases: list[dict[str, Any]] = []
    prev_meta: dict[str, Any] = {}
    if data_json_path.exists():
        prev_doc = json.loads(data_json_path.read_text(encoding="utf-8"))
        prev_cases = prev_doc.get("cases", [])
        prev_meta = prev_doc.get("meta", {})

    prev_state: dict[str, Any] = {}
    if state_json_path.exists():
        prev_state = json.loads(state_json_path.read_text(encoding="utf-8"))

    manual_overrides = _load_manual_overrides(manual_path)
    geojson = load_and_validate_geojson(geojson_path)

    # 2. Fetch & parse Iwate Prefecture HTML
    if pref_html_path is not None:
        pref_html = pref_html_path.read_text(encoding="utf-8")
    else:
        logger.info("Fetching Iwate Prefecture page: %s", IWATE_PREF_URL)
        pref_html = fetch_text(IWATE_PREF_URL)
    pref_data = parse_iwate_pref_html(pref_html, source_url=IWATE_PREF_URL)

    # 3. Fetch & parse MOE index + PDF
    if moe_pdf_path is not None:
        moe_pdf_bytes = moe_pdf_path.read_bytes()
        if moe_index_html_path is not None:
            idx_info = parse_moe_index_html(
                moe_index_html_path.read_text(encoding="utf-8"), base_url=MOE_INDEX_URL
            )
            moe_pdf_url = moe_pdf_url_override or idx_info["pdf_url"]
            moe_as_of_label = moe_as_of_override or idx_info["as_of_label"]
            moe_as_of_full = moe_as_of_override or idx_info["as_of_full"]
        else:
            moe_pdf_url = moe_pdf_url_override or "https://www.env.go.jp/content/000438579.pdf"
            moe_as_of_label = moe_as_of_override or "12月11日現在"
            moe_as_of_full = moe_as_of_override or "令和8年12月11日現在"
    else:
        if moe_index_html_path is not None:
            moe_index_html = moe_index_html_path.read_text(encoding="utf-8")
        else:
            logger.info("Fetching MOE index page: %s", MOE_INDEX_URL)
            moe_index_html = fetch_text(MOE_INDEX_URL)
        idx_info = parse_moe_index_html(moe_index_html, base_url=MOE_INDEX_URL)
        moe_pdf_url = moe_pdf_url_override or idx_info["pdf_url"]
        moe_as_of_label = moe_as_of_override or idx_info["as_of_label"]
        moe_as_of_full = moe_as_of_override or idx_info["as_of_full"]
        logger.info("Fetching MOE PDF: %s (%s)", moe_pdf_url, moe_as_of_label)
        moe_pdf_bytes = fetch_bytes(moe_pdf_url)

    moe_data = parse_moe_pdf(
        moe_pdf_bytes, source_pdf_url=moe_pdf_url, as_of_label=moe_as_of_label
    )

    # 4. Merge & validate fail-safe invariants
    warnings: list[str] = []
    cases = merge_sources(
        pref_data, moe_data, prev_cases, manual_overrides, warnings_out=warnings
    )
    validate_against_previous(cases, prev_cases)

    # 5. Build summary & metadata
    confirmed_cnt = sum(1 for c in cases if c["status"] == STATUS_CONFIRMED)
    pending_cnt = sum(1 for c in cases if c["status"] == STATUS_PENDING)
    negative_cnt = sum(1 for c in cases if c["status"] == STATUS_NEGATIVE)
    detected_munis_set = {
        c["municipality_code"]
        for c in cases
        if c["status"] in (STATUS_CONFIRMED, STATUS_PENDING)
    }
    listed_munis_set = {c["municipality_code"] for c in cases}
    negative_only_munis_set = listed_munis_set - detected_munis_set
    detected_munis = len(detected_munis_set)
    negative_only_munis = len(negative_only_munis_set)
    listed_munis = len(listed_munis_set)

    now_iso = now_jst_iso()
    meta: dict[str, Any] = {
        "season": "令和8年シーズン（2026〜2027）",
        "pref_source_url": pref_data["source_url"],
        "pref_updated_raw": pref_data["updated_raw"],
        "pref_updated_label": pref_data["updated_label"],
        "pref_updated_date": pref_data["updated_date"],
        "moe_index_url": MOE_INDEX_URL,
        "moe_pdf_url": moe_pdf_url,
        "moe_as_of_label": moe_as_of_label,
        "moe_as_of_full": moe_as_of_full,
        "moe_total_national_rows": moe_data["total_national_rows"],
        "municipality_count": len(IWATE_MUNICIPALITIES),
        "summary": {
            "total": len(cases),
            "confirmed": confirmed_cnt,
            "pending": pending_cnt,
            "negative": negative_cnt,
            "detected_municipalities": detected_munis,
            "negative_only_municipalities": negative_only_munis,
            "listed_municipalities": listed_munis,
        },
        "warnings": warnings,
        "updated_at": now_iso,
        "checked_at": now_iso,
    }

    data_hash = compute_canonical_hash(meta, cases)
    prev_hash = prev_state.get("data_hash")
    data_changed = (data_hash != prev_hash) or (not data_json_path.exists())

    if not data_changed and prev_meta.get("updated_at"):
        meta["updated_at"] = prev_meta["updated_at"]

    # Render HTML BEFORE writing any file (so template errors never cause partial writes)
    html_out = render_index_html(template_path, cases, meta, geojson)

    output_doc = {"meta": meta, "cases": cases}
    state_doc = {
        "data_hash": data_hash,
        "case_count": len(cases),
        "pref_updated_label": meta["pref_updated_label"],
        "moe_as_of_label": meta["moe_as_of_label"],
        "moe_pdf_url": meta["moe_pdf_url"],
        "updated_at": meta["updated_at"],
        "checked_at": meta["checked_at"],
    }

    # Always update checked_at across JSON, HTML, and state (atomic writes)
    atomic_write_json(data_json_path, output_doc)
    atomic_write_text(output_html_path, html_out)
    atomic_write_json(state_json_path, state_doc)

    logger.info(
        "Completed (changed=%s, force=%s): total=%d (confirmed=%d, pending=%d, negative=%d), "
        "munis=%d/33, pref=%s, moe=%s, checked_at=%s",
        data_changed,
        force,
        len(cases),
        confirmed_cnt,
        pending_cnt,
        negative_cnt,
        detected_munis,
        meta["pref_updated_label"],
        meta["moe_as_of_label"],
        meta["checked_at"],
    )
    return {"changed": data_changed, "meta": meta, "cases": cases}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="岩手県 野鳥の鳥インフルエンザ検出地図 自動更新スクリプト"
    )
    parser.add_argument("--work-dir", type=Path, default=SCRIPT_DIR, help="作業ディレクトリ")
    parser.add_argument("--pref-html", type=Path, default=None, help="岩手県ページHTMLのローカル写し")
    parser.add_argument("--moe-index-html", type=Path, default=None, help="環境省ページHTMLのローカル写し")
    parser.add_argument("--moe-pdf", type=Path, default=None, help="環境省PDFのローカル写し")
    parser.add_argument("--moe-as-of", type=str, default=None, help="環境省データ時点の上書き文字列")
    parser.add_argument("--moe-pdf-url", type=str, default=None, help="環境省PDF URLの上書き文字列")
    parser.add_argument("--force", action="store_true", help="強制再生成フラグ")
    args = parser.parse_args(argv)

    try:
        run_monitor(
            work_dir=args.work_dir.resolve(),
            pref_html_path=args.pref_html.resolve() if args.pref_html else None,
            moe_index_html_path=args.moe_index_html.resolve() if args.moe_index_html else None,
            moe_pdf_path=args.moe_pdf.resolve() if args.moe_pdf else None,
            moe_as_of_override=args.moe_as_of,
            moe_pdf_url_override=args.moe_pdf_url,
            force=args.force,
        )
        return 0
    except Exception as exc:
        logger.error("Monitor failed (existing outputs preserved): %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
