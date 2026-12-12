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

# シーズン開始月（岩手県ページ注記「概ね9月頃をシーズン開始としています」）
SEASON_START_YEAR = 2026
SEASON_START_MONTH = 9


def normalize_text(text: str | None) -> str:
    """全角英数・部首文字・スペース・改行を正規化して整形する"""
    if not text:
        return ""
    text = text.translate(CJK_RADICAL_TRANSLATION)
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"\s+", " ", text).strip()


def compact_text(text: str | None) -> str:
    """正規化の上、空白類を全て除去する（改行由来の不要な空白を詰める）"""
    return re.sub(r"\s+", "", normalize_text(text))


def is_empty_or_dash(value: str) -> bool:
    return not value or value in DASH_CHARS


def season_year_for_month(month: int, season_start_year: int = SEASON_START_YEAR) -> int:
    """月がシーズン開始月（9月）以降なら初年度、前なら翌年の年を返す"""
    return season_start_year if month >= SEASON_START_MONTH else season_start_year + 1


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


def _strip_time_fields(obj):
    """ハッシュ算出対象から時刻系メタ（checked_at/updated_at/fetched_at）を除去する"""
    if isinstance(obj, dict):
        return {
            k: _strip_time_fields(v)
            for k, v in obj.items()
            if k not in ("checked_at", "updated_at", "fetched_at")
        }
    if isinstance(obj, list):
        return [_strip_time_fields(v) for v in obj]
    return obj


def compute_data_hash(data: dict) -> str:
    """データ実質内容（meta.checked_at・meta.updated_at・各レコードのfetched_atを除く）からSHA-256を算出する

    「データ変化なし・checked_atのみ更新」と「実質データ変化」を正しく区別できる。
    """
    canonical = _strip_time_fields(data)
    raw = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def municipal_key(name: str) -> str:
    """市町村名を突合用のキーに正規化する（郡名除去・末尾の市町村町村除去）"""
    n = normalize_text(name)
    n = re.sub(r"^.+?郡", "", n)
    n = re.sub(r"(市|町|村)$", "", n)
    return n


def normalize_case_label(text: str) -> str:
    """事例番号ラベルを正規化する（改行由来の空白を除去: 「疑い 事例」->「疑い事例」, 「59 例目」->「59例目」）"""
    return compact_text(text)


def normalize_date(
    text: str | None,
    season_start_year: int = SEASON_START_YEAR,
) -> str:
    """『12月9日』『12/9』『1/6予定』『令和8年12月9日』等から『MM-DD』を取り出す（後方互換）"""
    iso = normalize_date_iso(text, season_start_year)
    return iso[5:] if iso else ""


def normalize_date_iso(
    text: str | None,
    season_start_year: int = SEASON_START_YEAR,
) -> str:
    """『12月9日』『12/9』『1/6予定』『令和8年12月9日』等から『YYYY-MM-DD』を取り出す

    西暦年・令和年が書かれていればそれを優先する。書かれていなければ
    シーズン開始月（9月）を境界に初年度/翌年を推定する（12月->初年度、1月->翌年）。
    日付を取り出せなければ空文字を返す（推測で埋めない）。
    """
    compact = compact_text(text)
    if not compact:
        return ""
    m = re.search(r"(\d{1,2})\s*[/月]\s*(\d{1,2})\s*日?", compact)
    if not m:
        return ""
    month, day = int(m.group(1)), int(m.group(2))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return ""
    year = None
    my = re.search(r"(?<!\d)(20\d{2})\s*年", compact)
    if my:
        year = int(my.group(1))
    else:
        mr = re.search(r"令和\s*(\d+)\s*年", compact)
        if mr:
            year = 2018 + int(mr.group(1))
    if year is None:
        year = season_year_for_month(month, season_start_year)
    try:
        return f"{year:04d}-{month:02d}-{day:02d}"
    except (ValueError, OverflowError):
        return ""


def date_order_key(mmdd: str, season_start_year: int = SEASON_START_YEAR) -> tuple[int, int]:
    """『MM-DD』をシーズン順にソート可能なキーに変換する（9月開始: 9月=0, 1月=4, ...）"""
    m = re.search(r"(\d{1,2})\s*[/月-]\s*(\d{1,2})", normalize_text(mmdd))
    if not m:
        return (99, 0)
    month, day = int(m.group(1)), int(m.group(2))
    order = (month - SEASON_START_MONTH) % 12
    return (order, day)


def display_date(iso_or_md: str) -> str:
    """『YYYY-MM-DD』『MM-DD』を『12月9日』形式の表示用文字列にする"""
    s = compact_text(iso_or_md)
    m = re.fullmatch(r"(?:(\d{4})[-/])?(\d{1,2})[-/](\d{1,2})", s)
    if not m:
        return normalize_text(iso_or_md)
    return f"{int(m.group(2))}月{int(m.group(3))}日"
