"""共通ユーティリティ: テキスト正規化・数値抽出・データハッシュ・市町村名整形"""

import hashlib
import json
import re
import unicodedata

DASH_CHARS = {"ー", "―", "—", "−", "-", "─", "ｰ", ""}

# 環境省PDF・県HPで使われるCJK部首補助文字（NFKCで常用漢字にならないもの）の補正表
CJK_RADICAL_TRANSLATION = str.maketrans(
    {
        "\u2f00": "一",
        "\u2f08": "亍",
        "\u2ed8": "青",
        "\u2ef2": "亀",
        "\u2ef3": "亀",
        "\u2eeb": "斉",
        "\u2eed": "歯",
        "\u2eef": "竜",
        "\u2ee9": "黄",
        "\u2ee8": "麦",
        "\u2ee4": "鬼",
        "\u2ed1": "長",
        "\u2f45": "士",
        "\u2f49": "夂",
        "\u2f59": "宀",
        "\u2f6c": "廴",
        "\u2f70": "弋",
        "\u2f78": "忄",
        "\u2f84": "扌",
        "\u2f87": "掬",
        "\u2f8e": "旡",
        "\u2f90": "月",
        "\u2f99": "木",
        "\u2fa0": "欠",
        "\u2fa7": "毋",
        "\u2fb6": "爿",
        "\u2fba": "牜",
        "\u2fc3": "疋",
        "\u2fca": "目",
        "\u2fd5": "衤",
        "\u2fd7": "西",
        "\u2fe1": "辶",
        "\u2fe7": "里",
        "\u2fea": "金",
        "\u2fed": "長",
        "\u2ff0": "門",
        "\u2ff2": "韦",
        "\u2ff3": "页",
        "\u2ff5": "马",
        "\u2ff9": "鱼",
        "\u2ffb": "鸟",
        "\u2eff": "龟",
        "⽿": "耳",
        "⼿": "手",
        "⽔": "水",
        "⽕": "火",
        "⽥": "田",
        "⽩": "白",
        "⽪": "皮",
        "⾵": "風",
        "⻦": "鳥",
        "⻝": "食",
        "⻁": "虎",
        "⻄": "西",
        "⻘": "青",
        "⻚": "頁",
        "⻢": "馬",
        "⻥": "魚",
        "⻑": "長",
        "⾨": "門",
        "⻔": "門",
        "⻋": "車",
        "⾺": "馬",
        "⿁": "鬼",
        "⿃": "鳥",
        "⿄": "鳥",
        "⿅": "鹿",
        "⿊": "黒",
        "⿑": "斉",
        "⿓": "竜",
        "⿔": "亀",
        "⿗": "亀",
        "⿘": "亀",
        "⿙": "斉",
        "⿚": "歯",
        "⿛": "風",
        "⿜": "飛",
        "⿝": "食",
        "⿞": "飠",
        "⿟": "馬",
        "⿠": "魚",
        "⿡": "鳥",
        "⿢": "鹵",
        "⿣": "鹿",
        "⿤": "麦",
        "⿥": "麻",
        "⿦": "黄",
        "⿧": "黑",
        "⿨": "黽",
        "⿩": "黽",
    }
)


def normalize_text(text: str | None) -> str:
    """全角英数・部首文字・スペース・改行を正規化して整形する"""
    if not text:
        return ""
    text = text.translate(CJK_RADICAL_TRANSLATION)
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"\s+", " ", text).strip()


def is_empty_or_dash(value: str) -> bool:
    return not value or value in DASH_CHARS


def parse_positive_count(text: str) -> int | None:
    """『2』『6検体（うち1検体で検出）』などから陽性数（個体数または陽性検体数）を抽出する"""
    if not text or is_empty_or_dash(text):
        return None
    cleaned = normalize_text(text).replace(",", "")
    m_det = re.search(r"うち\s*(\d+)\s*検体\s*で?\s*検出", cleaned)
    if m_det:
        return int(m_det.group(1))
    if re.fullmatch(r"\d+", cleaned):
        return int(cleaned)
    m_num = re.search(r"(\d+)\s*(?:羽|個体|検体)", cleaned)
    if m_num:
        return int(m_num.group(1))
    return None


def extract_subtype(ha_subtype: str, final_result: str) -> str:
    """最終判定・HA亜型から表示用の亜型文字列を組み立てる"""
    if final_result and not is_empty_or_dash(final_result) and final_result != "検査中":
        m = re.search(r"(H\d+N\d+亜型)", final_result)
        if m:
            return m.group(1)
        if "NA亜型確定不可" in final_result:
            return f"{ha_subtype or 'H5亜型'}（NA亜型確定不可）"
        return final_result
    if ha_subtype and not is_empty_or_dash(ha_subtype):
        if final_result == "検査中":
            return f"{ha_subtype}（最終判定検査中）"
        return ha_subtype
    return "不明"


def compute_data_hash(data: dict) -> str:
    """発行データの内容（updated_at・checked_atを除く）から一意なSHA-256識別子を算出する"""
    canonical = {
        "pref_updated_at": data.get("pref_updated_at"),
        "moe_as_of": data.get("moe_as_of"),
        "pref_source": data.get("pref_source"),
        "moe_source_pdf": data.get("moe_source_pdf"),
        "total_records": data.get("total_records"),
        "records": data.get("records"),
    }
    raw = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def municipal_key(name: str) -> str:
    """市町村名を突合用のキーに正規化する（郡名除去・末尾の市町村町村除去）"""
    n = normalize_text(name)
    n = re.sub(r"^.+?郡", "", n)
    n = re.sub(r"(市|町|村)$", "", n)
    return n


def normalize_date(text: str) -> str:
    """『12月9日』『12/9』等を 『MM-DD』 に正規化（年が明けたら次年とみなす）"""
    n = normalize_text(text)
    m = re.search(r"(\d{1,2})\s*[/月]\s*(\d{1,2})", n)
    if not m:
        return ""
    return f"{int(m.group(1)):02d}-{int(m.group(2)):02d}"


def date_order_key(text: str, season_start_year: int) -> tuple:
    """日付文字列をシーズン内で比較可能なタプルにする（11月をシーズン起点とする）"""
    nd = normalize_date(text)
    if not nd:
        return (0, 0)
    month, day = (int(x) for x in nd.split("-"))
    year = season_start_year + 1 if month < 11 else season_start_year
    return (year, month * 100 + day)
