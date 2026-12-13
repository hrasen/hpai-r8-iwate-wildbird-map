"""Parsers for Iwate Prefecture HTML table and Ministry of the Environment (MOE) PDF."""

from __future__ import annotations

import io
import re
from typing import Any
from urllib.parse import urljoin

import pdfplumber
from bs4 import BeautifulSoup

from common import (
    DASH_CHARS,
    IWATE_PREF_URL,
    MOE_INDEX_URL,
    MUNICIPALITY_ALIASES,
    MUNICIPALITY_NAME_TO_CODE,
    SEASON_START_YEAR,
    format_month_day,
    is_empty_or_dash,
    is_non_bird_sample_type,
    normalize_compact,
    normalize_municipality,
    normalize_text,
    parse_positive_count,
    parse_zone_lifted,
    reiwa_to_western,
    resolve_season_date,
)

# Exact 9 expected columns on Iwate Prefecture page
IWATE_EXPECTED_HEADERS = (
    "No.",
    "収容日",
    "発見場所",
    "鳥の種類",
    "陽性羽数",
    "簡易検査結果",
    "遺伝子検査結果",
    "病原性検査結果",
    "監視重点区域",
)

def _is_dash_only(text: str | None) -> bool:
    s = normalize_compact(text)
    return bool(s) and all(ch in DASH_CHARS for ch in s)


# All 17 expected column keys in MOE PDF
MOE_REQUIRED_COLUMNS = (
    "case_no",
    "collection_date",
    "prefecture",
    "pref_case_no",
    "municipality",
    "sample_type",
    "species",
    "rare_species",
    "positive_count",
    "rapid_result",
    "rapid_date",
    "ha_subtype",
    "gene_pathogenicity",
    "gene_date",
    "final_result",
    "zone_designated",
    "zone_lifted",
)


def _extract_iwate_update_date(soup: BeautifulSoup) -> tuple[str, str, str]:
    """Extract '更新日 令和8年12月10日' -> (updated_raw, updated_label, updated_date)."""
    candidates: list[str] = []
    for p in soup.select("p.update, .update"):
        candidates.append(normalize_text(p.get_text(" ", strip=True)))
    candidates.append(normalize_text(soup.get_text(" ", strip=True)))

    for text in candidates:
        m_r = re.search(r"更新日\s*令和\s*(\d+|元)\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", text)
        if m_r:
            ry_str = m_r.group(1)
            ry = 1 if ry_str == "元" else int(ry_str)
            mo, day = int(m_r.group(2)), int(m_r.group(3))
            raw = f"令和{ry_str}年{mo}月{day}日"
            iso = f"{reiwa_to_western(ry):04d}-{mo:02d}-{day:02d}"
            return raw, f"{raw}更新", iso

        m_w = re.search(r"更新日\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", text)
        if m_w:
            y, mo, day = int(m_w.group(1)), int(m_w.group(2)), int(m_w.group(3))
            raw = f"{y}年{mo}月{day}日"
            iso = f"{y:04d}-{mo:02d}-{day:02d}"
            return raw, f"{raw}更新", iso

    raise ValueError("岩手県ページから更新日（更新日 令和○年○月○日）を取得できませんでした")


def _parse_iwate_zone_cell(cell_tag: Any) -> dict[str, str]:
    """Parse Iwate's '監視重点区域' cell ('指定：12月10日' / '解除：...')."""
    paragraphs = [normalize_text(p.get_text(" ", strip=True)) for p in cell_tag.find_all("p")]
    lines = [ln for ln in paragraphs if ln]
    if not lines:
        raw_text = cell_tag.get_text("\n", strip=True)
        lines = [normalize_text(ln) for ln in raw_text.splitlines() if normalize_text(ln)]

    zone_raw = " / ".join(lines)
    designated_raw = ""
    lifted_part_raw = ""

    for ln in lines:
        m_des = re.search(r"指定\s*[:：]\s*(.*)", ln)
        if m_des:
            designated_raw = normalize_compact(m_des.group(1))
        m_lift = re.search(r"解除\s*[:：]\s*(.*)", ln)
        if m_lift:
            lifted_part_raw = normalize_compact(m_lift.group(1))

    designated_iso = resolve_season_date(designated_raw, season_start_year=SEASON_START_YEAR)
    lifted_info = parse_zone_lifted(
        lifted_part_raw,
        season_start_year=SEASON_START_YEAR,
        default_lifted_if_date_only=True,
    )

    return {
        "zone_raw": zone_raw,
        "designated_raw": designated_raw,
        "designated": designated_iso,
        "designated_display": format_month_day(designated_iso) if designated_iso else designated_raw,
        "lifted_raw": lifted_info["lifted_raw"],
        "lifted_date": lifted_info["lifted_date"],
        "lifted_status": lifted_info["lifted_status"],
        "lifted_display": lifted_info["lifted_display"],
    }


def parse_iwate_pref_html(html: str, source_url: str = IWATE_PREF_URL) -> dict[str, Any]:
    """Parse Iwate Prefecture wild bird HPAI HTML page with strict header validation."""
    if not html or not html.strip():
        raise ValueError("岩手県ページのHTMLが空です")

    soup = BeautifulSoup(html, "html.parser")
    updated_raw, updated_label, updated_date = _extract_iwate_update_date(soup)

    target_table = None
    for tbl in soup.find_all("table"):
        thead = tbl.find("thead")
        header_tr = thead.find("tr") if thead else tbl.find("tr")
        if not header_tr:
            continue
        ths = header_tr.find_all(["th", "td"])
        headers = [normalize_compact(th.get_text(" ", strip=True)) for th in ths]
        if tuple(headers) == IWATE_EXPECTED_HEADERS:
            target_table = tbl
            break

    if target_table is None:
        raise ValueError(
            f"岩手県ページの検査結果一覧テーブル（期待ヘッダー9列: {IWATE_EXPECTED_HEADERS}）が見つかりません"
        )

    tbody = target_table.find("tbody")
    data_trs = tbody.find_all("tr") if tbody else target_table.find_all("tr")[1:]

    rows: list[dict[str, Any]] = []
    for idx, tr in enumerate(data_trs, start=1):
        tds = tr.find_all(["td", "th"])
        if not tds:
            continue
        texts = [normalize_text(td.get_text(" ", strip=True)) for td in tds]
        if not any(texts):
            continue
        # Handle single-cell "なし" message if ever published
        if len(tds) == 1 and ("なし" in texts[0] or "ありません" in texts[0]):
            continue
        if len(tds) != len(IWATE_EXPECTED_HEADERS):
            raise ValueError(
                f"岩手県ページの表 {idx}行目の列数が不正です: {len(tds)}列 (期待: {len(IWATE_EXPECTED_HEADERS)}列)"
            )

        pref_no = normalize_compact(texts[0])
        collection_date_raw = normalize_compact(texts[1])
        collection_date = resolve_season_date(
            collection_date_raw, season_start_year=SEASON_START_YEAR
        )
        if not collection_date:
            raise ValueError(
                f"岩手県ページの表 {idx}行目の収容日を解析できません: {texts[1]!r}"
            )

        municipality_raw = normalize_compact(texts[2])
        municipality, municipality_code = normalize_municipality(municipality_raw)

        species = normalize_text(texts[3])
        if not species:
            raise ValueError(f"岩手県ページの表 {idx}行目の鳥の種類が空です")

        positive_count_raw = normalize_compact(texts[4])
        positive_count = parse_positive_count(positive_count_raw)

        # Keep empty cells strictly empty (do not guess)
        rapid_test_result = "" if is_empty_or_dash(texts[5]) else texts[5]
        gene_test_result = "" if is_empty_or_dash(texts[6]) else texts[6]
        pathogenicity_result = "" if is_empty_or_dash(texts[7]) else texts[7]

        zone_info = _parse_iwate_zone_cell(tds[8])

        rows.append(
            {
                "pref_no": pref_no,
                "collection_date_raw": collection_date_raw,
                "collection_date": collection_date,
                "municipality_raw": municipality_raw,
                "municipality": municipality,
                "municipality_code": municipality_code,
                "species": species,
                "positive_count_raw": positive_count_raw,
                "positive_count": positive_count,
                "rapid_test_result": rapid_test_result,
                "gene_test_result": gene_test_result,
                "pathogenicity_result": pathogenicity_result,
                "zone_raw": zone_info["zone_raw"],
                "zone_designated_raw": zone_info["designated_raw"],
                "zone_designated": zone_info["designated"],
                "zone_designated_display": zone_info["designated_display"],
                "zone_lifted_raw": zone_info["lifted_raw"],
                "zone_lifted_date": zone_info["lifted_date"],
                "zone_lifted_status": zone_info["lifted_status"],
                "zone_lifted_display": zone_info["lifted_display"],
            }
        )

    return {
        "source_url": source_url,
        "updated_raw": updated_raw,
        "updated_label": updated_label,
        "updated_date": updated_date,
        "rows": rows,
    }


def parse_moe_index_html(html: str, base_url: str = MOE_INDEX_URL) -> dict[str, Any]:
    """Extract the latest R8 (2026) wild bird HPAI PDF URL and as-of label from MOE index HTML."""
    if not html or not html.strip():
        raise ValueError("環境省ページのHTMLが空です")

    soup = BeautifulSoup(html, "html.parser")
    pdf_url = ""
    link_text_found = ""
    as_of_full = ""
    as_of_short = ""

    for a_tag in soup.find_all("a", href=True):
        href = a_tag["href"].strip()
        text = normalize_text(a_tag.get_text(" ", strip=True))
        if (
            href.lower().endswith(".pdf")
            and "野鳥" in text
            and "発生状況" in text
            and ("令和8" in text or "2026" in text)
            and not any(excl in text for excl in ("家きん", "飼養鳥", "哺乳類"))
        ):
            pdf_url = urljoin(base_url, href)
            link_text_found = text
            m_asof = re.search(r"[（(]([^()（）]*現在)[）)]", text)
            if m_asof:
                as_of_full = normalize_compact(m_asof.group(1))
                # Short label: '12月11日現在' (strips leading '令和8年' / '2026年')
                m_md = re.search(r"(\d{1,2}月\d{1,2}日現在)", as_of_full)
                as_of_short = m_md.group(1) if m_md else as_of_full
            break

    if not pdf_url:
        raise ValueError(
            "環境省ページから令和8（2026）年シーズン野鳥発生状況PDFのリンクを取得できませんでした"
        )

    return {
        "index_url": base_url,
        "pdf_url": pdf_url,
        "link_text": link_text_found,
        "as_of_full": as_of_full,
        "as_of_label": as_of_short or as_of_full,
    }


MOE_EXACT_HEADER_MAP: dict[str, set[str]] = {
    "case_no": {"野鳥国内○例目", "野鳥国内〇例目", "野鳥国内例目", "国内○例目", "国内例目"},
    "collection_date": {"回収日採取日", "回収日/採取日", "回収日・採取日", "回収日", "採取日"},
    "prefecture": {"都道府県"},
    "pref_case_no": {"都道府県内○例目", "都道府県内〇例目", "都道府県内例目"},
    "municipality": {"市町村", "市区町村"},
    "sample_type": {"検体の種類"},
    "species": {"種名"},
    "rare_species": {"国内希少野生動植物種", "国内希少種", "希少野生動植物種", "希少種"},
    "positive_count": {"陽性個体数", "陽性数"},
    "rapid_result": {"結果"},
    "ha_subtype": {"HA亜型", "亜型"},
    "gene_pathogenicity": {"病原性"},
    "final_result": {"最終判定"},
    "zone_designated": {"指定日"},
    "zone_lifted": {"解除日"},
}
MOE_RESULT_DATE_HEADERS = {"結果判明日", "判明日"}

# Expected upper-tier (group) header for each of the 17 MOE columns (AI: 2-tier matching)
MOE_UPPER_GROUP_MAP: dict[str, set[str]] = {
    "case_no": {""},
    "collection_date": {""},
    "prefecture": {"場所"},
    "pref_case_no": {"場所"},
    "municipality": {"場所"},
    "sample_type": {"検体情報"},
    "species": {"検体情報"},
    "rare_species": {"検体情報"},
    "positive_count": {"検体情報"},
    "rapid_result": {"簡易検査"},
    "rapid_date": {"簡易検査"},
    "ha_subtype": {"遺伝子検査"},
    "gene_pathogenicity": {"遺伝子検査"},
    "gene_date": {"遺伝子検査"},
    "final_result": {""},
    "zone_designated": {"野鳥監視重点区域", "監視重点区域"},
    "zone_lifted": {"野鳥監視重点区域", "監視重点区域"},
}
MOE_UPPER_GROUP_KEYWORDS = {
    "場所",
    "検体情報",
    "簡易検査",
    "遺伝子検査",
    "野鳥監視重点区域",
    "監視重点区域",
}

JAPAN_PREFECTURES = (
    "北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県",
    "茨城県", "栃木県", "群馬県", "埼玉県", "千葉県", "東京都", "神奈川県",
    "新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県", "岐阜県",
    "静岡県", "愛知県", "三重県", "滋賀県", "京都府", "大阪府", "兵庫県",
    "奈良県", "和歌山県", "鳥取県", "島根県", "岡山県", "広島県", "山口県",
    "徳島県", "香川県", "愛媛県", "高知県", "福岡県", "佐賀県", "長崎県",
    "熊本県", "大分県", "宮崎県", "鹿児島県", "沖縄県",
)
_PREF_NAME_RE = re.compile(r"(?:" + "|".join(JAPAN_PREFECTURES) + r")")
_IWATE_MUNI_NAME_RE = re.compile(
    r"(?:" + "|".join(sorted(MUNICIPALITY_NAME_TO_CODE.keys(), key=len, reverse=True)) + r")"
)
_TEXT_DATE_RE = re.compile(r"(?:\b\d{1,2}/\d{1,2}\b|\d{1,2}月\d{1,2}日)")
_TEXT_CASE_NO_RE = re.compile(r"\d+例目")
_TEXT_HEADER_KEYWORDS = (
    "野鳥国内", "検体の種類", "結果判明日", "野鳥監視重点区域", "簡易検査", "遺伝子検査",
)
_TEXT_BODY_KEYWORDS = (
    "死亡野鳥", "衰弱野鳥", "野鳥糞便", "環境試料", "簡易陽性", "簡易陰性", "検査中", "高病原性", "疑い",
)


def _count_moe_text_data_rows(page_text: str) -> int:
    """Count lines in page extract_text() that look like MOE national data rows (date + prefecture or Iwate municipality)."""
    if not page_text:
        return 0
    count = 0
    for line in page_text.splitlines():
        norm = normalize_text(line)
        if not norm:
            continue
        if _TEXT_DATE_RE.search(norm) and (
            _PREF_NAME_RE.search(norm) or _IWATE_MUNI_NAME_RE.search(norm)
        ):
            count += 1
    return count


def _page_text_looks_like_moe_table(page_text: str) -> bool:
    """Return True if page extract_text() contains data-row-like content even when extract_tables() yields 0 rows."""
    if not page_text:
        return False
    norm = normalize_text(page_text)
    if not norm:
        return False
    if _PREF_NAME_RE.search(norm) or _IWATE_MUNI_NAME_RE.search(norm):
        return True
    if _TEXT_CASE_NO_RE.search(norm) and _TEXT_DATE_RE.search(norm):
        return True
    has_header_kw = any(kw in norm for kw in _TEXT_HEADER_KEYWORDS)
    has_body_kw = any(kw in norm for kw in _TEXT_BODY_KEYWORDS)
    return has_header_kw and has_body_kw


def _expand_moe_upper_header(upper_row: list[str | None]) -> list[str]:
    """Horizontally expand merged upper-tier MOE header cells (None continues previous group; '' resets)."""
    expanded: list[str] = []
    current_group = ""
    for cell in upper_row:
        if cell is None:
            expanded.append(current_group)
        else:
            c = normalize_compact(cell)
            current_group = c
            expanded.append(current_group)
    return expanded


def _is_moe_upper_header_row(row: list[str | None]) -> bool:
    """Return True if a row looks like the 1st-tier (group) MOE header row."""
    if not row:
        return False
    hits = sum(1 for c in row if c is not None and normalize_compact(c) in MOE_UPPER_GROUP_KEYWORDS)
    return hits >= 2


def _is_moe_header_like_cell(cell_compact: str) -> bool:
    if not cell_compact:
        return False
    if cell_compact in {"都道府県", "種名", "結果", "病原性"}:
        return True
    return any(
        kw in cell_compact
        for kw in (
            "野鳥国内",
            "回収日",
            "採取日",
            "都道府県内",
            "市町村",
            "市区町村",
            "検体の種類",
            "希少",
            "陽性個体数",
            "陽性数",
            "結果判明日",
            "判明日",
            "HA亜型",
            "最終判定",
            "指定日",
            "解除日",
        )
    )


def _is_moe_header_like_row(cells: list[str]) -> bool:
    """Return True if a row looks like the 2nd-tier MOE column header (4+ header-like cells)."""
    if not cells:
        return False
    hits = sum(1 for c in cells if _is_moe_header_like_cell(normalize_compact(c)))
    return hits >= 4


def _parse_moe_header_pair(
    upper_row: list[str | None] | None,
    lower_row: list[str | None],
) -> tuple[dict[str, int], tuple[tuple[str, str], ...]] | None:
    """Strictly validate a 2-tier (upper group + lower column) 17-column MOE header pair (AD-1 & AI)."""
    if not upper_row or not lower_row or len(lower_row) < 15 or len(upper_row) != len(lower_row):
        return None
    expanded_upper = _expand_moe_upper_header(upper_row)
    if "簡易検査" not in expanded_upper or "遺伝子検査" not in expanded_upper:
        return None

    col_map: dict[str, int] = {}
    lower_cells = [normalize_compact(c) for c in lower_row]

    for idx, (u, l) in enumerate(zip(expanded_upper, lower_cells)):
        if not l:
            continue
        matched_key: str | None = None
        if l in MOE_RESULT_DATE_HEADERS:
            if u in MOE_UPPER_GROUP_MAP["rapid_date"]:
                matched_key = "rapid_date"
            elif u in MOE_UPPER_GROUP_MAP["gene_date"]:
                matched_key = "gene_date"
            else:
                return None
        else:
            for key, allowed in MOE_EXACT_HEADER_MAP.items():
                if l in allowed:
                    if u not in MOE_UPPER_GROUP_MAP[key]:
                        return None
                    matched_key = key
                    break
        if matched_key is None or matched_key in col_map:
            return None
        col_map[matched_key] = idx

    if not all(k in col_map for k in MOE_REQUIRED_COLUMNS):
        return None

    header_sig = tuple((expanded_upper[i], lower_cells[i]) for i in range(len(lower_cells)))
    return col_map, header_sig


def _detect_moe_column_map(
    table: list[list[str | None]],
    page_idx: int = 0,
) -> tuple[dict[str, int] | None, tuple[tuple[str, str], ...] | None, int]:
    """Detect and strictly validate the 2-tier 17-column header in an MOE PDF table.

    Returns (col_map, header_sig, header_end_row_index).
    Raises ValueError if a header-like row deviates from known expected 2-tier headers (AD-1 & AI).
    """
    seen_upper_row = False
    for row_idx, row in enumerate(table[:5]):
        if not row:
            continue
        cells = [normalize_text(c) for c in row]
        if _is_moe_header_like_row(cells):
            upper_row = table[row_idx - 1] if row_idx >= 1 else None
            parsed = _parse_moe_header_pair(upper_row, row)
            if parsed is None:
                page_note = f" {page_idx}ページ目" if page_idx else ""
                raise ValueError(
                    f"環境省PDF{page_note}で見出し行（上段・下段の2段構成）の形式が想定と異なります: "
                    f"upper={upper_row!r}, lower={cells!r}"
                )
            return parsed[0], parsed[1], row_idx + 1
        if _is_moe_upper_header_row(row):
            seen_upper_row = True

    if seen_upper_row:
        page_note = f" {page_idx}ページ目" if page_idx else ""
        raise ValueError(
            f"環境省PDF{page_note}で上段見出し行を検出しましたが、対応する下段見出し行が欠落または不整合です"
        )

    return None, None, 0


def _is_iwate_municipality_name(muni_raw: str) -> bool:
    """Return True if muni_raw matches any of Iwate Prefecture's 33 unique municipality names."""
    s = normalize_compact(muni_raw)
    if not s:
        return False
    if s.startswith("岩手県"):
        s = s[len("岩手県") :]
    s = re.sub(r"^[^市町村]+郡", "", s)
    s = MUNICIPALITY_ALIASES.get(s, s)
    return s in MUNICIPALITY_NAME_TO_CODE


def _is_moe_data_row(cells: list[str], col_map: dict[str, int]) -> bool:
    """Return True if a normalized row is a valid MOE national data row (including '－' negative rows)."""
    max_idx = max(col_map.values())
    if len(cells) <= max_idx:
        return False

    case_compact = normalize_compact(cells[col_map["case_no"]])
    date_compact = normalize_compact(cells[col_map["collection_date"]])
    pref_compact = normalize_compact(cells[col_map["prefecture"]])

    valid_case = (
        bool(re.fullmatch(r"\d+例目", case_compact))
        or is_empty_or_dash(case_compact)
        or ("疑い" in case_compact)
    )
    valid_date = bool(re.search(r"\d{1,2}(?:/|月)\d{1,2}日?", date_compact))
    valid_pref = bool(re.search(r"(?:北海道|東京都|京都府|大阪府|.+県)$", pref_compact))
    return valid_case and valid_date and valid_pref


def _parse_rare_species(raw: str) -> bool | None:
    """3-state rare species parser: True ('○'/'該当'), False (explicit 'ー'/'－'/'非該当'), None (empty/unpublished)."""
    c = normalize_compact(raw)
    if not c:
        return None
    if c in {"○", "〇", "◯", "◎", "該当"} or c.startswith("該当"):
        return True
    if is_empty_or_dash(c) or c in {"非該当", "対象外", "×", "✕", "なし"}:
        return False
    return None


def parse_moe_pdf(
    pdf_bytes: bytes,
    source_pdf_url: str = "",
    as_of_label: str = "",
) -> dict[str, Any]:
    """Parse MOE wild bird HPAI PDF bytes using pdfplumber with strict structure validation."""
    if not pdf_bytes:
        raise ValueError("環境省PDFデータが空です")

    try:
        pdf = pdfplumber.open(io.BytesIO(pdf_bytes))
    except Exception as exc:
        raise ValueError(f"環境省PDFを開けません（破損または非PDF）: {exc}") from exc

    with pdf:
        if len(pdf.pages) == 0:
            raise ValueError("環境省PDFのページ数が0です")

        active_col_map: dict[str, int] | None = None
        baseline_col_map: dict[str, int] | None = None
        baseline_header_sig: tuple[tuple[str, str], ...] | None = None
        expected_col_count = 0
        total_national_rows = 0
        iwate_rows: list[dict[str, Any]] = []

        for page_idx, page in enumerate(pdf.pages, start=1):
            tables = page.extract_tables() or []
            page_data_rows = 0
            for table in tables:
                if not table:
                    continue
                detected_map, detected_sig, start_row = _detect_moe_column_map(
                    table, page_idx=page_idx
                )
                if detected_map is not None:
                    assert detected_sig is not None
                    if baseline_col_map is None:
                        baseline_col_map = detected_map
                        baseline_header_sig = detected_sig
                        active_col_map = detected_map
                        expected_col_count = len(table[start_row - 1])
                    else:
                        if (
                            detected_map != baseline_col_map
                            or detected_sig != baseline_header_sig
                            or len(table[start_row - 1]) != expected_col_count
                        ):
                            raise ValueError(
                                f"環境省PDF {page_idx}ページ目の見出し構成（上段・下段の組または列順）が1ページ目と一致しません"
                            )
                        active_col_map = detected_map
                    rows_to_scan = table[start_row:]
                elif active_col_map is not None:
                    # Continuation page without repeated header
                    rows_to_scan = table
                else:
                    continue

                pending_upper_row: list[str | None] | None = None
                for row in rows_to_scan:
                    if not row:
                        continue
                    cells = [normalize_text(c) for c in row]
                    if not any(cells):
                        continue
                    # AI: Track mid-table upper-tier header row; must be followed by matching lower header
                    if _is_moe_upper_header_row(row):
                        pending_upper_row = row
                        continue
                    # AD-1 & AI: Strictly validate any repeated or mid-table 2nd-tier header row
                    if _is_moe_header_like_row(cells):
                        parsed_mid = _parse_moe_header_pair(pending_upper_row, row)
                        pending_upper_row = None
                        if parsed_mid is None:
                            raise ValueError(
                                f"環境省PDF {page_idx}ページ目で見出し行（上段・下段の2段構成）の形式が想定と異なります: {cells!r}"
                            )
                        re_map, re_sig = parsed_mid
                        if (
                            baseline_col_map is not None
                            and (
                                re_map != baseline_col_map
                                or re_sig != baseline_header_sig
                                or len(row) != expected_col_count
                            )
                        ):
                            raise ValueError(
                                f"環境省PDF {page_idx}ページ目の見出し構成（上段・下段の組または列順）が1ページ目と一致しません"
                            )
                        active_col_map = re_map
                        continue
                    if pending_upper_row is not None:
                        raise ValueError(
                            f"環境省PDF {page_idx}ページ目で上段見出し行の直後に下段見出し行がありません"
                        )
                    if expected_col_count and len(row) != expected_col_count:
                        # Skip title/footer single-cell banners, but guard against column shift on data-like rows
                        non_empty = [c for c in cells if c]
                        if len(non_empty) >= 5:
                            raise ValueError(
                                f"環境省PDF {page_idx}ページ目で列数が変化しました: {len(row)}列 (期待: {expected_col_count}列)"
                            )
                        continue

                    pref_idx = active_col_map["prefecture"]
                    muni_idx = active_col_map["municipality"]
                    pref_compact = normalize_compact(cells[pref_idx]) if len(cells) > pref_idx else ""
                    muni_compact = normalize_compact(cells[muni_idx]) if len(cells) > muni_idx else ""
                    is_iwate_row = pref_compact == "岩手県"
                    if not _is_moe_data_row(cells, active_col_map):
                        if is_iwate_row:
                            raise ValueError(
                                f"環境省PDF {page_idx}ページ目の岩手県行で必須項目（事例番号・回収日等）が欠損または解析不能です: {cells!r}"
                            )
                        # AD-2: Blank/dash prefecture cell with an Iwate 33-municipality name
                        if is_empty_or_dash(pref_compact) and _is_iwate_municipality_name(muni_compact):
                            raise ValueError(
                                f"環境省PDF {page_idx}ページ目で岩手県行の都道府県セルが欠損しています（市町村={muni_compact}）: {cells!r}"
                            )
                        continue

                    total_national_rows += 1
                    page_data_rows += 1
                    pref = normalize_compact(cells[pref_idx])
                    if pref != "岩手県":
                        continue

                    muni_raw = normalize_compact(cells[active_col_map["municipality"]])
                    sample_type = normalize_compact(cells[active_col_map["sample_type"]])
                    species_raw = normalize_text(cells[active_col_map["species"]])
                    if is_empty_or_dash(muni_raw):
                        raise ValueError(
                            f"環境省PDF {page_idx}ページ目の岩手県行で市町村が空欄または解析不能です: {cells!r}"
                        )
                    if is_empty_or_dash(species_raw):
                        if is_non_bird_sample_type(sample_type) and _is_dash_only(species_raw):
                            species = f"該当なし（{sample_type}）"
                        else:
                            raise ValueError(
                                f"環境省PDF {page_idx}ページ目の岩手県行で種名が空欄または解析不能です: {cells!r}"
                            )
                    else:
                        species = species_raw

                    municipality, municipality_code = normalize_municipality(muni_raw)
                    case_no_raw = normalize_compact(cells[active_col_map["case_no"]])
                    m_case = re.fullmatch(r"(\d+)例目", case_no_raw)
                    moe_case_no = int(m_case.group(1)) if m_case else None

                    pref_case_raw = normalize_compact(cells[active_col_map["pref_case_no"]])
                    m_pcase = re.fullmatch(r"(\d+)例目", pref_case_raw)
                    moe_pref_case_no = int(m_pcase.group(1)) if m_pcase else None

                    coll_raw = normalize_compact(cells[active_col_map["collection_date"]])
                    coll_iso = resolve_season_date(coll_raw, season_start_year=SEASON_START_YEAR)
                    if not coll_iso:
                        raise ValueError(
                            f"環境省PDF 岩手県行の回収日を解析できません: {coll_raw!r}"
                        )

                    rare_raw = normalize_compact(cells[active_col_map["rare_species"]])
                    is_rare = _parse_rare_species(rare_raw)

                    pos_raw = (
                        normalize_compact(cells[active_col_map["positive_count"]])
                        .replace("(", "（")
                        .replace(")", "）")
                    )
                    pos_count = parse_positive_count(pos_raw)

                    rapid_res = cells[active_col_map["rapid_result"]]
                    rapid_res = "" if is_empty_or_dash(rapid_res) else normalize_compact(rapid_res)

                    rapid_date_raw = cells[active_col_map["rapid_date"]]
                    rapid_date_raw = "" if is_empty_or_dash(rapid_date_raw) else normalize_compact(rapid_date_raw)
                    rapid_date_iso = resolve_season_date(
                        rapid_date_raw, season_start_year=SEASON_START_YEAR
                    )

                    ha_subtype = cells[active_col_map["ha_subtype"]]
                    ha_subtype = "" if is_empty_or_dash(ha_subtype) else normalize_text(ha_subtype)

                    gene_path = cells[active_col_map["gene_pathogenicity"]]
                    gene_path = "" if is_empty_or_dash(gene_path) else normalize_text(gene_path)

                    gene_date_raw = cells[active_col_map["gene_date"]]
                    gene_date_raw = "" if is_empty_or_dash(gene_date_raw) else normalize_compact(gene_date_raw)
                    gene_date_iso = resolve_season_date(
                        gene_date_raw, season_start_year=SEASON_START_YEAR
                    )

                    final_result = cells[active_col_map["final_result"]]
                    final_result = "" if is_empty_or_dash(final_result) else normalize_text(final_result)

                    zone_des_raw = cells[active_col_map["zone_designated"]]
                    zone_des_raw = "" if is_empty_or_dash(zone_des_raw) else normalize_compact(zone_des_raw)
                    zone_des_iso = resolve_season_date(
                        zone_des_raw, season_start_year=SEASON_START_YEAR
                    )

                    zone_lifted = parse_zone_lifted(
                        cells[active_col_map["zone_lifted"]],
                        season_start_year=SEASON_START_YEAR,
                        default_lifted_if_date_only=False,
                    )

                    iwate_rows.append(
                        {
                            "moe_case_no_raw": case_no_raw,
                            "moe_case_no": moe_case_no,
                            "moe_pref_case_no_raw": pref_case_raw,
                            "moe_pref_case_no": moe_pref_case_no,
                            "collection_date_raw": coll_raw,
                            "collection_date": coll_iso,
                            "municipality_raw": muni_raw,
                            "municipality": municipality,
                            "municipality_code": municipality_code,
                            "sample_type": sample_type,
                            "is_non_bird_sample": is_non_bird_sample_type(sample_type),
                            "species_raw": species_raw,
                            "species": species,
                            "rare_species_raw": rare_raw,
                            "is_rare_species": is_rare,
                            "positive_count_raw": pos_raw,
                            "positive_count": pos_count,
                            "rapid_test_result": rapid_res,
                            "rapid_test_date_raw": rapid_date_raw,
                            "rapid_test_date": rapid_date_iso,
                            "ha_subtype": ha_subtype,
                            "gene_pathogenicity": gene_path,
                            "gene_test_date_raw": gene_date_raw,
                            "gene_test_date": gene_date_iso,
                            "final_result": final_result,
                            "zone_designated_raw": zone_des_raw,
                            "zone_designated": zone_des_iso,
                            "zone_designated_display": (
                                format_month_day(zone_des_iso) if zone_des_iso else zone_des_raw
                            ),
                            "zone_lifted_raw": zone_lifted["lifted_raw"],
                            "zone_lifted_date": zone_lifted["lifted_date"],
                            "zone_lifted_status": zone_lifted["lifted_status"],
                            "zone_lifted_display": zone_lifted["lifted_display"],
                        }
                    )

                if pending_upper_row is not None:
                    raise ValueError(
                        f"環境省PDF {page_idx}ページ目で上段見出し行の直後に下段見出し行がありません"
                    )

            # AH: Cross-check extracted table data rows against page text on EVERY page
            raw_page_text = page.extract_text()
            if isinstance(raw_page_text, str) and raw_page_text.strip():
                text_data_rows = _count_moe_text_data_rows(raw_page_text)
                if page_data_rows == 0 and (
                    text_data_rows > 0 or _page_text_looks_like_moe_table(raw_page_text)
                ):
                    raise ValueError(
                        f"環境省PDF {page_idx}ページ目から表データ行を抽出できませんでしたが、"
                        f"ページ内テキストにデータ行らしい記載があります（テキスト検出行数={text_data_rows}）"
                    )
                if text_data_rows > page_data_rows:
                    raise ValueError(
                        f"環境省PDF {page_idx}ページ目で表抽出データ行数({page_data_rows}件)が"
                        f"ページ内テキスト上のデータ行数({text_data_rows}件)より少なく、一部行の抽出欠損が疑われます"
                    )

        if active_col_map is None:
            raise ValueError("環境省PDFから17列の見出し行を検出できませんでした")
        if total_national_rows == 0:
            raise ValueError("環境省PDFから全国データ行を1件も抽出できませんでした")

        return {
            "source_pdf_url": source_pdf_url,
            "as_of_label": as_of_label,
            "page_count": len(pdf.pages),
            "total_national_rows": total_national_rows,
            "iwate_rows": iwate_rows,
        }
