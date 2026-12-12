"""データ解析: 岩手県HP（HTML表）・環境省（発生状況PDF）から岩手県分の検出行を取り出す"""

import re
from dataclasses import dataclass

from bs4 import BeautifulSoup

from common import (
    compact_text,
    extract_subtype,
    is_empty_or_dash,
    normalize_text,
    parse_positive_count,
)

PREF_URL = "https://www.pref.iwate.jp/kurashikankyou/shizen/yasei/1049896/1102666.html"
MOE_PAGE_URL = "https://www.env.go.jp/nature/dobutsu/bird_flu/"

MOE_PDF_HINT = "野鳥における鳥インフルエンザ発生状況"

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
    """『指定:12月10日 解除:1/6予定』等の重点区域テキストを指定日・解除日・解除予定に分解する"""
    result = {"designated": "", "lifted": "", "lifted_planned": ""}
    lines = [normalize_text(x) for x in str(text or "").splitlines() if normalize_text(x)]
    for line in lines:
        m = re.match(r"^(指定|解除)\s*[:：]?\s*(.*)$", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        if key == "指定":
            if val and not is_empty_or_dash(val):
                result["designated"] = val
        else:
            if not val or is_empty_or_dash(val):
                continue
            if "予定" in val:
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
    """PDF表の1ページ分（行リスト）から見出し行を追跡しつつ岩手県分行を抽出する

    環境省PDFは全件（陰性・判定不能含む）を掲載している。岩手県分は
    都道府県列で絞り、判定不能の行（事例番号が「－」）も残す。
    """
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
        if not _row_is_iwate(cells, col_map):
            continue
        row = _build_moe_row(cells, col_map)
        if row is not None:
            out.append(row)
    return out


def _row_is_iwate(cells: list, mapping: dict) -> bool:
    """都道府県列の値（無ければ行全体の文字列）に岩手を含むかで判定する"""
    pref = _cell(cells, mapping, "prefecture")
    if pref:
        return "岩手" in pref
    return "岩手" in "".join(cells)


def _detect_moe_columns(cells: list) -> dict | None:
    """見出し行かどうかを判定し、列キー→列indexのマッピングを返す

    PDF内の部首・異体字は抽出結果が不安定なため、母音を含む部分文字列で
    列を識別する（見出し行にしか出現しない語を使う）。
    環境省の表は列順が固定（17列）で、見出しの1行目・2行目はセル結合で
    空欄になる列がある。グループ見出し行（「簡易検査」「遺伝⼦検査」）の
    直後2列がそれぞれの（結果, 結果判明日）、遺伝子検査グループの直後3列が
    （HA亜型, 病原性, 結果判明日）なので、位置から割り当てる。
    """
    joined = " ".join(cells)
    if "都道府県" not in joined or "結果判明日" not in joined:
        return None
    if "陽性個体数" not in joined or "市町村" not in joined or "種名" not in joined:
        return None
    if not any(w in joined for w in ("野鳥国内", "野鳥○例", "○例")):
        return None

    def find(*words: str) -> int | None:
        for idx, cell in enumerate(cells):
            if any(w in cell for w in words):
                return idx
        return None

    mapping = {
        "moe_case": find("野鳥国内", "野鳥○例", "○例"),
        "collect_date": find("回収⽇", "回収日", "回収", "採取"),
        "prefecture": find("都道府県"),
        "pref_no": find("都道府県内"),
        "municipality": find("市町村"),
        "sample_type": find("検体の種類", "検体"),
        "species": find("種名"),
        "rare_species": find("希少"),
        "positive_count": find("陽性個体数"),
        "zone_designated": find("指定⽇", "指定日"),
        "zone_lifted": find("解除⽇", "解除日"),
    }
    # 都道府県列と都道府県内列は「都道府県」で競合するので、都道府県内を除外して再取得
    if mapping["pref_no"] is not None:
        for idx, cell in enumerate(cells):
            if "都道府県" in cell and "都道府県内" not in cell:
                mapping["prefecture"] = idx
                break
    if mapping["moe_case"] is None or mapping["pref_no"] is None:
        return None
    if mapping["zone_lifted"] is None:
        return None
    mapping = {k: v for k, v in mapping.items() if v is not None}

    # 「結果」「結果判明日」は簡易・遺伝子の両方にあるため、グループ見出し行から位置を割り当てる
    # （列順は固定: 簡易[結果,判明日] 遺伝子[HA亜型,病原性,判明日] 最終判定）
    # 見出しが1行に結合されて抽出される PDF ではグループ見出しセルが空なので、
    # 「結果判明日」2列の位置から逆算する（簡易結果=1列目-1, 遺伝子グループ=2列目-3）。
    rapid_group = gene_group = None
    for idx, cell in enumerate(cells):
        if "簡易" in cell:
            rapid_group = idx
        elif "遺伝" in cell:
            gene_group = idx
    if rapid_group is None or gene_group is None or rapid_group >= gene_group:
        rapid_dates = [i for i, c in enumerate(cells) if "結果判明日" in c]
        if len(rapid_dates) == 2 and rapid_dates[1] - rapid_dates[0] == 3:
            rapid_group = rapid_dates[0] - 2
            gene_group = rapid_dates[1] - 3
    if rapid_group is None or gene_group is None or rapid_group >= gene_group:
        return None
    mapping["rapid_result"] = rapid_group + 1
    mapping["rapid_result_date"] = rapid_group + 2
    mapping["ha_subtype"] = gene_group + 1
    mapping["pathogenicity"] = gene_group + 2
    mapping["gene_result_date"] = gene_group + 3
    final_result = mapping["gene_result_date"] + 1
    if final_result >= len(cells):
        return None
    mapping["final_result"] = final_result
    return mapping


def _cell(cells: list, mapping: dict, key: str) -> str:
    idx = mapping.get(key)
    if idx is None or idx >= len(cells):
        return ""
    return cells[idx]


def _compact_cell(cells: list, mapping: dict, key: str) -> str:
    """セルを空白除去の1行文字列にする（PDF内の改行由来の空白を詰める）"""
    return compact_text(_cell(cells, mapping, key))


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

    final_result = _compact_cell(cells, mapping, "final_result")
    ha_subtype = _compact_cell(cells, mapping, "ha_subtype")
    pathogenicity = _compact_cell(cells, mapping, "pathogenicity")
    rapid = _compact_cell(cells, mapping, "rapid_result")
    zone_desig = _compact_cell(cells, mapping, "zone_designated")
    zone_lift = _compact_cell(cells, mapping, "zone_lifted")

    if "予定" in zone_lift:
        zone_lift_planned = "予定"
        zone_lift = ""
    else:
        zone_lift_planned = ""
    m_lift = re.match(r"^([0-9]+[/月][0-9]+日?)\s*解除?$", zone_lift)
    if m_lift:
        zone_lift = m_lift.group(1)

    return {
        "moe_case_raw": case_raw,
        "is_suspect": is_suspect,
        "moe_no": moe_no,
        "collect_date": collect,
        "prefecture": _cell(cells, mapping, "prefecture"),
        "pref_case_no": _compact_cell(cells, mapping, "pref_no"),
        "municipality": municipality,
        "sample_type": _compact_cell(cells, mapping, "sample_type"),
        "species": _compact_cell(cells, mapping, "species"),
        "rare_species": _compact_cell(cells, mapping, "rare_species"),
        "positive_count": parse_positive_count(_cell(cells, mapping, "positive_count")),
        "rapid_result": rapid,
        "rapid_result_date": _compact_cell(cells, mapping, "rapid_result_date"),
        "ha_subtype": ha_subtype,
        "pathogenicity": pathogenicity,
        "gene_result_date": _compact_cell(cells, mapping, "gene_result_date"),
        "final_result": final_result,
        "subtype": extract_subtype(ha_subtype, final_result),
        "zone_designated": zone_desig,
        "zone_lifted": zone_lift,
        "zone_lifted_planned": zone_lift_planned,
    }
