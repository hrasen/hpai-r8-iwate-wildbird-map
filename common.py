"""Common constants, normalization, date parsing, and Iwate 33-municipality helpers."""

from __future__ import annotations

import json
import os
import re
import tempfile
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# Primary source URLs
IWATE_PREF_URL = (
    "https://www.pref.iwate.jp/kurashikankyou/shizen/yasei/1049896/1102666.html"
)
MOE_INDEX_URL = "https://www.env.go.jp/nature/dobutsu/bird_flu/"

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
REQUEST_HEADERS = {
    "User-Agent": BROWSER_USER_AGENT,
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
}

JST = timezone(timedelta(hours=9))
SEASON_START_YEAR = 2026

DASH_CHARS = {"ー", "―", "—", "−", "-", "─", "ｰ", "－", "–", "‐"}

# Non-bird specimen keywords (shared across species-optional parsing and display unit handling)
NON_BIRD_SAMPLE_KEYWORDS = (
    "環境試料",
    "環境水",
    "水",
    "糞便",
    "ふん便",
    "フン",
)

STATUS_CONFIRMED = "confirmed"
STATUS_PENDING = "pending"
STATUS_NEGATIVE = "negative"

STATUS_LABELS = {
    STATUS_CONFIRMED: "高病原性確定",
    STATUS_PENDING: "検査中・疑い",
    STATUS_NEGATIVE: "陰性・判定不能",
}

STATUS_PRIORITY = {
    STATUS_CONFIRMED: 3,
    STATUS_PENDING: 2,
    STATUS_NEGATIVE: 1,
}

# CJK Radicals Supplement / Kangxi Radicals that NFKC may not normalize to Jouyou kanji
CJK_RADICAL_TRANSLATION = str.maketrans(
    {
        "\u2ed1": "長",  # ⻑
        "\u2ed8": "青",  # ⻘
        "\u2ee4": "鬼",  # ⻤
        "\u2ee8": "麦",  # ⻨
        "\u2ee9": "黄",  # ⻩
        "\u2eeb": "斉",  # ⻫
        "\u2eed": "歯",  # ⻭
        "\u2eef": "竜",  # ⻯
        "\u2ef2": "亀",  # ⻲
        "\u2ef3": "亀",  # ⻳
        "\u2f26": "子",  # ⼦
        "\u2f3f": "手",  # ⼿
        "\u2f47": "日",  # ⽇
        "\u2f63": "生",  # ⽣
        "\u2f6c": "目",  # ⽬
        "\u2fbc": "高",  # ⾼
        "\u2fc3": "鳥",  # ⿃
    }
)

# Official 33 municipalities of Iwate Prefecture (JIS X 0402 / N03-2023)
IWATE_MUNICIPALITIES: dict[str, str] = {
    "03201": "盛岡市",
    "03202": "宮古市",
    "03203": "大船渡市",
    "03205": "花巻市",
    "03206": "北上市",
    "03207": "久慈市",
    "03208": "遠野市",
    "03209": "一関市",
    "03210": "陸前高田市",
    "03211": "釜石市",
    "03213": "二戸市",
    "03214": "八幡平市",
    "03215": "奥州市",
    "03216": "滝沢市",
    "03301": "雫石町",
    "03302": "葛巻町",
    "03303": "岩手町",
    "03321": "紫波町",
    "03322": "矢巾町",
    "03366": "西和賀町",
    "03381": "金ケ崎町",
    "03402": "平泉町",
    "03441": "住田町",
    "03461": "大槌町",
    "03482": "山田町",
    "03483": "岩泉町",
    "03484": "田野畑村",
    "03485": "普代村",
    "03501": "軽米町",
    "03503": "野田村",
    "03506": "九戸村",
    "03507": "洋野町",
    "03524": "一戸町",
}

MUNICIPALITY_NAME_TO_CODE: dict[str, str] = {
    name: code for code, name in IWATE_MUNICIPALITIES.items()
}

# Accepted spelling variants (e.g. small ヶ vs regular ケ)
MUNICIPALITY_ALIASES: dict[str, str] = {
    "金ヶ崎町": "金ケ崎町",
}


def now_jst() -> datetime:
    return datetime.now(JST)


def now_jst_iso() -> str:
    return now_jst().replace(microsecond=0).isoformat()


def normalize_text(text: str | None) -> str:
    """Normalize CJK radicals, NFKC width/compatibility forms, and collapse whitespace."""
    if not text:
        return ""
    s = str(text).replace("\u00a0", " ").translate(CJK_RADICAL_TRANSLATION)
    s = unicodedata.normalize("NFKC", s)
    return re.sub(r"\s+", " ", s).strip()


def normalize_compact(text: str | None) -> str:
    """Normalize text and remove all whitespace (e.g. '疑い\\n事例' -> '疑い事例')."""
    return re.sub(r"\s+", "", normalize_text(text))


def is_empty_or_dash(text: str | None) -> bool:
    s = normalize_compact(text)
    if not s:
        return True
    return all(ch in DASH_CHARS for ch in s)


def is_non_bird_sample_type(sample_type: str | None) -> bool:
    """Return True if sample_type denotes a non-bird specimen (e.g. environmental water, feces)."""
    s = normalize_compact(sample_type)
    if not s:
        return False
    return any(kw in s for kw in NON_BIRD_SAMPLE_KEYWORDS)


def normalize_municipality(raw: str) -> tuple[str, str]:
    """Resolve an Iwate municipality name to (official_name, 5-digit code)."""
    s = normalize_compact(raw)
    if s.startswith("岩手県"):
        s = s[len("岩手県") :]
    # Strip district prefix (e.g., 岩手郡雫石町 -> 雫石町, 胆沢郡金ケ崎町 -> 金ケ崎町)
    s = re.sub(r"^[^市町村]+郡", "", s)
    s = MUNICIPALITY_ALIASES.get(s, s)
    if s in MUNICIPALITY_NAME_TO_CODE:
        return s, MUNICIPALITY_NAME_TO_CODE[s]
    raise ValueError(f"岩手県33市町村に一致しない市町村名です: {raw!r} (正規化後: {s!r})")


def reiwa_to_western(reiwa_year: int) -> int:
    return 2018 + reiwa_year


def resolve_season_date(raw: str | None, season_start_year: int = SEASON_START_YEAR) -> str:
    """Parse Japanese date strings into YYYY-MM-DD using season year resolution.

    Months 9-12 map to season_start_year (2026); months 1-8 map to season_start_year + 1 (2027),
    unless an explicit Western or Reiwa year is provided.
    """
    if is_empty_or_dash(raw):
        return ""
    s = normalize_text(raw)

    # ISO YYYY-MM-DD or YYYY/MM/DD
    m = re.search(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return f"{y:04d}-{mo:02d}-{d:02d}"

    # Reiwa era: 令和8年12月10日 or R8.12.10
    m = re.search(r"令和\s*(\d+|元)\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", s)
    if m:
        ry = 1 if m.group(1) == "元" else int(m.group(1))
        y = reiwa_to_western(ry)
        mo, d = int(m.group(2)), int(m.group(3))
        return f"{y:04d}-{mo:02d}-{d:02d}"

    # M/D or M月D日
    m = re.search(r"(\d{1,2})\s*(?:/|月)\s*(\d{1,2})\s*日?", s)
    if m:
        mo, d = int(m.group(1)), int(m.group(2))
        if not (1 <= mo <= 12 and 1 <= d <= 31):
            return ""
        y = season_start_year if mo >= 9 else season_start_year + 1
        return f"{y:04d}-{mo:02d}-{d:02d}"

    return ""


def format_month_day(iso_date: str) -> str:
    """Format YYYY-MM-DD as 'M月D日'."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", iso_date or "")
    if not m:
        return iso_date or ""
    return f"{int(m.group(2))}月{int(m.group(3))}日"


def parse_zone_lifted(
    raw: str | None,
    season_start_year: int = SEASON_START_YEAR,
    default_lifted_if_date_only: bool = False,
) -> dict[str, str]:
    """Parse surveillance zone lift cell into structured fields without losing dates/notes.

    Examples:
      '1/6予定' -> lifted_date='2027-01-06', lifted_status='予定', lifted_display='1月6日予定'
      '12/11解除' -> lifted_date='2026-12-11', lifted_status='解除', lifted_display='12月11日解除'
      '' -> all empty strings
    """
    if is_empty_or_dash(raw):
        return {
            "lifted_raw": "",
            "lifted_date": "",
            "lifted_status": "",
            "lifted_display": "",
        }
    cleaned = normalize_text(raw)
    # Remove spaces around Japanese parens/text for clean display
    compact = re.sub(r"\s+", "", cleaned)
    lifted_date = resolve_season_date(compact, season_start_year=season_start_year)

    if "予定" in compact:
        status = "予定"
    elif "解除" in compact:
        status = "解除"
    elif lifted_date and default_lifted_if_date_only:
        status = "解除"
    else:
        status = ""

    # Preserve any parenthetical note (e.g. '（野鳥14例目と重複）')
    note_match = re.search(r"[（(]([^）)]+)[）)]", compact)
    note_suffix = f"（{note_match.group(1)}）" if note_match else ""

    if lifted_date:
        display = f"{format_month_day(lifted_date)}{status}{note_suffix}"
    else:
        display = compact

    return {
        "lifted_raw": compact,
        "lifted_date": lifted_date,
        "lifted_status": status,
        "lifted_display": display,
    }


def parse_positive_count(raw: str | None) -> int | None:
    """Extract positive bird/sample count integer from strings like '1', '2羽', '6検体(うち1検体で検出)'."""
    if is_empty_or_dash(raw):
        return None
    s = normalize_text(raw).replace(",", "")
    m_det = re.search(r"うち\s*(\d+)\s*(?:検体|羽|個体)\s*で?\s*検出", s)
    if m_det:
        return int(m_det.group(1))
    if re.fullmatch(r"\d+", s):
        return int(s)
    m_num = re.search(r"(\d+)\s*(?:羽|個体|検体)", s)
    if m_num:
        return int(m_num.group(1))
    m_any = re.search(r"\d+", s)
    if m_any:
        return int(m_any.group(0))
    return None


def atomic_write_text(path: Path, content: str) -> None:
    """Atomically write UTF-8 text file via temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, payload: Any) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(path, text)
