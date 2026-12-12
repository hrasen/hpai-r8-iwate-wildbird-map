"""Automated backend & pipeline verification suite for Iwate wildbird HPAI map.

Runs all scenarios in isolated temporary directories (%TEMP%) without modifying
production files in the repository.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import common  # noqa: E402
import iwate_monitor  # noqa: E402
import iwate_parse  # noqa: E402

PRIMARY_PREF_HTML = Path(
    r"C:\Users\hiaki isikawa\.orca\bots\chibi\iwate-wildbird-2026\iwate_1102666_20261211.html"
)
PRIMARY_MOE_PDF = Path(
    r"C:\Users\hiaki isikawa\.orca\bots\chibi\iwate-wildbird-2026\moe_r8_wildbird_20261211.pdf"
)


def make_pref_html(updated_str: str, rows_html: str, headers: tuple[str, ...] | None = None) -> str:
    hdrs = headers or iwate_parse.IWATE_EXPECTED_HEADERS
    ths = "".join(f'<th scope="col">{h}</th>' for h in hdrs)
    return f"""<!DOCTYPE html><html lang="ja"><body>
    <p class="update"><span class="idnumber">ページ番号1102666</span> 更新日 {updated_str}</p>
    <table class="w100"><thead><tr>{ths}</tr></thead><tbody>{rows_html}</tbody></table>
    </body></html>"""


def pref_row_html(
    no: str,
    date: str,
    muni: str,
    species: str,
    count: str,
    rapid: str,
    gene: str,
    patho: str,
    des: str,
    lift: str,
) -> str:
    return (
        f"<tr><td>{no}</td><td>{date}</td><td>{muni}</td><td>{species}</td>"
        f"<td>{count}</td><td>{rapid}</td><td>{gene}</td><td>{patho}</td>"
        f"<td><p>指定：{des}</p><p>解除：{lift}</p></td></tr>"
    )


def make_mock_pdf_from_rows(rows: list[list[str]]) -> MagicMock:
    header1 = ["令和８（2026）年シーズンの野⿃の⿃インフルエンザ発⽣状況"] + [""] * 16
    header2 = [
        "野⿃国内\n○例⽬",
        "回収⽇\n採取⽇",
        "都道府県",
        "都道府県内\n○例⽬",
        "市町村",
        "検体の種類",
        "種名",
        "国内希少\n野⽣動植物種",
        "陽性個体数",
        "結果",
        "結果判明⽇",
        "HA亜型",
        "病原性",
        "結果判明⽇",
        "最終判定",
        "指定⽇",
        "解除⽇",
    ]
    page = MagicMock()
    page.extract_tables.return_value = [[header1, header2] + rows]
    pdf_ctx = MagicMock()
    pdf_ctx.pages = [page]
    pdf_ctx.__enter__.return_value = pdf_ctx
    pdf_ctx.__exit__.return_value = False
    return pdf_ctx


def snapshot_bytes(work_dir: Path) -> dict[str, bytes]:
    snap = {}
    for name in (
        iwate_monitor.DATA_JSON_NAME,
        iwate_monitor.OUTPUT_HTML_NAME,
        iwate_monitor.STATE_JSON_NAME,
    ):
        p = work_dir / name
        snap[name] = p.read_bytes() if p.exists() else b""
    return snap


def test_1_primary_sources(tmp: Path) -> None:
    """(1) Primary source copies: exact Morioka case values, no guessing, negative rows counted."""
    assert PRIMARY_PREF_HTML.exists(), f"Missing {PRIMARY_PREF_HTML}"
    assert PRIMARY_MOE_PDF.exists(), f"Missing {PRIMARY_MOE_PDF}"

    w = tmp / "t1"
    w.mkdir()
    res = iwate_monitor.run_monitor(
        work_dir=w,
        pref_html_path=PRIMARY_PREF_HTML,
        moe_pdf_path=PRIMARY_MOE_PDF,
        moe_as_of_override="12月11日現在",
        moe_pdf_url_override="https://www.env.go.jp/content/000438579.pdf",
        force=True,
    )
    meta = res["meta"]
    cases = res["cases"]
    assert meta["pref_updated_label"] == "令和8年12月10日更新"
    assert meta["moe_as_of_label"] == "12月11日現在"
    assert meta["moe_total_national_rows"] >= 60, f"Unexpected national rows: {meta['moe_total_national_rows']}"
    assert len(cases) == 1

    c = cases[0]
    assert c["collection_date"] == "2026-12-09"
    assert c["municipality"] == "盛岡市"
    assert c["municipality_code"] == "03201"
    assert c["sample_type"] == "衰弱野鳥"
    assert c["species"] == "オオハクチョウ"
    assert c["is_rare_species"] is False
    assert c["positive_count"] == 1
    assert c["rapid_test_result"] == "簡易陽性"
    assert c["rapid_test_date"] == "2026-12-10"
    assert c["ha_subtype"] == "検査中"
    assert c["gene_pathogenicity"] == "検査中"
    assert c["final_result"] == "検査中"
    assert c["pref_raw"]["gene_test_result"] == ""
    assert c["pref_raw"]["pathogenicity_result"] == ""
    assert c["pref_raw"]["zone_lifted_raw"] == ""
    assert c["zone_designated"] == "2026-12-10"
    assert c["zone_lifted_date"] == "2027-01-06"
    assert c["zone_lifted_status"] == "予定"
    assert c["zone_lifted_display"] == "1月6日予定"
    assert c["pref_no"] == "1"
    assert c["status"] == common.STATUS_PENDING
    assert c["pref_listed"] is True
    assert c["pref_removed"] is False
    assert c["discrepancies"] == {}
    print("[PASS] (1) Primary source copies parsed & reconciled accurately (Morioka 1 case, no guessing)")


def test_2_geojson_33_municipalities() -> None:
    """(2) All 33 Iwate municipalities GeoJSON validation & template source attribution."""
    gj = iwate_monitor.load_and_validate_geojson(ROOT / iwate_monitor.GEOJSON_NAME)
    assert len(gj["features"]) == 33
    for ft in gj["features"]:
        assert ft["geometry"]["type"] in ("Polygon", "MultiPolygon")
        assert ft["geometry"]["coordinates"]
    tpl = (ROOT / iwate_monitor.TEMPLATE_HTML_NAME).read_text(encoding="utf-8")
    assert "国土数値情報" in tpl and "N03-2023" in tpl
    assert "国土地理院" in tpl
    assert "L.circle(" not in tpl, "Template must never draw L.circle for surveillance zones"
    print("[PASS] (2) All 33 Iwate municipalities GeoJSON & source attributions verified")


def test_3_new_cases_added(tmp: Path) -> None:
    """(3) New cases added (another municipality + 2nd Morioka case -> 3 cases, 2 munis, sorted)."""
    w = tmp / "t3"
    w.mkdir()
    pref_html = make_pref_html(
        "令和8年12月15日",
        pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", "")
        + pref_row_html("2", "12月12日", "一関市", "ハシブトガラス", "2", "陽性", "", "", "12月13日", "")
        + pref_row_html("3", "12月14日", "盛岡市", "マガモ", "1", "陽性", "", "", "12月15日", ""),
    )
    pref_path = w / "pref.html"
    pref_path.write_text(pref_html, encoding="utf-8")
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    mock_pdf = make_mock_pdf_from_rows(
        [
            ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"],
            ["疑い\n事例", "12/12", "岩⼿県", "疑い\n事例", "一関市", "死亡野⿃", "ハシブトガラス", "ー", "2", "簡易陽性", "12/13", "検査中", "検査中", "検査中", "検査中", "12/13", "1/9予定"],
            ["疑い\n事例", "12/14", "岩⼿県", "疑い\n事例", "盛岡市", "死亡野⿃", "マガモ", "ー", "1", "簡易陽性", "12/15", "検査中", "検査中", "検査中", "検査中", "12/15", "1/11予定"],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf):
        res = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_path, moe_pdf_path=dummy_pdf, moe_as_of_override="12月15日現在"
        )
    cases = res["cases"]
    assert len(cases) == 3
    assert res["meta"]["summary"]["detected_municipalities"] == 2
    assert [c["collection_date"] for c in cases] == ["2026-12-09", "2026-12-12", "2026-12-14"]
    assert [c["municipality"] for c in cases] == ["盛岡市", "一関市", "盛岡市"]
    print("[PASS] (3) New cases added (3 cases across 2 municipalities, date-sorted)")


def test_4_promotion_to_confirmed(tmp: Path) -> None:
    """(4) Pending -> confirmed promotion (domestic #60, pref #1, H5N1 high-path, no duplicate)."""
    w = tmp / "t4"
    w.mkdir()
    # Initial pending run
    iwate_monitor.run_monitor(
        work_dir=w,
        pref_html_path=PRIMARY_PREF_HTML,
        moe_pdf_path=PRIMARY_MOE_PDF,
        moe_as_of_override="12月11日現在",
    )
    # Promoted run
    pref_html = make_pref_html(
        "令和8年12月14日",
        pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
    )
    pref_path = w / "pref.html"
    pref_path.write_text(pref_html, encoding="utf-8")
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    mock_pdf = make_mock_pdf_from_rows(
        [
            ["60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf):
        res = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_path, moe_pdf_path=dummy_pdf, moe_as_of_override="12月14日現在"
        )
    cases = res["cases"]
    assert len(cases) == 1, f"Duplicate created: {len(cases)}"
    c = cases[0]
    assert c["status"] == common.STATUS_CONFIRMED
    assert c["moe_case_no"] == 60
    assert c["moe_pref_case_no"] == 1
    assert c["pref_no"] == "1"
    assert c["final_result"] == "H5N1亜型高病原性"
    assert c["is_rare_species"] is False
    print("[PASS] (4) Pending -> confirmed promotion (domestic #60, no duplication)")


def test_5_negative_and_pref_removed(tmp: Path) -> None:
    """(5) Pending -> negative (MOE '－') & removed from Pref table: kept with pref_removed=True."""
    w = tmp / "t5"
    w.mkdir()
    iwate_monitor.run_monitor(
        work_dir=w,
        pref_html_path=PRIMARY_PREF_HTML,
        moe_pdf_path=PRIMARY_MOE_PDF,
        moe_as_of_override="12月11日現在",
    )
    # Pref removes the row because gene test turned negative
    pref_html = make_pref_html("令和8年12月13日", "")
    pref_path = w / "pref.html"
    pref_path.write_text(pref_html, encoding="utf-8")
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    mock_pdf = make_mock_pdf_from_rows(
        [
            [
                "－",
                "12/9",
                "岩⼿県",
                "－",
                "盛岡市",
                "衰弱野⿃",
                "オオハクチョウ",
                "ー",
                "1",
                "簡易陽性",
                "12/10",
                "陰性",
                "陰性（⾼病原性でない、その他⿃インフルエンザウイルス）",
                "12/13",
                "陰性（⾼病原性でない、その他⿃インフルエンザウイルス）",
                "12/10",
                "12/13解除",
            ],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf):
        res = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_path, moe_pdf_path=dummy_pdf, moe_as_of_override="12月13日現在"
        )
    cases = res["cases"]
    assert len(cases) == 1
    c = cases[0]
    assert c["status"] == common.STATUS_NEGATIVE
    assert c["pref_listed"] is False
    assert c["pref_removed"] is True
    assert c["pref_no"] == "1"
    assert c["zone_lifted_date"] == "2026-12-13"
    assert c["zone_lifted_status"] == "解除"
    assert c["zone_lifted_display"] == "12月13日解除"
    print("[PASS] (5) Negative transition & Pref table removal preserved (pref_removed=True, pref_no=1)")


def test_6_discrepancies(tmp: Path) -> None:
    """(6) Discrepancies between Pref and MOE preserved and rendered with source labels."""
    w = tmp / "t6"
    w.mkdir()
    pref_html = make_pref_html(
        "令和8年12月12日",
        pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "2", "陽性", "", "", "12月10日", "1月5日予定"),
    )
    pref_path = w / "pref.html"
    pref_path.write_text(pref_html, encoding="utf-8")
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    mock_pdf = make_mock_pdf_from_rows(
        [
            ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "○", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf):
        res = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_path, moe_pdf_path=dummy_pdf, moe_as_of_override="12月12日現在"
        )
    c = res["cases"][0]
    assert c["is_rare_species"] is True
    assert "positive_count" in c["discrepancies"]
    assert "zone_lifted" in c["discrepancies"]
    assert c["discrepancies"]["positive_count"]["pref"] == "2羽"
    assert c["discrepancies"]["positive_count"]["moe"] == "1羽"
    assert c["pref_raw"]["positive_count"] == 2
    assert c["moe_raw"]["positive_count"] == 1
    html_out = (w / iwate_monitor.OUTPUT_HTML_NAME).read_text(encoding="utf-8")
    assert "県公表" in html_out and "環境省公表" in html_out
    print("[PASS] (6) Pref vs MOE discrepancies recorded & rendered with source labels")


def test_7_manual_overrides_preserved(tmp: Path) -> None:
    """(7) manual_overrides.json merged across updates and file itself never modified."""
    w = tmp / "t7"
    w.mkdir()
    manual_path = w / iwate_monitor.MANUAL_OVERRIDES_NAME
    manual_content = json.dumps(
        {
            "_comment": "test manual override",
            "cases": {
                "pref:1": {
                    "note": "県庁発表資料で回収地点は盛岡市内と確認済み。",
                    "links": [{"label": "岩手県報道発表", "url": "https://www.pref.iwate.jp/example.pdf"}],
                    "verified_at": "2026-12-11",
                }
            },
        },
        ensure_ascii=False,
        indent=2,
    )
    manual_path.write_text(manual_content, encoding="utf-8")
    orig_bytes = manual_path.read_bytes()

    for _ in range(2):
        res = iwate_monitor.run_monitor(
            work_dir=w,
            pref_html_path=PRIMARY_PREF_HTML,
            moe_pdf_path=PRIMARY_MOE_PDF,
            moe_as_of_override="12月11日現在",
        )
        c = res["cases"][0]
        assert c["manual"] is not None
        assert c["manual"]["note"] == "県庁発表資料で回収地点は盛岡市内と確認済み。"
        assert c["manual"]["links"][0]["url"] == "https://www.pref.iwate.jp/example.pdf"
        assert manual_path.read_bytes() == orig_bytes, "manual_overrides.json was modified!"
    print("[PASS] (7) manual_overrides.json preserved across runs without modification")


def test_8_failsafes(tmp: Path) -> None:
    """(8) Strict fail-safe: HTTP 500, header shift, corrupt/empty PDF, missing confirmed case."""
    w = tmp / "t8"
    w.mkdir()

    # Seed with a confirmed case
    pref_ok = w / "pref_ok.html"
    pref_ok.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")
    mock_confirmed = make_mock_pdf_from_rows(
        [
            ["60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_confirmed):
        iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_ok, moe_pdf_path=dummy_pdf, moe_as_of_override="12月14日現在"
        )
    before = snapshot_bytes(w)

    # 8a: Pref HTTP 500
    resp500 = MagicMock()
    resp500.raise_for_status.side_effect = requests.HTTPError("500 Server Error")
    with patch("iwate_monitor.requests.get", return_value=resp500):
        rc = iwate_monitor.main(["--work-dir", str(w)])
        assert rc != 0
        assert snapshot_bytes(w) == before

    # 8b: MOE HTTP 500
    with patch("iwate_monitor.requests.get", return_value=resp500):
        rc = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_ok)])
        assert rc != 0
        assert snapshot_bytes(w) == before

    # 8c: HTML header structure change
    pref_bad_hdr = w / "pref_bad_hdr.html"
    pref_bad_hdr.write_text(
        make_pref_html("令和8年12月14日", "", headers=("番号", "日付", "場所")),
        encoding="utf-8",
    )
    rc = iwate_monitor.main(
        ["--work-dir", str(w), "--pref-html", str(pref_bad_hdr), "--moe-pdf", str(PRIMARY_MOE_PDF)]
    )
    assert rc != 0
    assert snapshot_bytes(w) == before

    # 8d: Corrupt PDF
    bad_pdf = w / "corrupt.pdf"
    bad_pdf.write_bytes(b"NOT A REAL PDF FILE")
    rc = iwate_monitor.main(
        ["--work-dir", str(w), "--pref-html", str(pref_ok), "--moe-pdf", str(bad_pdf)]
    )
    assert rc != 0
    assert snapshot_bytes(w) == before

    # 8e: Empty PDF
    empty_pdf = w / "empty.pdf"
    empty_pdf.write_bytes(b"")
    rc = iwate_monitor.main(
        ["--work-dir", str(w), "--pref-html", str(pref_ok), "--moe-pdf", str(empty_pdf)]
    )
    assert rc != 0
    assert snapshot_bytes(w) == before

    # 8f: Disappearance of existing confirmed case (PDF has national rows, but Iwate #60 vanished)
    mock_missing = make_mock_pdf_from_rows(
        [
            ["1例⽬", "11/2", "秋⽥県", "1例⽬", "由利本荘市", "死亡野⿃", "ハシブトガラス", "ー", "2", "ー", "ー", "H5亜型", "H5亜型⾼病原性", "11/6", "H5N1亜型⾼病原性", "11/6", "12/12予定"],
        ]
    )
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月15日", ""), encoding="utf-8")
    with patch("iwate_parse.pdfplumber.open", return_value=mock_missing):
        rc = iwate_monitor.main(
            ["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)]
        )
        assert rc != 0
        assert snapshot_bytes(w) == before

    print("[PASS] (8) All 6 fail-safe scenarios exited non-zero and kept outputs byte-identical")


def test_9_checked_at_only_update(tmp: Path) -> None:
    """(9) No-change re-run updates checked_at everywhere while preserving updated_at."""
    w = tmp / "t9"
    w.mkdir()
    r1 = iwate_monitor.run_monitor(
        work_dir=w,
        pref_html_path=PRIMARY_PREF_HTML,
        moe_pdf_path=PRIMARY_MOE_PDF,
        moe_as_of_override="12月11日現在",
    )
    t1_updated = r1["meta"]["updated_at"]
    t1_checked = r1["meta"]["checked_at"]

    time.sleep(1.1)

    r2 = iwate_monitor.run_monitor(
        work_dir=w,
        pref_html_path=PRIMARY_PREF_HTML,
        moe_pdf_path=PRIMARY_MOE_PDF,
        moe_as_of_override="12月11日現在",
    )
    assert r2["changed"] is False
    assert r2["meta"]["updated_at"] == t1_updated, "updated_at changed on no-op run"
    assert r2["meta"]["checked_at"] != t1_checked, "checked_at was not updated"

    state = json.loads((w / iwate_monitor.STATE_JSON_NAME).read_text(encoding="utf-8"))
    data = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    html = (w / iwate_monitor.OUTPUT_HTML_NAME).read_text(encoding="utf-8")
    assert state["checked_at"] == r2["meta"]["checked_at"]
    assert data["meta"]["checked_at"] == r2["meta"]["checked_at"]
    assert r2["meta"]["checked_at"] in html
    assert state["updated_at"] == t1_updated
    print("[PASS] (9) No-change re-run updated checked_at only across JSON, HTML, and state")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="iwate-verify-"))
    try:
        test_1_primary_sources(tmp)
        test_2_geojson_33_municipalities()
        test_3_new_cases_added(tmp)
        test_4_promotion_to_confirmed(tmp)
        test_5_negative_and_pref_removed(tmp)
        test_6_discrepancies(tmp)
        test_7_manual_overrides_preserved(tmp)
        test_8_failsafes(tmp)
        test_9_checked_at_only_update(tmp)
        print("=== ALL 9 BACKEND VERIFICATION SCENARIOS PASSED ===")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
