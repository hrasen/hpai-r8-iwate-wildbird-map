"""岩手県 野鳥の高病原性鳥インフルエンザ検出状況 監視スクリプト

データソース:
  - 岩手県 「野鳥における鳥インフルエンザについて」HTML表
  - 環境省 「野鳥における鳥インフルエンザ発生状況」PDF（岩手県分行のみ）

突合方針:
  1. 環境省の確定事例番号（例: 1例目）を主キーに突合
  2. 疑い事例・番号欠落時は (市町村 + 回収/収容日 + 鳥種) で突合
  3. 突合できない行は単独行として追加（推測でマージしない）
  4. 値が異なる項目は両値（県公表 / 環境省公表）を併記して表示する

市町村別マーカーは iwate_municipalities.geojson の重心を使い、同一市町村の
複数事例は円状にオフセットする。
"""

import argparse
import hashlib
import json
import logging
import math
import os
import re
import shutil
from datetime import datetime
from logging.handlers import TimedRotatingFileHandler

import requests

from common import (
    compact_text,
    compute_data_hash,
    date_order_key,
    display_date,
    is_empty_or_dash,
    municipal_key,
    normalize_date,
    normalize_date_iso,
    normalize_text,
)
from iwate_parse import (
    MOE_PAGE_URL,
    PREF_URL,
    extract_moe_pdf_link,
    parse_iwate_html,
    parse_moe_pdf,
    parse_zone_text,
)

STATE_FILE = "iwate_state.json"
OUTPUT_JSON = "iwate_r8_wildbird_data.json"
GEOJSON_FILE = "iwate_municipalities.geojson"
TEMPLATE_HTML = "iwate_map_template.html"
OUTPUT_HTML = "index.html"
OVERRIDES_FILE = "manual_overrides.json"
LOG_FILE = "iwate_monitor.log"
LOG_BACKUP_DAYS = 30
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
    )
}
SEASON_START_YEAR = 2026

HTML_PLACEHOLDER = "/*__IWATE_DATA__*/ null"
EMBEDDED_DATA_MARKER = "const EMBEDDED_DATA = "

REQUIRED_RECORD_FIELDS = (
    "municipality",
    "species",
    "status",
    "status_label",
)

logger = logging.getLogger("iwate_monitor")


def setup_logger() -> None:
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )
    file_handler = TimedRotatingFileHandler(
        filename=LOG_FILE, when="midnight", interval=1,
        backupCount=LOG_BACKUP_DAYS, encoding="utf-8",
    )
    file_handler.suffix = "%Y-%m-%d"
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    logger.addHandler(console)


# ==========================================
# 取得
# ==========================================
def fetch_data():
    """県HP・環境省PDFをフェッチしてパース結果を返す（環境省失敗時は None で継続）"""
    pref_resp = requests.get(PREF_URL, headers=HEADERS, timeout=30)
    pref_resp.raise_for_status()
    pref_resp.encoding = pref_resp.apparent_encoding
    pref = parse_iwate_html(pref_resp.content)

    moe = None
    moe_url = ""
    moe_as_of = ""
    moe_hash = ""
    try:
        page_resp = requests.get(MOE_PAGE_URL, headers=HEADERS, timeout=30)
        page_resp.raise_for_status()
        page_resp.encoding = page_resp.apparent_encoding
        moe_url = extract_moe_pdf_link(page_resp.content)
        m = re.search(r"(\d+月\d+日現在)", normalize_text(page_resp.text))
        if m:
            moe_as_of = m.group(1)
        pdf_resp = requests.get(moe_url, headers=HEADERS, timeout=60)
        pdf_resp.raise_for_status()
        moe_hash = hashlib.sha256(pdf_resp.content).hexdigest()
        moe = parse_moe_pdf(pdf_resp.content)
    except Exception as exc:
        logger.warning("環境省PDFの取得・解析に失敗しました（県HPのみで継続）: %s", exc)

    return pref, moe, moe_url, moe_as_of, moe_hash


# ==========================================
# 突合
# ==========================================
def compute_status(moe_row: dict | None, pref_row: dict | None) -> str:
    """行の表示ステータスを判定する（confirmed / pending / negative）"""
    row = moe_row or pref_row or {}
    final = normalize_text(row.get("final_result", ""))
    rapid = normalize_text(row.get("rapid_result", ""))
    gene = normalize_text((pref_row or {}).get("gene_result", ""))
    patho = normalize_text((pref_row or {}).get("pathogenicity_result", ""))
    combined = f"{final} {gene} {patho}"

    if re.search(r"(低|高)病原性", combined):
        return "confirmed"
    if "陰性" in combined:
        return "negative"
    if row.get("is_suspect") or "疑い" in final or "検査中" in combined or "陽性" in rapid or "陽性" in gene:
        return "pending"
    return "pending"


STATUS_LABELS = {
    "confirmed": "監視区域指定中",
    "pending": "検査中",
    "negative": "陰性",
    "lifted": "解除済",
}
STATUS_RANK = {"confirmed": 0, "pending": 1, "negative": 2, "lifted": 3}

DONE_STATUSES = {"解除済"}


def status_code(moe_row: dict | None, pref_row: dict | None, zone_lifted_date: str = "") -> str:
    """表示ステータスコードを返す。監視区域解除日があれば lifted にする"""
    if compact_text(zone_lifted_date):
        return "lifted"
    return compute_status(moe_row, pref_row)


def _rows_compatible(pref_row: dict, moe_row: dict) -> bool:
    """事例番号一致で突合する前に、市町村・日付・鳥種の一致を確認する

    環境省は全国番号、県は県内番号のため番号だけで突合すると別事案を
    マージする恐れがある。どちらも情報がある項目は一致必須とし、
    片方にしかない項目は除外条件にしない（推測でマージしない）。
    """
    pm = municipal_key((pref_row or {}).get("municipality", ""))
    mm = municipal_key((moe_row or {}).get("municipality", ""))
    if pm and mm and pm != mm:
        return False
    pd = normalize_date_iso((pref_row or {}).get("receive_date", ""))
    md = normalize_date_iso((moe_row or {}).get("collect_date", ""))
    if pd and md and pd != md:
        return False
    ps = normalize_text((pref_row or {}).get("species", ""))
    ms = normalize_text((moe_row or {}).get("species", ""))
    if ps and ms and ps != ms:
        return False
    return True


def is_zone_lifted(record: dict) -> bool:
    """監視区域が解除済みかを判定する（解除日がある、または解除ステータス）"""
    return bool(compact_text(record.get("zone_lifted_date", ""))) or (
        record.get("status") in DONE_STATUSES
    )


def _has_parenthesized_date(value: str) -> bool:
    """『12月10日（1月6日解除）』のように括弧内に日付を含むか判定する"""
    return bool(
        re.search(
            r"[（(][^（）()]*\d{1,2}\s*[/月]\s*\d{1,2}",
            normalize_text(value),
        )
    )


def merge_text_field(
    field: str,
    pref_value,
    moe_value,
    conflicts: list,
    transform=lambda v: normalize_text(v) if v is not None else "",
    equal=lambda a, b: a == b,
) -> str:
    """県・環境省のテキスト値を1つに決める。異なる場合は両値を併記して conflicts に登録する

    括弧内補足日付（『12月10日（1月6日解除）』等）を含む値は、片側だけの
    情報を失わないため正規化で捨てず、原文のまま優先して使う。
    """
    pref_str = "" if pref_value is None else str(pref_value)
    moe_str = "" if moe_value is None else str(moe_value)
    if _has_parenthesized_date(pref_str) or _has_parenthesized_date(moe_str):
        p_raw = normalize_text(pref_str) if pref_str else ""
        m_raw = normalize_text(moe_str) if moe_str else ""
        if not p_raw:
            return m_raw
        if not m_raw:
            return p_raw
        if equal(p_raw, m_raw):
            return p_raw
        conflicts.append(field)
        return f"県公表: {p_raw} / 環境省公表: {m_raw}"
    p = transform(pref_value) if pref_value is not None else ""
    m = transform(moe_value) if moe_value is not None else ""
    if not p:
        return m
    if not m:
        return p
    if equal(p, m):
        return p
    conflicts.append(field)
    return f"県公表: {p} / 環境省公表: {m}"


def merge_date_field(
    field: str,
    pref_value,
    moe_value,
    conflicts: list,
) -> tuple[str, str]:
    """日付フィールドを突合し、(表示用, ISO) を返す

    括弧内補足日付や「予定」付きの値は正規化で情報を失うため、片側に
    しかない場合はそのまま採り、両側にある場合は ISO 正規化して比較し、
    相違時は両値を併記して conflicts に登録する。
    """
    pref_str = "" if pref_value is None else str(pref_value)
    moe_str = "" if moe_value is None else str(moe_value)
    p_raw = normalize_text(pref_str) if pref_str else ""
    m_raw = normalize_text(moe_str) if moe_str else ""
    if _has_parenthesized_date(p_raw) or _has_parenthesized_date(m_raw):
        if not p_raw:
            return m_raw, normalize_date_iso(m_raw)
        if not m_raw:
            return p_raw, normalize_date_iso(p_raw)
        if p_raw == m_raw:
            return p_raw, normalize_date_iso(p_raw)
        conflicts.append(field)
        return f"県公表: {p_raw} / 環境省公表: {m_raw}", ""
    p = normalize_date(p_raw) if p_raw else ""
    m = normalize_date(m_raw) if m_raw else ""
    if not p:
        return m, normalize_date_iso(m_raw) if m_raw else ""
    if not m:
        return p, normalize_date_iso(p_raw) if p_raw else ""
    if p == m:
        return p, normalize_date_iso(p_raw) or normalize_date_iso(m_raw)
    conflicts.append(field)
    return (
        f"県公表: {p} / 環境省公表: {m}",
        normalize_date_iso(p_raw) or normalize_date_iso(m_raw),
    )


def merge_zone_fields(
    pref_value, moe_value, conflicts: list
) -> tuple[str, str, str]:
    """重点区域フィールドを (指定日表示, 解除日表示, 解除予定) に決める

    県HPの重点区域欄は『指定:12月10日 解除:1/6予定』のような複合テキスト
    なので parse_zone_text で分解してから突合する。環境省側が空なら県の
    解除予定も拾う。
    """
    p_zone = parse_zone_text(pref_value) if pref_value else {}
    m_zone = parse_zone_text(moe_value) if moe_value else {}
    designated, _ = merge_date_field(
        "zone_designated",
        p_zone.get("designated"),
        m_zone.get("designated"),
        conflicts,
    )
    lifted, _ = merge_date_field(
        "zone_lifted",
        p_zone.get("lifted"),
        m_zone.get("lifted"),
        conflicts,
    )
    planned = merge_text_field(
        "zone_lifted_planned",
        p_zone.get("lifted_planned"),
        m_zone.get("lifted_planned"),
        conflicts,
    )
    return designated, lifted, planned


def build_records(pref_rows: list, moe_rows: list) -> list:
    """県HP行・環境省PDF行を突合して表示用レコードリストを組み立てる"""
    used_moe = set()
    used_pref = set()
    pairs: list[tuple[int | None, int | None]] = []

    moe_by_no: dict[int, int] = {}
    for j, m in enumerate(moe_rows):
        if m.get("moe_no") is not None:
            moe_by_no.setdefault(m["moe_no"], j)

    # 1) 環境省確定事例番号で突合
    for i, p in enumerate(pref_rows):
        try:
            no = int(p.get("pref_no", ""))
        except (TypeError, ValueError):
            no = None
        j = moe_by_no.get(no) if no is not None else None
        if (
            j is not None
            and j not in used_moe
            and _rows_compatible(p, moe_rows[j])
        ):
            pairs.append((i, j))
            used_pref.add(i)
            used_moe.add(j)

    # 2) (市町村 + 日付 + 鳥種) で突合
    for i, p in enumerate(pref_rows):
        if i in used_pref:
            continue
        pk = municipal_key(p.get("municipality", ""))
        pd = normalize_date_iso(p.get("receive_date", ""))
        ps = normalize_text(p.get("species", ""))
        for j, m in enumerate(moe_rows):
            if j in used_moe:
                continue
            if (
                pk == municipal_key(m.get("municipality", ""))
                and pd
                and pd == normalize_date_iso(m.get("collect_date", ""))
                and ps
                and ps == normalize_text(m.get("species", ""))
            ):
                pairs.append((i, j))
                used_pref.add(i)
                used_moe.add(j)
                break

    # 3) 突合できない行は単独行として追加
    for j in range(len(moe_rows)):
        if j not in used_moe:
            pairs.append((None, j))
    for i in range(len(pref_rows)):
        if i not in used_pref:
            pairs.append((i, None))

    records = []
    for idx, (i, j) in enumerate(pairs):
        p = pref_rows[i] if i is not None else None
        m = moe_rows[j] if j is not None else None
        conflicts: list[str] = []

        municipality = merge_text_field(
            "municipality",
            (p or {}).get("municipality"),
            (m or {}).get("municipality"),
            conflicts,
        )
        species = merge_text_field(
            "species", (p or {}).get("species"), (m or {}).get("species"), conflicts
        )
        date, collection_date_iso = merge_date_field(
            "collection_date",
            (p or {}).get("receive_date"),
            (m or {}).get("collect_date"),
            conflicts,
        )
        positive_count = merge_text_field(
            "positive_count",
            (p or {}).get("positive_count"),
            (m or {}).get("positive_count"),
            conflicts,
            transform=lambda v: "" if v is None else str(v),
        )
        rapid = merge_text_field(
            "rapid_result",
            (p or {}).get("rapid_result"),
            (m or {}).get("rapid_result"),
            conflicts,
        )
        zone_desig, zone_lift, zone_planned = merge_zone_fields(
            (p or {}).get("zone_designated")
            if (p and (p.get("zone_designated") or p.get("zone_lifted")))
            else None,
            (m or {}).get("zone_designated")
            if (m and (m.get("zone_designated") or m.get("zone_lifted")))
            else None,
            conflicts,
        )

        moe_case_no = m.get("moe_no") if m else None
        pref_no = (p or {}).get("pref_no", "")
        display_no = (
            str(moe_case_no) if moe_case_no is not None else (str(pref_no) if pref_no else "")
        )
        moe_case_raw = normalize_text(m.get("moe_case_raw", "")) if m else ""
        title_no = (
            f"{moe_case_no}例目"
            if moe_case_no is not None
            else (
                (moe_case_raw or "県公表のみ")
                if m is not None
                else f"県{pref_no}例目"
            )
        )
        if m is not None and m.get("is_suspect") and "疑い" not in title_no:
            title_no = f"疑い {title_no}"

        status = status_code(m, p, zone_lift)
        status_label = STATUS_LABELS[status]

        gene_result = merge_text_field(
            "gene_result",
            (p or {}).get("gene_result"),
            (m or {}).get("gene_result_date"),
            conflicts,
        )
        patho_result = merge_text_field(
            "pathogenicity_result",
            (p or {}).get("pathogenicity_result"),
            (m or {}).get("pathogenicity"),
            conflicts,
        )
        ha_subtype = merge_text_field(
            "ha_subtype",
            (p or {}).get("ha_subtype"),
            (m or {}).get("ha_subtype"),
            conflicts,
        )
        subtype = merge_text_field(
            "subtype",
            (p or {}).get("subtype"),
            (m or {}).get("subtype"),
            conflicts,
        )
        final_result = merge_text_field(
            "final_result",
            (p or {}).get("final_result"),
            (m or {}).get("final_result"),
            conflicts,
        )
        sample_type = (m or {}).get("sample_type", "")
        rare_species = bool((m or {}).get("rare_species", ""))
        moe_press_url = (m or {}).get("press_url", "")

        records.append(
            {
                "id": f"r{idx + 1}",
                "case_no": display_no,
                "display_no": display_no,
                "moe_case_no": moe_case_no,
                "pref_case_no": pref_no,
                "pref_no": pref_no,
                "title_no": title_no,
                "prefecture": "岩手県",
                "municipality": municipality or "不明",
                "species": species or "不明",
                "sample_type": sample_type,
                "is_rare_species": rare_species,
                "collection_date": date,
                "collection_date_iso": collection_date_iso,
                "date": date,
                "confirm_date": "",
                "confirm_date_iso": "",
                "positive_count": positive_count,
                "positive_count_raw": positive_count,
                "status": status_label,
                "status_code": status,
                "status_label": status_label,
                "rapid_test_result": rapid,
                "rapid_test_date": (m or {}).get("rapid_result_date", ""),
                "rapid_result": rapid,
                "gene_result": gene_result,
                "pathogenicity_result": patho_result,
                "ha_subtype": ha_subtype,
                "final_result": final_result,
                "subtype": subtype,
                "zone_designated_date": zone_desig,
                "zone_lifted_date": zone_lift,
                "zone_designated": zone_desig,
                "zone_lifted": zone_lift,
                "zone_lifted_planned": zone_planned,
                "is_suspect": bool(m and m.get("is_suspect")),
                "moe_press_url": moe_press_url,
                "source": "both" if (p and m) else ("pref" if p else "moe"),
                "conflicts": conflicts,
            }
        )

    records.sort(
        key=lambda r: (
            STATUS_RANK[r["status_code"]],
            -date_order_key(r["collection_date"], SEASON_START_YEAR)[1],
            r["display_no"] or "999",
        )
    )
    return records


# ==========================================
# 市町村別マーカー
# ==========================================
def load_municipalities() -> dict:
    with open(GEOJSON_FILE, "r", encoding="utf-8") as f:
        geo = json.load(f)
    centers: dict[str, tuple[float, float]] = {}
    for feat in geo["features"]:
        name = normalize_text(feat["properties"]["name"])
        coords = feat["geometry"]["coordinates"]

        rings: list[list[tuple[float, float]]] = []
        if feat["geometry"]["type"] == "Polygon":
            rings = coords
        else:
            for poly in coords:
                rings.extend(poly)

        best_ring = max(rings, key=lambda ring: abs(_ring_area(ring)))
        lat, lng = _centroid(best_ring)

        alt = municipal_key(name)
        centers[name] = (lat, lng)
        centers.setdefault(alt, (lat, lng))
    return centers


def _ring_area(ring: list) -> float:
    area = 0.0
    for k in range(len(ring) - 1):
        x1, y1 = ring[k]
        x2, y2 = ring[k + 1]
        area += x1 * y2 - x2 * y1
    return area / 2.0


def _centroid(ring: list) -> tuple[float, float]:
    sx = sy = 0.0
    n = 0
    for x, y in ring:
        sx += x
        sy += y
        n += 1
    if n == 0:
        return (0.0, 0.0)
    return (round(sy / n, 6), round(sx / n, 6))


def attach_municipality_markers(records: list, centers: dict) -> None:
    """各レコードに市町村重心座標（lat, lng）を付与し、同一市町村は円状にオフセットする"""
    used: dict[str, int] = {}
    for r in records:
        coord = centers.get(normalize_text(r["municipality"])) or centers.get(
            municipal_key(r["municipality"])
        )
        if not coord:
            r["lat"] = None
            r["lng"] = None
            logger.warning("市町村座標未一致: %s", r["municipality"])
            continue
        count = used.get(r["municipality"], 0)
        used[r["municipality"]] = count + 1
        if count == 0:
            lat, lng = coord
        else:
            ring = (count - 1) // 6 + 1
            angle = ((count - 1) % 6) * (2.0 * math.pi / 6.0)
            radius = 0.02 * ring
            lat = coord[0] + math.sin(angle) * radius
            lng = coord[1] + math.cos(angle) * radius
        r["lat"] = round(lat, 6)
        r["lng"] = round(lng, 6)


# ==========================================
# 検証・出力
# ==========================================
def validate_payload(data: dict) -> bool:
    if not isinstance(data, dict):
        return False
    records = data.get("records")
    if not isinstance(records, list) or not records:
        return False
    if data.get("total_records") != len(records):
        return False
    for r in records:
        if not isinstance(r, dict):
            return False
        for f in REQUIRED_RECORD_FIELDS:
            v = r.get(f)
            if not isinstance(v, str) or not v.strip():
                return False
        if r.get("status_code") not in STATUS_LABELS:
            return False
    return True


def load_valid_json(path: str) -> tuple[bool, dict | None]:
    if not os.path.exists(path):
        return False, None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return False, None
    return (validate_payload(data), data) if validate_payload(data) else (False, None)


def load_valid_html(path: str) -> tuple[bool, dict | None]:
    if not os.path.exists(path):
        return False, None
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
    except Exception:
        return False, None
    if not content.strip() or HTML_PLACEHOLDER in content or "</html>" not in content:
        return False, None
    pos = content.find(EMBEDDED_DATA_MARKER)
    if pos == -1:
        return False, None
    start = pos + len(EMBEDDED_DATA_MARKER)
    while start < len(content) and content[start].isspace():
        start += 1
    if start >= len(content) or content[start] != "{":
        return False, None
    try:
        data, end = json.JSONDecoder().raw_decode(content, start)
    except Exception:
        return False, None
    if not content[end:].lstrip().startswith(";"):
        return False, None
    return (validate_payload(data), data) if validate_payload(data) else (False, None)


def load_valid_state(path: str) -> tuple[bool, dict | None]:
    if not os.path.exists(path):
        return False, None
    try:
        with open(path, "r", encoding="utf-8") as f:
            state = json.load(f)
    except Exception:
        return False, None
    if not isinstance(state, dict):
        return False, None
    if not isinstance(state.get("pref_hash"), str) or not state["pref_hash"].strip():
        return False, None
    return True, state


def render_html(data: dict, template_path: str = TEMPLATE_HTML) -> str:
    with open(template_path, "r", encoding="utf-8") as f:
        html = f.read()
    if HTML_PLACEHOLDER not in html:
        raise ValueError(f"テンプレートにプレースホルダがありません: {template_path}")
    json_str = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    final = html.replace(HTML_PLACEHOLDER, json_str, 1)
    if HTML_PLACEHOLDER in final or "</html>" not in final:
        raise ValueError("生成HTMLの検証に失敗しました")
    return final


def write_outputs_atomically(data: dict, final_html: str, state: dict) -> None:
    targets = [
        (OUTPUT_JSON, f"{OUTPUT_JSON}.tmp", f"{OUTPUT_JSON}.bak"),
        (OUTPUT_HTML, f"{OUTPUT_HTML}.tmp", f"{OUTPUT_HTML}.bak"),
        (STATE_FILE, f"{STATE_FILE}.tmp", f"{STATE_FILE}.bak"),
    ]
    replaced: list[tuple[str, str, bool]] = []
    try:
        with open(targets[0][1], "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        with open(targets[1][1], "w", encoding="utf-8") as f:
            f.write(final_html)
        with open(targets[2][1], "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)

        ok_json, j = load_valid_json(targets[0][1])
        ok_html, h = load_valid_html(targets[1][1])
        ok_state, st = load_valid_state(targets[2][1])
        if not (ok_json and ok_html and ok_state):
            raise ValueError("一時出力の構造検証に失敗しました")
        if compute_data_hash(j) != compute_data_hash(h) or st.get("data_hash") != compute_data_hash(j):
            raise ValueError("一時出力間の整合性検証に失敗しました")

        existed = {path: os.path.exists(path) for path, _, _ in targets}
        for path, _, bak in targets:
            if existed[path]:
                shutil.copy2(path, bak)
        for path, tmp, bak in targets:
            os.replace(tmp, path)
            replaced.append((path, bak, existed[path]))
    except Exception:
        for path, bak, ex in reversed(replaced):
            try:
                if ex and os.path.exists(bak):
                    os.replace(bak, path)
                elif not ex and os.path.exists(path):
                    os.remove(path)
            except Exception as rb:
                logger.error("ロールバック失敗 (%s): %s", path, rb)
        raise
    finally:
        for _, tmp, bak in targets:
            for extra in (tmp, bak):
                if os.path.exists(extra):
                    try:
                        os.remove(extra)
                    except OSError:
                        pass


def summarize_changes(prev: list, new: list) -> list[str]:
    def key(r):
        if r.get("moe_case_no") is not None:
            return f"moe:{r['moe_case_no']}"
        return f"{r['municipality']}|{r['collection_date']}|{r['species']}"

    prev_map = {key(r): r for r in prev}
    changes = []
    for r in new:
        k = key(r)
        loc = r["municipality"]
        if k not in prev_map:
            changes.append(f"【新規】{r['title_no']} {loc}（{r['species']} / {r['status_label']}）")
        else:
            old = prev_map[k]
            if (
                old.get("status") != r["status"]
                or old.get("final_result") != r["final_result"]
                or old.get("zone_lifted") != r["zone_lifted"]
                or old.get("moe_case_no") != r["moe_case_no"]
            ):
                changes.append(
                    f"【更新】{r['title_no']} {loc}：{old.get('status_label')} -> {r['status_label']}"
                )
    return changes


# ==========================================
# メイン
# ==========================================
def main() -> None:
    parser = argparse.ArgumentParser(description="岩手県 野鳥 高病原性鳥インフルエンザ監視")
    parser.add_argument("--force", action="store_true", help="変更がなくても再生成する")
    args = parser.parse_args()

    setup_logger()
    logger.info("監視チェック開始（岩手県 野鳥）")

    pref, moe, moe_url, moe_as_of, moe_hash = fetch_data()

    pref_hash = hashlib.sha256(
        json.dumps(pref.rows, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()

    state_valid, prev_state = load_valid_state(STATE_FILE)
    json_valid, prev_json = load_valid_json(OUTPUT_JSON)
    html_valid, prev_html = load_valid_html(OUTPUT_HTML)
    outputs_consistent = (
        state_valid
        and json_valid
        and html_valid
        and compute_data_hash(prev_json) == compute_data_hash(prev_html)
        and (prev_state or {}).get("data_hash") == compute_data_hash(prev_json)
    )

    changed = (
        not state_valid
        or (prev_state or {}).get("pref_hash") != pref_hash
        or (prev_state or {}).get("moe_hash") != moe_hash
        or (prev_state or {}).get("moe_url") != moe_url
    )

    if not args.force and not changed and outputs_consistent:
        logger.info("県HP・環境省PDFに変動はありません。処理を終了します。")
        return
    if not outputs_consistent and not changed:
        logger.warning(
            "既存出力の不整合を検出しました（json=%s html=%s state=%s）。再生成します。",
            json_valid,
            html_valid,
            state_valid,
        )

    records = build_records(pref.rows, moe.rows if moe else [])
    centers = load_municipalities()
    attach_municipality_markers(records, centers)

    data = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "pref_updated_at": pref.as_of or "不明",
        "moe_as_of": moe_as_of or "不明",
        "pref_source": PREF_URL,
        "moe_source_page": MOE_PAGE_URL,
        "moe_source_pdf": moe_url,
        "total_records": len(records),
        "records": records,
    }

    prev_cases = prev_json.get("records", []) if prev_json else []
    if not outputs_consistent and prev_cases:
        prev_cases = []

    final_html = render_html(data)
    data_hash = compute_data_hash(data)
    state = {
        "pref_hash": pref_hash,
        "moe_hash": moe_hash,
        "moe_url": moe_url,
        "pref_updated_at": pref.as_of or "不明",
        "moe_as_of": moe_as_of or "不明",
        "total_records": len(records),
        "data_hash": data_hash,
        "last_updated": data["updated_at"],
    }

    write_outputs_atomically(data, final_html, state)
    logger.info("出力完了: %s / %s（件数: %d）", OUTPUT_HTML, OUTPUT_JSON, len(records))

    changes = summarize_changes(prev_cases, records)
    if changes:
        logger.info("更新検知（%d件）:", len(changes))
        for line in changes[:10]:
            logger.info("  %s", line)


if __name__ == "__main__":
    setup_logger()
    try:
        main()
    except Exception:
        logger.exception("監視処理中にエラーが発生しました")
        raise
