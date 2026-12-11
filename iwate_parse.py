"""データ解析: 岩手県HP（HTML表）・環境省（発生状況PDF）から岩手県分の検出行を取り出す"""

import re
from dataclasses import dataclass

from bs4 import BeautifulSoup

from common import (
    extract_subtype,
    is_empty_or_dash,
    normalize_text,
    parse_positive_count,
)

PREF_URL = "https://www.pref.iwate.jp/kurashikankyou/shizen/yasei/1049896/1102666.html"
MOE_PAGE_URL = "https://www.env.go.jp/nature/dobutsu/bird_flu/"

MOE_PDF_HINT = "野鳥における鳥インフルエンザ発生状況"

# 環境省PDFの列見出し（正規化後・部分一致）。見出し行から列indexを割り当てる
# 見出し行にしか出現しない語で識別する（部首・異体字の変換揺れを避けるため母音を含む語を選ぶ）
MOE_COLUMN_KEYWORDS = {
    "moe_case": "野鳥",
    "collect_date": "回収",
    "prefecture": "都道府県",
    "municipality": "市町村",
    "sample_type": "検体",
    "species": "種名",
    "rare_species": "希少",
    "positive_count": "陽性個体数",
    "ha_subtype": "亜型",
    "pathogenicity": "病原性",
    "final_result": "最終判定",
    "zone_designated": "指定",
    "zone_lifted": "解除",
}

# 列indexの整合チェック用（見出し行で必ず揃っている列）
MOE_COL_ORDER = [
    "moe_case",
    "collect_date",
    "prefecture",
    "municipality",
    "sample_type",
    "species",
    "rare_species",
    "positive_count",
    "ha_subtype",
    "pathogenicity",
    "final_result",
    "zone_designated",
    "zone_lifted",
]
EXPECTED_PREF_HEADERS = [
    "No.",
    "収容日",
    "発見場所",
    "鳥の種類",
    "陽性羽数",
    "簡易検査結果",
    "遺伝子検査結果",
    "病原性検査結果",
    "監視重点区域",
]


@dataclass
class ParsedTable:
    rows: list
    as_of: str
    page_count: int


def parse_iwate_html(html: bytes) -> ParsedTable:
    """岩手県「野鳥における高病原性鳥インフルエンザ検出状況」ページの表を解析する"""
    soup = BeautifulSoup(html, "html.parser")

    pref_updated_at = ""
    m = re.search(r"更新日\s*(令和[0-9]+年[0-9]+月[0-9]+日)", soup.get_text(" ", strip=True))
    if m:
        pref_updated_at = m.group(1)

    table = None
    for t in soup.find_all("table"):
        headers = [normalize_text(th.get_text(" ", strip=True)) for th in t.find_all("th")]
        if headers and headers[0].startswith("No") and "発見場所" in headers:
            if headers != EXPECTED_PREF_HEADERS:
                raise ValueError(f"岩手県ページの表ヘッダーが想定と異なります: {headers}")
            table = t
            break
    if table is None:
        raise ValueError("岩手県ページの検出状況表（No./発見場所を含むtable）が見つかりません")

    rows = []
    for tr in table.find_all("tr"):
        cells = tr.find_all(["th", "td"])
        texts = [_cell_text(c) for c in cells]
        if not texts or not re.fullmatch(r"[0-9]+", texts[0]):
            continue
        if len(texts) < len(EXPECTED_PREF_HEADERS):
            raise ValueError(f"岩手県ページの行の列数が不足しています: {texts}")
        rows.append(_build_pref_row(texts))
    return ParsedTable(rows=rows, as_of=pref_updated_at, page_count=1)


def _cell_text(cell) -> str:
    """セル内の<p>（監視重点区域の指定/解除など）を改行で結合して取り出す"""
    ps = cell.find_all("p")
    if ps:
        return "\n".join(normalize_text(p.get_text(" ", strip=True)) for p in ps)
    return normalize_text(cell.get_text(" ", strip=True))


def _build_pref_row(texts: list) -> dict:
    zone = parse_zone_text(texts[8])
    return {
        "pref_no": texts[0],
        "receive_date": texts[1],
        "municipality": texts[2],
        "species": texts[3],
        "positive_count": parse_positive_count(texts[4]),
        "rapid_result": texts[5],
        "gene_result": texts[6],
        "pathogenicity_result": texts[7],
        "zone_designated": zone["designated"],
        "zone_lifted": zone["lifted"],
        "zone_lifted_planned": zone["lifted_planned"],
    }


def parse_zone_text(text: str) -> dict:
    """『指定:12月10日 解除:』等の重点区域テキストを指定日・解除日・解除予定に分解する"""
    result = {"designated": "", "lifted": "", "lifted_planned": ""}
    m = re.search(r"指定[:：]?\s*([0-9]+月[0-9]+日|[0-9]+/[0-9]+)?", text)
    if m:
        result["designated"] = m.group(1) or ""
    m = re.search(r"解除[:：]?\s*(\S*)", text)
    if m:
        val = m.group(1)
        if not val:
            pass
        elif "予定" in val:
            result["lifted_planned"] = "予定"
        else:
            result["lifted"] = val
    return result


def extract_moe_pdf_link(html: bytes) -> str:
    """環境省ページから今シーズンの野鳥発生状況PDFへの絶対URLを取り出す

    「令和8(2026)年シーズンの野鳥の鳥インフルエンザ発生状況」リンクを正とし、
    見つからない場合は「野鳥における鳥インフルエンザ発生状況」を含むPDFリンクから
    最新（URLが大きい）ものを採用する。
    """
    soup = BeautifulSoup(html, "html.parser")
    current = []
    fallback = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if not href.lower().endswith(".pdf"):
            continue
        label = normalize_text(a.get_text(" ", strip=True))
        if "過去" in label or "過去分" in label:
            continue
        if MOE_PDF_HINT in label:
            if href.startswith("http"):
                url = href
            elif href.startswith("/"):
                url = "https://www.env.go.jp" + href
            else:
                url = "https://www.env.go.jp/nature/dobutsu/bird_flu/" + href
            if "令和8" in label and "発生状況" in label:
                current.append(url)
            else:
                fallback.append(url)
    if current:
        return max(current)
    if fallback:
        return max(fallback)
    raise ValueError("環境省ページから野鳥発生状況PDFリンクを検出できません")


def parse_moe_pdf(pdf_bytes: bytes) -> ParsedTable:
    """環境省の野鳥発生状況PDFから岩手県分の行を解析する

    環境省PDFには「○月○日現在」の日付が本文に含まれないため、as_of は
    呼び出し側（ページ取得時）に設定する。
    """
    import io

    import pdfplumber

    rows = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables():
                for parsed in _process_moe_table(table):
                    rows.append(parsed)
    if not rows:
        raise ValueError("環境省PDFから岩手県分の行を解析できません（表構造の変化の可能性）")
    return ParsedTable(rows=rows, as_of="", page_count=len(pdf.pages))


def _process_moe_table(table: list) -> list:
    """PDF表の1ページ分（行リスト）から見出し行を追跡しつつ岩手県分行を抽出する"""
    out = []
    col_map = None
    for raw_row in table:
        cells = [normalize_text(c) for c in raw_row]
        detected = _detect_moe_columns(cells)
        if detected is not None:
            col_map = detected
            continue
        if col_map is None:
            continue
        joined = "".join(cells)
        if "岩手" not in joined:
            continue
        row = _build_moe_row(cells, col_map)
        if row is not None:
            out.append(row)
    return out


def _detect_moe_columns(cells: list) -> dict | None:
    """見出し行かどうかを判定し、列キー→列indexのマッピングを返す

    PDF内の部首・異体字は抽出結果が不安定なため、母音を含む部分文字列で
    列を識別する（見出し行にしか出現しない語を使う）。
    """
    column_keywords = {
        "moe_case": "野鳥",
        "collect_date": "回収",
        "prefecture": "都道府県",
        "municipality": "市町村",
        "sample_type": "検体",
        "species": "種名",
        "rare_species": "希少",
        "positive_count": "陽性個体数",
        "ha_subtype": "亜型",
        "pathogenicity": "病原性",
        "final_result": "最終判定",
        "zone_designated": "指定",
        "zone_lifted": "解除",
    }
    mapping = {}
    for key, kw in column_keywords.items():
        for idx, cell in enumerate(cells):
            if kw in cell:
                mapping.setdefault(key, idx)
                break
    if not all(key in mapping for key in MOE_COL_ORDER):
        return None
    indices = [mapping[key] for key in MOE_COL_ORDER]
    if indices != sorted(indices):
        return None
    # 簡易検査の結果列（病原性の「結果」と区別するため index 9 の固定位置）
    mapping["rapid_result"] = 9
    return mapping


def _cell(cells: list, mapping: dict, key: str) -> str:
    idx = mapping.get(key)
    if idx is None or idx >= len(cells):
        return ""
    return cells[idx]


def _build_moe_row(cells: list, mapping: dict) -> dict | None:
    case_raw = _cell(cells, mapping, "moe_case")
    is_suspect = "疑い" in case_raw
    if not case_raw:
        return None
    m = re.search(r"(\d+)\s*例目", case_raw)
    moe_no = int(m.group(1)) if m else None
    if not is_suspect and moe_no is None:
        return None

    collect = _cell(cells, mapping, "collect_date")
    municipality = _cell(cells, mapping, "municipality")
    if not municipality:
        return None

    final_result = _cell(cells, mapping, "final_result")
    ha_subtype = _cell(cells, mapping, "ha_subtype")
    pathogenicity = _cell(cells, mapping, "pathogenicity")
    rapid = _cell(cells, mapping, "rapid_result")
    zone_desig = _cell(cells, mapping, "zone_designated")
    zone_lift = _cell(cells, mapping, "zone_lifted")

    if "予定" in zone_lift:
        zone_lift_planned = "予定"
        zone_lift = ""
    else:
        zone_lift_planned = ""

    return {
        "moe_case_raw": case_raw,
        "is_suspect": is_suspect,
        "moe_no": moe_no,
        "collect_date": collect,
        "municipality": municipality,
        "sample_type": _cell(cells, mapping, "sample_type"),
        "species": _cell(cells, mapping, "species"),
        "rare_species": _cell(cells, mapping, "rare_species"),
        "positive_count": parse_positive_count(_cell(cells, mapping, "positive_count")),
        "rapid_result": rapid,
        "ha_subtype": ha_subtype,
        "pathogenicity": pathogenicity,
        "final_result": final_result,
        "subtype": extract_subtype(ha_subtype, final_result),
        "zone_designated": zone_desig,
        "zone_lifted": zone_lift,
        "zone_lifted_planned": zone_lift_planned,
    }
