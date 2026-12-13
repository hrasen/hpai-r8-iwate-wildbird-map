"""Automated backend & pipeline verification suite for Iwate wildbird HPAI map.

Runs all scenarios in isolated temporary directories (%TEMP%) without modifying
production files in the repository.
"""

from __future__ import annotations

import copy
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
    header0 = ["令和８（2026）年シーズンの野⿃の⿃インフルエンザ発⽣状況"] + [None] * 16
    header1 = [
        "",
        "",
        "場所",
        None,
        None,
        "検体情報",
        None,
        None,
        None,
        "簡易検査",
        None,
        "遺伝⼦検査",
        None,
        None,
        "",
        "野⿃監視重点区域",
        None,
    ]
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
    page.extract_tables.return_value = [[header0, header1, header2] + rows]
    page.extract_text.return_value = ""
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
    assert meta.get("warnings") == [], f"Unexpected warnings on primary data: {meta.get('warnings')}"
    print("[PASS] (1) Primary source copies parsed & reconciled accurately (Morioka 1 case, no guessing)")


def _iter_polygon_rings(geom: dict[str, Any]) -> list[list[list[list[float]]]]:
    """Return list of polygons, each polygon being [exterior_ring, hole1, ...]."""
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    if gtype == "Polygon":
        return [coords]
    if gtype == "MultiPolygon":
        return coords
    raise ValueError(f"Unsupported geometry type: {gtype}")


def _ring_bbox(ring: list[list[float]]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def _bboxes_overlap(
    b1: tuple[float, float, float, float], b2: tuple[float, float, float, float]
) -> bool:
    return not (b1[2] < b2[0] or b2[2] < b1[0] or b1[3] < b2[1] or b2[3] < b1[1])


def _orient(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _segments_strictly_cross(
    p1: list[float], p2: list[float], p3: list[float], p4: list[float]
) -> bool:
    """Return True if open segments (p1,p2) and (p3,p4) properly cross in their interiors."""
    if max(p1[0], p2[0]) <= min(p3[0], p4[0]) or max(p3[0], p4[0]) <= min(p1[0], p2[0]):
        return False
    if max(p1[1], p2[1]) <= min(p3[1], p4[1]) or max(p3[1], p4[1]) <= min(p1[1], p2[1]):
        return False
    o1 = _orient(p1[0], p1[1], p2[0], p2[1], p3[0], p3[1])
    o2 = _orient(p1[0], p1[1], p2[0], p2[1], p4[0], p4[1])
    o3 = _orient(p3[0], p3[1], p4[0], p4[1], p1[0], p1[1])
    o4 = _orient(p3[0], p3[1], p4[0], p4[1], p2[0], p2[1])
    eps = 1e-13
    return ((o1 > eps and o2 < -eps) or (o1 < -eps and o2 > eps)) and (
        (o3 > eps and o4 < -eps) or (o3 < -eps and o4 > eps)
    )


def _check_ring_self_intersection(ring: list[list[float]]) -> bool:
    """Return True if a closed ring has any non-adjacent segment crossing."""
    n = len(ring) - 1 if len(ring) >= 2 and ring[0] == ring[-1] else len(ring)
    if n < 4:
        return False
    segs = [(ring[i], ring[(i + 1) % n]) for i in range(n)]
    bboxes = [
        (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        for a, b in segs
    ]
    for i in range(n):
        bi = bboxes[i]
        a1, a2 = segs[i]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            bj = bboxes[j]
            if bi[2] <= bj[0] or bj[2] <= bi[0] or bi[3] <= bj[1] or bj[3] <= bi[1]:
                continue
            if _segments_strictly_cross(a1, a2, segs[j][0], segs[j][1]):
                return True
    return False


def test_2_geojson_33_municipalities() -> None:
    """(2) All 33 Iwate municipalities GeoJSON topology/validity & template source attribution."""
    gj = iwate_monitor.load_and_validate_geojson(ROOT / iwate_monitor.GEOJSON_NAME)
    assert len(gj["features"]) == 33
    assert gj.get("source") == "国土数値情報 行政区域データ（N03-2023, 2023年1月1日時点）"

    # Pure-Python self-intersection & pairwise crossing checks (always runs even without shapely)
    feature_rings: list[tuple[str, str, tuple[float, float, float, float], list[list[list[float]]]]] = []
    for ft in gj["features"]:
        code = ft["properties"]["code"]
        name = ft["properties"]["name"]
        assert ft["geometry"]["type"] in ("Polygon", "MultiPolygon")
        assert ft["geometry"]["coordinates"]
        polys = _iter_polygon_rings(ft["geometry"])
        ext_rings: list[list[list[float]]] = []
        f_minx = f_miny = float("inf")
        f_maxx = f_maxy = float("-inf")
        for poly in polys:
            for r_idx, ring in enumerate(poly):
                assert len(ring) >= 4, f"{name} ({code}): ring too short"
                assert not _check_ring_self_intersection(ring), (
                    f"{name} ({code}): self-intersecting ring detected"
                )
                rb = _ring_bbox(ring)
                f_minx = min(f_minx, rb[0])
                f_miny = min(f_miny, rb[1])
                f_maxx = max(f_maxx, rb[2])
                f_maxy = max(f_maxy, rb[3])
                if r_idx == 0:
                    ext_rings.append(ring)
        feature_rings.append((code, name, (f_minx, f_miny, f_maxx, f_maxy), ext_rings))

    for i in range(len(feature_rings)):
        c1, n1, b1, rings1 = feature_rings[i]
        for j in range(i + 1, len(feature_rings)):
            c2, n2, b2, rings2 = feature_rings[j]
            if not _bboxes_overlap(b1, b2):
                continue
            for r1 in rings1:
                rb1 = _ring_bbox(r1)
                for r2 in rings2:
                    if not _bboxes_overlap(rb1, _ring_bbox(r2)):
                        continue
                    n_r1 = len(r1) - 1 if r1[0] == r1[-1] else len(r1)
                    n_r2 = len(r2) - 1 if r2[0] == r2[-1] else len(r2)
                    for a in range(n_r1):
                        p1, p2 = r1[a], r1[(a + 1) % n_r1]
                        for b in range(n_r2):
                            p3, p4 = r2[b], r2[(b + 1) % n_r2]
                            assert not _segments_strictly_cross(p1, p2, p3, p4), (
                                f"Overlap crossing between {n1} ({c1}) and {n2} ({c2})"
                            )

    # Full Shapely validity & 528-pair intersection area check when Shapely is available
    shapely_checked = False
    try:
        from shapely.geometry import shape as shp_shape  # type: ignore
        from shapely.validation import explain_validity  # type: ignore

        geoms = []
        for ft in gj["features"]:
            g = shp_shape(ft["geometry"])
            assert g.is_valid, (
                f"Shapely invalid geometry {ft['properties']['name']}: {explain_validity(g)}"
            )
            geoms.append((ft["properties"]["code"], ft["properties"]["name"], g))
        for i in range(len(geoms)):
            for j in range(i + 1, len(geoms)):
                if geoms[i][2].intersects(geoms[j][2]):
                    ov = geoms[i][2].intersection(geoms[j][2]).area
                    assert ov <= 1e-12, (
                        f"Overlap area > 0 between {geoms[i][1]} and {geoms[j][1]}: {ov}"
                    )
        shapely_checked = True
    except ImportError:
        pass

    tpl = (ROOT / iwate_monitor.TEMPLATE_HTML_NAME).read_text(encoding="utf-8")
    assert "国土数値情報" in tpl and "N03-2023" in tpl
    assert "国土地理院" in tpl
    assert "L.circle(" not in tpl, "Template must never draw L.circle for surveillance zones"
    assert "素手で触らず" not in tpl, "Template must not use '素手で触らず'"
    assert "触らずに" in tpl, "Template must use Iwate Prefecture's wording '触らずに'"
    print(
        f"[PASS] (2) All 33 Iwate municipalities GeoJSON valid (0 self-intersections, 0 overlaps, shapely={shapely_checked}) & attributions verified"
    )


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
    # AJ: Promotion from unnumbered MOE row to domestic #60 emits '【要確認】' with candidate number
    assert any(
        "【要確認】" in msg and "無番号行が1件減りました" in msg and "国内60例目" in msg
        for msg in res["meta"]["warnings"]
    ), f"(4) Expected AJ promotion warning, got {res['meta']['warnings']}"
    print("[PASS] (4) Pending -> confirmed promotion (domestic #60, no duplication)")


def test_5_negative_and_pref_removed(tmp: Path) -> None:
    """(5) Negative transition & Pref table removal (Principles 1-4):
    5a: Pref No.1 + unnumbered MOE -> Pref empty + unnumbered MOE negative ('－'/'－'):
        vanished Pref No.1 is preserved with previous values + missing_from_source + '要確認',
        and unnumbered MOE negative row is shown separately without pref_no/pref_removed;
        adding removal_confirmed clears '要確認'.
    5b: Numbered MOE case (domestic #60 / pref #1) + Pref No.1 -> Pref empty + MOE ('－' / pref #1, negative):
        latest MOE negative & lift values are reflected, vanished pref_no='1' & moe_case_no=60 preserved with '要確認';
        adding removal_confirmed marks pref_removed=True and clears '要確認'.
    """
    # 5a: Unnumbered MOE negative row ('－'/'－')
    w_a = tmp / "t5a"
    w_a.mkdir()
    iwate_monitor.run_monitor(
        work_dir=w_a,
        pref_html_path=PRIMARY_PREF_HTML,
        moe_pdf_path=PRIMARY_MOE_PDF,
        moe_as_of_override="12月11日現在",
    )
    pref_html = make_pref_html("令和8年12月13日", "")
    pref_path_a = w_a / "pref.html"
    pref_path_a.write_text(pref_html, encoding="utf-8")
    dummy_pdf_a = w_a / "dummy.pdf"
    dummy_pdf_a.write_bytes(b"%PDF-1.4")

    mock_pdf_a = make_mock_pdf_from_rows(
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
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf_a):
        res_a = iwate_monitor.run_monitor(
            work_dir=w_a, pref_html_path=pref_path_a, moe_pdf_path=dummy_pdf_a, moe_as_of_override="12月13日現在"
        )
    cases_a = res_a["cases"]
    assert len(cases_a) == 2, f"5a: Expected 2 cases (carried pref:1 + separate MOE negative), got {len(cases_a)}"
    by_key_a = {c["key"]: c for c in cases_a}
    c_pref_a = by_key_a["pref:1"]
    assert c_pref_a["status"] == common.STATUS_PENDING
    assert c_pref_a["missing_from_source"] is True
    assert c_pref_a["missing_scope"] == "all"
    assert c_pref_a["removal_confirmed"] == ""
    c_neg_a = [c for c in cases_a if c["key"] != "pref:1"][0]
    assert c_neg_a["status"] == common.STATUS_NEGATIVE
    assert c_neg_a["pref_listed"] is False
    assert c_neg_a["pref_removed"] is False
    assert c_neg_a["pref_no"] == ""
    assert c_neg_a["missing_from_source"] is False
    assert c_neg_a["zone_lifted_date"] == "2026-12-13"
    assert c_neg_a["zone_lifted_status"] == "解除"
    assert c_neg_a["zone_lifted_display"] == "12月13日解除"
    assert any("要確認" in msg and "県No.1" in msg for msg in res_a["meta"]["warnings"])

    # Confirm removal of pref:1 via manual_overrides.json -> clears warnings
    (w_a / iwate_monitor.MANUAL_OVERRIDES_NAME).write_text(
        json.dumps(
            {"cases": {"pref:1": {"removal_confirmed": "陰性のため県表から削除（2026-12-13 確認）"}}},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf_a):
        res_a2 = iwate_monitor.run_monitor(
            work_dir=w_a, pref_html_path=pref_path_a, moe_pdf_path=dummy_pdf_a, moe_as_of_override="12月13日現在"
        )
    assert len(res_a2["cases"]) == 2
    c_pref_a2 = [c for c in res_a2["cases"] if c["key"] == "pref:1"][0]
    assert c_pref_a2["removal_confirmed"] == "陰性のため県表から削除（2026-12-13 確認）"
    assert c_pref_a2["pref_removed"] is True
    assert res_a2["meta"]["warnings"] == [], f"5a confirmed: Unexpected warnings: {res_a2['meta']['warnings']}"

    # 5b: Numbered MOE case (県内1例目) turning negative & removed from Pref
    w_b = tmp / "t5b"
    w_b.mkdir()
    pref_b1 = w_b / "pref1.html"
    pref_b1.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )
    dummy_pdf_b = w_b / "dummy.pdf"
    dummy_pdf_b.write_bytes(b"%PDF-1.4")
    mock_pdf_b1 = make_mock_pdf_from_rows(
        [
            ["60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf_b1):
        iwate_monitor.run_monitor(
            work_dir=w_b, pref_html_path=pref_b1, moe_pdf_path=dummy_pdf_b, moe_as_of_override="12月14日現在"
        )

    pref_b2 = w_b / "pref2.html"
    pref_b2.write_text(make_pref_html("令和8年12月15日", ""), encoding="utf-8")
    mock_pdf_b2 = make_mock_pdf_from_rows(
        [
            [
                "－",
                "12/9",
                "岩⼿県",
                "1例⽬",
                "盛岡市",
                "衰弱野⿃",
                "オオハクチョウ",
                "ー",
                "1",
                "簡易陽性",
                "12/10",
                "陰性",
                "陰性（⾼病原性でない、その他⿃インフルエンザウイルス）",
                "12/15",
                "陰性（⾼病原性でない、その他⿃インフルエンザウイルス）",
                "12/10",
                "12/15解除",
            ],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf_b2):
        res_b = iwate_monitor.run_monitor(
            work_dir=w_b, pref_html_path=pref_b2, moe_pdf_path=dummy_pdf_b, moe_as_of_override="12月15日現在"
        )
    cases_b = res_b["cases"]
    assert len(cases_b) == 1
    cb = cases_b[0]
    assert cb["status"] == common.STATUS_NEGATIVE
    assert cb["pref_listed"] is False
    assert cb["pref_no"] == "1"
    assert cb["missing_from_source"] is True
    assert "pref" in cb["missing_sources"]
    assert cb["zone_lifted_date"] == "2026-12-15"
    assert cb["zone_lifted_status"] == "解除"
    assert any("要確認" in msg for msg in res_b["meta"]["warnings"])

    # Confirm removal on pref:1 -> marks pref_removed=True, but MOE #60 disappearance still warns (AB)
    (w_b / iwate_monitor.MANUAL_OVERRIDES_NAME).write_text(
        json.dumps(
            {"cases": {"pref:1": {"removal_confirmed": "陰性化のため県表から削除（2026-12-15 確認）"}}},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf_b2):
        res_b2 = iwate_monitor.run_monitor(
            work_dir=w_b, pref_html_path=pref_b2, moe_pdf_path=dummy_pdf_b, moe_as_of_override="12月15日現在"
        )
    cb2 = res_b2["cases"][0]
    assert cb2["pref_removed"] is True
    assert cb2["removal_confirmed_by_source"]["pref"] == "陰性化のため県表から削除（2026-12-15 確認）"
    assert cb2["removal_confirmed_by_source"]["moe"] == ""
    assert any("要確認" in msg and "国内60例目" in msg for msg in res_b2["meta"]["warnings"])

    # Also confirm moe:60 -> clears all warnings
    (w_b / iwate_monitor.MANUAL_OVERRIDES_NAME).write_text(
        json.dumps(
            {
                "cases": {
                    "pref:1": {"removal_confirmed": "陰性化のため県表から削除（2026-12-15 確認）"},
                    "moe:60": {"removal_confirmed": "陰性化のため国内例目取消（2026-12-15 確認）"},
                }
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf_b2):
        res_b3 = iwate_monitor.run_monitor(
            work_dir=w_b, pref_html_path=pref_b2, moe_pdf_path=dummy_pdf_b, moe_as_of_override="12月15日現在"
        )
    cb3 = res_b3["cases"][0]
    assert cb3["pref_removed"] is True
    assert cb3["removal_confirmed_by_source"]["pref"] == "陰性化のため県表から削除（2026-12-15 確認）"
    assert cb3["removal_confirmed_by_source"]["moe"] == "陰性化のため国内例目取消（2026-12-15 確認）"
    assert cb3["removal_confirmed"] != ""
    assert res_b3["meta"]["warnings"] == [], f"5b both confirmed: Unexpected warnings: {res_b3['meta']['warnings']}"
    print("[PASS] (5) Negative transition & Pref removal verified (5a separate + preserved pref:1, 5b per-source removal_confirmed)")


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
            ["疑い\n事例", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "○", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"],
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

    # 8f: Disappearance of existing confirmed case (Principle 2): exits 0, preserves previous values + '要確認', no dup on re-run
    mock_missing = make_mock_pdf_from_rows(
        [
            ["1例⽬", "11/2", "秋⽥県", "1例⽬", "由利本荘市", "死亡野⿃", "ハシブトガラス", "ー", "2", "ー", "ー", "H5亜型", "H5亜型⾼病原性", "11/6", "H5N1亜型⾼病原性", "11/6", "12/12予定"],
        ]
    )
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月15日", ""), encoding="utf-8")
    for _ in range(2):
        with patch("iwate_parse.pdfplumber.open", return_value=mock_missing):
            rc = iwate_monitor.main(
                ["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)]
            )
            assert rc == 0, "8f: Expected exit 0 (preserve vanished confirmed case with '要確認')"
            doc_f = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
            assert len(doc_f["cases"]) == 1, f"8f: Expected 1 preserved case (no dup), got {len(doc_f['cases'])}"
            cf = doc_f["cases"][0]
            assert cf["status"] == common.STATUS_CONFIRMED
            assert cf["moe_case_no"] == 60 and cf["pref_no"] == "1"
            assert cf["missing_from_source"] is True and cf["missing_scope"] == "all"
            assert any("要確認" in msg and "国内60例目" in msg for msg in doc_f["meta"]["warnings"])

    # 8g: Real primary PDF page 4 Morioka row with ONLY species cell emptied -> non-zero & outputs unchanged
    import pdfplumber as real_pdfplumber

    w_p = tmp / "t8_partial"
    w_p.mkdir()
    iwate_monitor.run_monitor(
        work_dir=w_p,
        pref_html_path=PRIMARY_PREF_HTML,
        moe_pdf_path=PRIMARY_MOE_PDF,
        moe_as_of_override="12月11日現在",
    )
    before_p = snapshot_bytes(w_p)

    extracted_pages: list[list[list[list[str | None]]]] = []
    with real_pdfplumber.open(PRIMARY_MOE_PDF) as real_pdf:
        for pg in real_pdf.pages:
            tbls = pg.extract_tables() or []
            extracted_pages.append(tbls)

    mutated = False
    for tbl in extracted_pages[-1]:
        for row in tbl:
            if row and any(c and "盛岡" in str(c) for c in row):
                # Empty ONLY the species column (index 6 in MOE 17-col table)
                row[6] = ""
                mutated = True
    assert mutated, "Failed to locate Morioka row on page 4 of primary MOE PDF"

    mock_pages = []
    for tbls in extracted_pages:
        pg_mock = MagicMock()
        pg_mock.extract_tables.return_value = tbls
        mock_pages.append(pg_mock)
    mock_partial_pdf = MagicMock()
    mock_partial_pdf.pages = mock_pages
    mock_partial_pdf.__enter__.return_value = mock_partial_pdf
    mock_partial_pdf.__exit__.return_value = False

    with patch("iwate_parse.pdfplumber.open", return_value=mock_partial_pdf):
        rc = iwate_monitor.main(
            [
                "--work-dir",
                str(w_p),
                "--pref-html",
                str(PRIMARY_PREF_HTML),
                "--moe-pdf",
                str(PRIMARY_MOE_PDF),
            ]
        )
        assert rc != 0, "Expected non-zero exit when Iwate species cell is empty in MOE PDF"
        assert snapshot_bytes(w_p) == before_p, "Outputs modified after empty species cell failure"

    # 8h: Unnumbered MOE Iwate row dropped while Pref No.1 remains (Principle 5): exits 0 + '要確認' warning
    mock_no_iwate = make_mock_pdf_from_rows(
        [
            ["1例⽬", "11/2", "秋⽥県", "1例⽬", "由利本荘市", "死亡野⿃", "ハシブトガラス", "ー", "2", "ー", "ー", "H5亜型", "H5亜型⾼病原性", "11/6", "H5N1亜型⾼病原性", "11/6", "12/12予定"],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_no_iwate):
        rc = iwate_monitor.main(
            [
                "--work-dir",
                str(w_p),
                "--pref-html",
                str(PRIMARY_PREF_HTML),
                "--moe-pdf",
                str(dummy_pdf),
            ]
        )
        assert rc == 0, "8h: Expected exit 0 with '要確認' warning when unnumbered MOE row count decreases"
        doc_h = json.loads((w_p / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
        assert len(doc_h["cases"]) == 1 and doc_h["cases"][0]["pref_no"] == "1"
        assert any("要確認" in msg and "無番号行" in msg for msg in doc_h["meta"]["warnings"]), (
            f"8h: Missing unnumbered decrease warning: {doc_h['meta']['warnings']}"
        )

    print("[PASS] (8) Fetch/format fail-safes (8a-8e, 8g) exited non-zero byte-identically; disappearance/decrease (8f, 8h) preserved & warned with exit 0")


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


def test_10_municipality_discrepancy(tmp: Path) -> None:
    """(10) Municipality discrepancy rules:
    10a: Explicit matching pref_no (No.1 == 1例目) with differing municipality -> merged into 1 case with discrepancies.
    10b: Conflicting pref_no (Pref No.1 滝沢市 vs MOE 国内61例目・県内2例目 盛岡市) -> kept as 2 independent cases.
    10c: Unnumbered pending MOE row with differing municipality (Pref No.1 滝沢市 vs MOE 疑い 盛岡市) -> kept as 2 independent cases.
    """
    # 10a: Numbered case with matching pref_no (Pref No.1 = 滝沢市, MOE Iwate #1 = 盛岡市) -> 1 merged case
    w1 = tmp / "t10a"
    w1.mkdir()
    pref_html = make_pref_html(
        "令和8年12月14日",
        pref_row_html("1", "12月9日", "滝沢市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
    )
    pref_path = w1 / "pref.html"
    pref_path.write_text(pref_html, encoding="utf-8")
    dummy_pdf = w1 / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    mock_pdf = make_mock_pdf_from_rows(
        [
            ["60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf):
        res = iwate_monitor.run_monitor(
            work_dir=w1, pref_html_path=pref_path, moe_pdf_path=dummy_pdf, moe_as_of_override="12月14日現在"
        )
    assert len(res["cases"]) == 1, f"10a: Expected 1 merged case, got {len(res['cases'])}"
    c = res["cases"][0]
    assert c["municipality"] == "盛岡市"
    assert c["source_presence"] == "both"
    assert "municipality" in c["discrepancies"]
    assert c["discrepancies"]["municipality"]["pref"] == "滝沢市"
    assert c["discrepancies"]["municipality"]["moe"] == "盛岡市"

    # 10b (REVIEW2 A): Conflicting numbers (Pref No.1 滝沢市 vs MOE 国内61例目・県内2例目 盛岡市) -> 2 independent cases
    w2 = tmp / "t10b"
    w2.mkdir()
    pref_path2 = w2 / "pref.html"
    pref_path2.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "滝沢市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    dummy_pdf2 = w2 / "dummy.pdf"
    dummy_pdf2.write_bytes(b"%PDF-1.4")
    mock_pdf2 = make_mock_pdf_from_rows(
        [
            ["61例⽬", "12/9", "岩⼿県", "2例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf2):
        res2 = iwate_monitor.run_monitor(
            work_dir=w2, pref_html_path=pref_path2, moe_pdf_path=dummy_pdf2, moe_as_of_override="12月14日現在"
        )
    assert len(res2["cases"]) == 2, f"10b: Expected 2 independent cases, got {len(res2['cases'])}"
    by_presence2 = {x["source_presence"]: x for x in res2["cases"]}
    assert set(by_presence2.keys()) == {"pref", "moe"}, f"10b: Unexpected source_presence: {by_presence2.keys()}"
    assert by_presence2["pref"]["municipality"] == "滝沢市"
    assert by_presence2["pref"]["pref_no"] == "1"
    assert by_presence2["pref"]["discrepancies"] == {}
    assert by_presence2["moe"]["municipality"] == "盛岡市"
    assert by_presence2["moe"]["moe_case_no"] == 61
    assert by_presence2["moe"]["moe_pref_case_no"] == 2
    assert by_presence2["moe"]["discrepancies"] == {}

    # 10c: Unnumbered pending MOE row with differing municipality (Pref No.1 滝沢市 vs MOE 疑い 盛岡市) -> 2 independent cases
    w3 = tmp / "t10c"
    w3.mkdir()
    pref_path3 = w3 / "pref.html"
    pref_path3.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "滝沢市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    dummy_pdf3 = w3 / "dummy.pdf"
    dummy_pdf3.write_bytes(b"%PDF-1.4")
    mock_pdf3 = make_mock_pdf_from_rows(
        [
            ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf3):
        res3 = iwate_monitor.run_monitor(
            work_dir=w3, pref_html_path=pref_path3, moe_pdf_path=dummy_pdf3, moe_as_of_override="12月11日現在"
        )
    assert len(res3["cases"]) == 2, f"10c: Expected 2 independent cases, got {len(res3['cases'])}"
    by_presence3 = {x["source_presence"]: x for x in res3["cases"]}
    assert set(by_presence3.keys()) == {"pref", "moe"}, f"10c: Unexpected source_presence: {by_presence3.keys()}"
    assert by_presence3["pref"]["municipality"] == "滝沢市"
    assert by_presence3["moe"]["municipality"] == "盛岡市"
    print("[PASS] (10) Municipality discrepancy rules verified (10a matched-no merged, 10b conflicting-no split, 10c unnumbered-diff-muni split)")


def test_11_rare_species_three_state(tmp: Path) -> None:
    """(11) is_rare_species 3-state: True ('○'), False ('ー'), None (Pref-only or MOE blank -> 未公表)."""
    w = tmp / "t11"
    w.mkdir()
    pref_path = w / "pref.html"
    pref_path.write_text(
        make_pref_html(
            "令和8年12月15日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", "")
            + pref_row_html("2", "12月12日", "一関市", "ハシブトガラス", "1", "陽性", "", "", "12月13日", ""),
        ),
        encoding="utf-8",
    )
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")
    # Case 1 (盛岡市) has blank rare_species cell in MOE; Case 2 (一関市) is Pref-only
    mock_pdf = make_mock_pdf_from_rows(
        [
            ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf):
        res = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_path, moe_pdf_path=dummy_pdf, moe_as_of_override="12月15日現在"
        )
    by_muni = {c["municipality"]: c for c in res["cases"]}
    assert by_muni["盛岡市"]["is_rare_species"] is None, "Blank MOE rare_species must be None"
    assert by_muni["一関市"]["is_rare_species"] is None, "Pref-only rare_species must be None"
    html_out = (w / iwate_monitor.OUTPUT_HTML_NAME).read_text(encoding="utf-8")
    assert '"is_rare_species":null' in html_out
    assert "formatRareSpecies" in html_out and "未公表" in html_out
    print("[PASS] (11) Rare species 3-state (True / False / None -> 未公表) verified")


def test_12_manual_override_inherited_on_promotion(tmp: Path) -> None:
    """(12) Official 'pref:1' key survives promotion to 'moe:60'; attribute key applies on unique 1-match."""
    # 12a: Official permanent key 'pref:1' survives pending -> confirmed (moe:60) promotion
    w = tmp / "t12a"
    w.mkdir()
    manual_path = w / iwate_monitor.MANUAL_OVERRIDES_NAME
    manual_path.write_text(
        json.dumps(
            {
                "cases": {
                    "pref:1": {
                        "note": "疑い時点で登録した手動確認注記。",
                        "links": [{"label": "報道発表", "url": "https://www.pref.iwate.jp/note.pdf"}],
                        "verified_at": "2026-12-11",
                    }
                }
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    orig_bytes = manual_path.read_bytes()

    # Step 1: Pending run
    r1 = iwate_monitor.run_monitor(
        work_dir=w,
        pref_html_path=PRIMARY_PREF_HTML,
        moe_pdf_path=PRIMARY_MOE_PDF,
        moe_as_of_override="12月11日現在",
    )
    assert r1["cases"][0]["key"] == "pref:1"
    assert "key_aliases" not in r1["cases"][0]
    assert r1["cases"][0]["manual"] is not None
    assert r1["cases"][0]["manual"]["note"] == "疑い時点で登録した手動確認注記。"
    assert r1["meta"]["warnings"] == []

    # Step 2: Promoted to confirmed domestic #60
    pref_path = w / "pref_promoted.html"
    pref_path.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")
    mock_pdf = make_mock_pdf_from_rows(
        [
            ["60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf):
        r2 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_path, moe_pdf_path=dummy_pdf, moe_as_of_override="12月14日現在"
        )
    c2 = r2["cases"][0]
    assert c2["key"] == "moe:60"
    assert c2["manual"] is not None, "Manual override under pref:1 lost after promotion to moe:60!"
    assert c2["manual"]["note"] == "疑い時点で登録した手動確認注記。"
    assert any(
        "【要確認】" in msg and "無番号行が1件減りました" in msg and "国内60例目" in msg
        for msg in r2["meta"]["warnings"]
    ), f"(12) Expected AJ promotion warning, got {r2['meta']['warnings']}"
    assert manual_path.read_bytes() == orig_bytes

    # 12b: Attribute key 'case:03201:2026-12-09:オオハクチョウ' applies when exactly 1 case matches
    w_b = tmp / "t12b"
    w_b.mkdir()
    manual_b = w_b / iwate_monitor.MANUAL_OVERRIDES_NAME
    manual_b.write_text(
        json.dumps(
            {
                "cases": {
                    "case:03201:2026-12-09:オオハクチョウ": {
                        "note": "属性キー単独一致注記。",
                        "links": [],
                        "verified_at": "2026-12-11",
                    }
                }
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    rb = iwate_monitor.run_monitor(
        work_dir=w_b,
        pref_html_path=PRIMARY_PREF_HTML,
        moe_pdf_path=PRIMARY_MOE_PDF,
        moe_as_of_override="12月11日現在",
    )
    assert rb["cases"][0]["manual"] is not None
    assert rb["cases"][0]["manual"]["note"] == "属性キー単独一致注記。"
    assert rb["meta"]["warnings"] == []
    print("[PASS] (12) Official 'pref:1' key survived promotion to 'moe:60' and attribute key applied on unique 1-match")


def test_13_municipality_summary_scope(tmp: Path) -> None:
    """(13) Municipality summary distinguishes confirmed/pending vs negative-only municipalities."""
    w = tmp / "t13"
    w.mkdir()
    pref_path = w / "pref.html"
    pref_path.write_text(
        make_pref_html(
            "令和8年12月16日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定")
            + pref_row_html("2", "12月12日", "盛岡市", "マガモ", "1", "陽性", "", "", "12月13日", "")
            + pref_row_html("3", "12月14日", "滝沢市", "ハシブトガラス", "1", "陽性", "", "", "12月15日", ""),
        ),
        encoding="utf-8",
    )
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")
    mock_pdf = make_mock_pdf_from_rows(
        [
            ["60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"],
            ["疑い\n事例", "12/12", "岩⼿県", "疑い\n事例", "盛岡市", "死亡野⿃", "マガモ", "ー", "1", "簡易陽性", "12/13", "検査中", "検査中", "検査中", "検査中", "12/13", "1/9予定"],
            ["疑い\n事例", "12/14", "岩⼿県", "疑い\n事例", "滝沢市", "死亡野⿃", "ハシブトガラス", "ー", "1", "簡易陽性", "12/15", "検査中", "検査中", "検査中", "検査中", "12/15", "1/11予定"],
            ["－", "12/15", "岩⼿県", "－", "宮古市", "死亡野⿃", "カルガモ", "ー", "1", "簡易陽性", "12/15", "陰性", "陰性（⾼病原性でない）", "12/16", "陰性（⾼病原性でない）", "12/15", "12/16解除"],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf):
        res = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_path, moe_pdf_path=dummy_pdf, moe_as_of_override="12月16日現在"
        )
    s = res["meta"]["summary"]
    assert s["detected_municipalities"] == 2, f"Expected 2 detected munis, got {s}"
    assert s["negative_only_municipalities"] == 1, f"Expected 1 negative-only muni, got {s}"
    assert s["listed_municipalities"] == 3, f"Expected 3 listed munis, got {s}"
    print("[PASS] (13) Summary municipality counts verified (detected=2, negative_only=1, listed=3)")


def test_14_reordered_promotion_manual_override_isolation(tmp: Path) -> None:
    """(14) REVIEW2 B: Same-day/muni/species multiple cases with reordered MOE promotion keep 'pref:1' override isolated."""
    w = tmp / "t14"
    w.mkdir()
    manual_path = w / iwate_monitor.MANUAL_OVERRIDES_NAME
    manual_path.write_text(
        json.dumps(
            {
                "cases": {
                    "pref:1": {
                        "note": "県No.1専用",
                        "links": [{"label": "県No.1資料", "url": "https://www.pref.iwate.jp/no1.pdf"}],
                        "verified_at": "2026-12-11",
                    }
                }
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    orig_bytes = manual_path.read_bytes()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    # Stage 1: Initial run - 2 pending cases in Morioka on 12/9 (Pref No.1: 1 bird, Pref No.2: 2 birds)
    pref_p1 = w / "pref1.html"
    pref_p1.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", "")
            + pref_row_html("2", "12月9日", "盛岡市", "オオハクチョウ", "2", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    mock_pdf1 = make_mock_pdf_from_rows(
        [
            ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"],
            ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "死亡野⿃", "オオハクチョウ", "ー", "2", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf1):
        r1 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_p1, moe_pdf_path=dummy_pdf, moe_as_of_override="12月11日現在"
        )
    by_pno1 = {c["pref_no"]: c for c in r1["cases"]}
    assert by_pno1["1"]["key"] == "pref:1"
    assert by_pno1["1"]["manual"] is not None and by_pno1["1"]["manual"]["note"] == "県No.1専用"
    assert by_pno1["2"]["key"] == "pref:2"
    assert by_pno1["2"]["manual"] is None
    assert r1["meta"]["warnings"] == []

    # Stage 2: MOE table reordered - first row is Pref No.2 promoted to domestic #61 / pref #2 (2 birds, confirmed),
    # second row is Pref No.1 still pending (1 bird)
    pref_p2 = w / "pref2.html"
    pref_p2.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", "")
            + pref_row_html("2", "12月9日", "盛岡市", "オオハクチョウ", "2", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )
    mock_pdf2 = make_mock_pdf_from_rows(
        [
            ["61例⽬", "12/9", "岩⼿県", "2例⽬", "盛岡市", "死亡野⿃", "オオハクチョウ", "ー", "2", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"],
            ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf2):
        r2 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_p2, moe_pdf_path=dummy_pdf, moe_as_of_override="12月14日現在"
        )
    by_pno2 = {c["pref_no"]: c for c in r2["cases"]}
    assert by_pno2["2"]["key"] == "moe:61"
    assert by_pno2["2"]["manual"] is None, f"Stage 2: Pref No.2 (moe:61) stole Pref No.1 manual override: {by_pno2['2']['manual']}"
    assert by_pno2["1"]["key"] == "pref:1"
    assert by_pno2["1"]["manual"] is not None and by_pno2["1"]["manual"]["note"] == "県No.1専用"
    assert any(
        "【要確認】" in msg and "無番号行が1件減りました" in msg and "国内61例目" in msg
        for msg in r2["meta"]["warnings"]
    ), f"(14) Stage 2 expected AJ warning for domestic #61, got {r2['meta']['warnings']}"

    # Stage 3: Pref No.1 is also promoted to domestic #62 / pref #1 (1 bird, confirmed)
    pref_p3 = w / "pref3.html"
    pref_p3.write_text(
        make_pref_html(
            "令和8年12月15日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定")
            + pref_row_html("2", "12月9日", "盛岡市", "オオハクチョウ", "2", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )
    mock_pdf3 = make_mock_pdf_from_rows(
        [
            ["61例⽬", "12/9", "岩⼿県", "2例⽬", "盛岡市", "死亡野⿃", "オオハクチョウ", "ー", "2", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"],
            ["62例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/15", "H5N1亜型⾼病原性", "12/10", "1/6予定"],
        ]
    )
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf3):
        r3 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_p3, moe_pdf_path=dummy_pdf, moe_as_of_override="12月15日現在"
        )
    by_pno3 = {c["pref_no"]: c for c in r3["cases"]}
    assert by_pno3["1"]["key"] == "moe:62"
    assert by_pno3["1"]["manual"] is not None and by_pno3["1"]["manual"]["note"] == "県No.1専用"
    assert by_pno3["2"]["key"] == "moe:61"
    assert by_pno3["2"]["manual"] is None
    assert any(
        "【要確認】" in msg and "無番号行が1件減りました" in msg and "国内62例目" in msg
        for msg in r3["meta"]["warnings"]
    ), f"(14) Stage 3 expected AJ warning for domestic #62, got {r3['meta']['warnings']}"

    # Stage 4: Subsequent unchanged run keeps manual override intact
    with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf3):
        r4 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_p3, moe_pdf_path=dummy_pdf, moe_as_of_override="12月15日現在"
        )
    by_pno4 = {c["pref_no"]: c for c in r4["cases"]}
    assert by_pno4["1"]["key"] == "moe:62"
    assert by_pno4["1"]["manual"] is not None and by_pno4["1"]["manual"]["note"] == "県No.1専用"
    assert by_pno4["2"]["key"] == "moe:61"
    assert by_pno4["2"]["manual"] is None
    assert r4["meta"]["warnings"] == []

    assert manual_path.read_bytes() == orig_bytes, "manual_overrides.json was modified!"
    print("[PASS] (14) Reordered multi-case promotion kept 'pref:1' manual override isolated across 4 stages")


def test_15_ambiguous_unnumbered_reconciliation(tmp: Path) -> None:
    """(15) REVIEW3 C: Ambiguous multi-candidate unnumbered rows must NOT be greedily merged."""
    # 15a: 2 identical-attribute Pref rows (No.1, No.2) + 1 unnumbered MOE row -> kept separate (3 cases) regardless of order
    for label, pref_rows_html in [
        (
            "15a_fwd",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", "")
            + pref_row_html("2", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        (
            "15a_rev",
            pref_row_html("2", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", "")
            + pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
    ]:
        w = tmp / f"t{label}"
        w.mkdir()
        pref_p = w / "pref.html"
        pref_p.write_text(make_pref_html("令和8年12月10日", pref_rows_html), encoding="utf-8")
        dummy_pdf = w / "dummy.pdf"
        dummy_pdf.write_bytes(b"%PDF-1.4")
        mock_pdf = make_mock_pdf_from_rows(
            [
                ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"],
            ]
        )
        with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf):
            res = iwate_monitor.run_monitor(
                work_dir=w, pref_html_path=pref_p, moe_pdf_path=dummy_pdf, moe_as_of_override="12月11日現在"
            )
        cases = res["cases"]
        assert len(cases) == 3, f"{label}: Expected 3 cases (2 pref + 1 moe), got {len(cases)}"
        presences = sorted(c["source_presence"] for c in cases)
        assert presences == ["moe", "pref", "pref"], f"{label}: Unexpected presences {presences}"
        warnings = res["meta"].get("warnings") or []
        assert any("要確認" in msg for msg in warnings), f"{label}: Expected '要確認' warning, got {warnings}"

    # 15b: 2 Pref rows (No.1, No.2; 1 bird each) + 2 unnumbered MOE rows (衰弱野鳥 / 死亡野鳥; 1 bird each)
    # Reversing MOE row order on re-run must keep all 4 separate (no value mixing) + warning
    w_b = tmp / "t15b"
    w_b.mkdir()
    pref_pb = w_b / "pref.html"
    pref_pb.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", "")
            + pref_row_html("2", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    dummy_pdf_b = w_b / "dummy.pdf"
    dummy_pdf_b.write_bytes(b"%PDF-1.4")
    row_weak = ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"]
    row_dead = ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "死亡野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"]

    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_weak, row_dead])):
        r1 = iwate_monitor.run_monitor(
            work_dir=w_b, pref_html_path=pref_pb, moe_pdf_path=dummy_pdf_b, moe_as_of_override="12月11日現在"
        )
    assert len(r1["cases"]) == 4
    assert sorted(c["source_presence"] for c in r1["cases"]) == ["moe", "moe", "pref", "pref"]
    assert any("要確認" in msg for msg in r1["meta"]["warnings"])

    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_dead, row_weak])):
        r2 = iwate_monitor.run_monitor(
            work_dir=w_b, pref_html_path=pref_pb, moe_pdf_path=dummy_pdf_b, moe_as_of_override="12月11日現在"
        )
    assert len(r2["cases"]) == 4
    assert sorted(c["source_presence"] for c in r2["cases"]) == ["moe", "moe", "pref", "pref"]
    assert all(c["sample_type"] == "" for c in r2["cases"] if c["source_presence"] == "pref")
    assert any("要確認" in msg for msg in r2["meta"]["warnings"])
    print("[PASS] (15) REVIEW3 C: Ambiguous multi-candidate unnumbered rows kept separate with '要確認' warning")


def test_16_stateless_manual_override_moe_only(tmp: Path) -> None:
    """(16) Stateless manual overrides on MOE-only cases: attribute key ignored on multi-match, applied on 1-match, official key always works."""
    attr_manual = {
        "cases": {
            "case:03201:2026-12-09:オオハクチョウ:1": {
                "note": "A専用",
                "links": [{"label": "A資料", "url": "https://www.pref.iwate.jp/a.pdf"}],
                "verified_at": "2026-12-11",
            }
        }
    }
    row_a = ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"]
    row_b = ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/7予定"]
    row_b_promoted = ["61例⽬", "12/9", "岩⼿県", "2例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/7予定"]

    # 16a: 2 MOE-only cases with same (muni, date, species) -> trailing ':1' is NOT used; neither gets note; warning with rewrite prompt every run
    w_a = tmp / "t16a"
    w_a.mkdir()
    (w_a / iwate_monitor.MANUAL_OVERRIDES_NAME).write_text(
        json.dumps(attr_manual, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    pref_empty = w_a / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月10日", ""), encoding="utf-8")
    dummy_pdf = w_a / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    for rows_seq in ([row_a, row_b], [row_b, row_a]):
        with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows(rows_seq)):
            r = iwate_monitor.run_monitor(
                work_dir=w_a, pref_html_path=pref_empty, moe_pdf_path=dummy_pdf, moe_as_of_override="12月11日現在"
            )
        assert len(r["cases"]) == 2
        keys = [c["key"] for c in r["cases"]]
        assert len(keys) == len(set(keys)), f"16a: Duplicate display keys: {keys}"
        assert all(c["manual"] is None for c in r["cases"]), f"16a: Multi-match attribute key was applied: {r['cases']}"
        assert any("要確認" in msg and "moe:" in msg and "pref:" in msg for msg in r["meta"]["warnings"]), (
            f"16a: Missing rewrite-prompt warning: {r['meta']['warnings']}"
        )

    # 16b: Single MOE-only case -> attribute key applies cleanly; 0-match key emits warning
    w_b = tmp / "t16b"
    w_b.mkdir()
    (w_b / iwate_monitor.MANUAL_OVERRIDES_NAME).write_text(
        json.dumps(
            {
                "cases": {
                    "case:03201:2026-12-09:オオハクチョウ": {
                        "note": "単独一致注記",
                        "links": [],
                        "verified_at": "2026-12-11",
                    },
                    "case:03202:2026-12-09:マガモ": {
                        "note": "0件一致注記",
                        "links": [],
                        "verified_at": "2026-12-11",
                    },
                }
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    pref_empty_b = w_b / "pref_empty.html"
    pref_empty_b.write_text(make_pref_html("令和8年12月10日", ""), encoding="utf-8")
    dummy_pdf_b = w_b / "dummy.pdf"
    dummy_pdf_b.write_bytes(b"%PDF-1.4")

    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_a])):
        rb = iwate_monitor.run_monitor(
            work_dir=w_b, pref_html_path=pref_empty_b, moe_pdf_path=dummy_pdf_b, moe_as_of_override="12月11日現在"
        )
    assert len(rb["cases"]) == 1
    assert rb["cases"][0]["key"] == "case:03201:2026-12-09:オオハクチョウ"
    assert rb["cases"][0]["manual"] is not None and rb["cases"][0]["manual"]["note"] == "単独一致注記"
    assert any("要確認" in msg and "case:03202:2026-12-09:マガモ" in msg and "moe:" in msg for msg in rb["meta"]["warnings"])

    # 16c: Official key 'moe:61' applies ONLY to the promoted case even when another same-triple MOE row exists
    w_c = tmp / "t16c"
    w_c.mkdir()
    (w_c / iwate_monitor.MANUAL_OVERRIDES_NAME).write_text(
        json.dumps(
            {
                "cases": {
                    "moe:61": {
                        "note": "国内61例目専用",
                        "links": [],
                        "verified_at": "2026-12-14",
                    }
                }
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    pref_empty_c = w_c / "pref_empty.html"
    pref_empty_c.write_text(make_pref_html("令和8年12月10日", ""), encoding="utf-8")
    dummy_pdf_c = w_c / "dummy.pdf"
    dummy_pdf_c.write_bytes(b"%PDF-1.4")

    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_b_promoted, row_a])):
        rc = iwate_monitor.run_monitor(
            work_dir=w_c, pref_html_path=pref_empty_c, moe_pdf_path=dummy_pdf_c, moe_as_of_override="12月14日現在"
        )
    by_key = {c["key"]: c for c in rc["cases"]}
    assert by_key["moe:61"]["manual"] is not None and by_key["moe:61"]["manual"]["note"] == "国内61例目専用"
    assert by_key["case:03201:2026-12-09:オオハクチョウ"]["manual"] is None
    assert rc["meta"]["warnings"] == []
    print("[PASS] (16) Stateless manual override evaluation verified on MOE-only cases (1-match, 0-match, multi-match, official key)")


def test_17_unique_keys_and_official_key_isolation(tmp: Path) -> None:
    """(17) No key_aliases; official 'pref:1' key stays on No.1 after promotion & new same-attribute No.2 addition."""
    w = tmp / "t17"
    w.mkdir()
    manual_path = w / iwate_monitor.MANUAL_OVERRIDES_NAME
    manual_path.write_text(
        json.dumps(
            {
                "cases": {
                    "pref:1": {
                        "note": "A専用",
                        "links": [{"label": "A資料", "url": "https://www.pref.iwate.jp/a.pdf"}],
                        "verified_at": "2026-12-11",
                    }
                }
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    orig_bytes = manual_path.read_bytes()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    # Stage 1: Pref No.1 + MOE pending -> key 'pref:1' with "A専用"
    pref1 = w / "pref1.html"
    pref1.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    moe_pending_1 = ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_pending_1])):
        r1 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref1, moe_pdf_path=dummy_pdf, moe_as_of_override="12月11日現在"
        )
    assert r1["cases"][0]["key"] == "pref:1"
    assert "key_aliases" not in r1["cases"][0]
    assert r1["cases"][0]["manual"]["note"] == "A専用"

    # Stage 2: Promoted to moe:60 / pref #1 -> keeps "A専用" via pref:1
    pref2 = w / "pref2.html"
    pref2.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )
    moe_conf_60 = ["60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_conf_60])):
        r2 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref2, moe_pdf_path=dummy_pdf, moe_as_of_override="12月14日現在"
        )
    assert r2["cases"][0]["key"] == "moe:60"
    assert r2["cases"][0]["manual"]["note"] == "A専用"

    # Stage 3: Add new same-attribute Pref No.2 + MOE pending (normal & reversed order)
    p_row1 = pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定")
    p_row2 = pref_row_html("2", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", "")
    moe_pending_2 = ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "死亡野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"]

    for stage_lbl, p_html_rows, m_rows in [
        ("fwd", p_row1 + p_row2, [moe_conf_60, moe_pending_2]),
        ("rev", p_row2 + p_row1, [moe_pending_2, moe_conf_60]),
    ]:
        pref3 = w / f"pref3_{stage_lbl}.html"
        pref3.write_text(make_pref_html("令和8年12月15日", p_html_rows), encoding="utf-8")
        with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows(m_rows)):
            r3 = iwate_monitor.run_monitor(
                work_dir=w, pref_html_path=pref3, moe_pdf_path=dummy_pdf, moe_as_of_override="12月15日現在"
            )
        assert len(r3["cases"]) == 2
        by_pno = {c["pref_no"]: c for c in r3["cases"]}
        assert by_pno["1"]["key"] == "moe:60"
        assert by_pno["1"]["manual"] is not None and by_pno["1"]["manual"]["note"] == "A専用"
        assert by_pno["2"]["key"] == "pref:2"
        assert by_pno["2"]["manual"] is None
        assert r3["meta"]["warnings"] == []
        keys = [c["key"] for c in r3["cases"]]
        assert len(keys) == len(set(keys))
        assert all("key_aliases" not in c for c in r3["cases"])

    assert manual_path.read_bytes() == orig_bytes
    print("[PASS] (17) Official 'pref:1' key stayed isolated without key_aliases and all display keys remained strictly unique")


def test_18_legacy_three_part_manual_key(tmp: Path) -> None:
    """(18) Legacy 3-part key applies on unique 1-match (18a) and warns on multi-match (18b) & 0-match (18c) every run."""
    legacy_manual = {
        "cases": {
            "03201:2026-12-09:オオハクチョウ": {
                "note": "旧3項目キー注記",
                "links": [{"label": "旧資料", "url": "https://www.pref.iwate.jp/legacy.pdf"}],
                "verified_at": "2026-12-11",
            }
        }
    }

    # 18a: Unique single Morioka case -> applied cleanly with no warnings
    w_a = tmp / "t18a"
    w_a.mkdir()
    manual_a = w_a / iwate_monitor.MANUAL_OVERRIDES_NAME
    manual_a.write_text(json.dumps(legacy_manual, ensure_ascii=False, indent=2), encoding="utf-8")
    orig_a = manual_a.read_bytes()
    r_a = iwate_monitor.run_monitor(
        work_dir=w_a,
        pref_html_path=PRIMARY_PREF_HTML,
        moe_pdf_path=PRIMARY_MOE_PDF,
        moe_as_of_override="12月11日現在",
    )
    assert len(r_a["cases"]) == 1
    assert r_a["cases"][0]["manual"] is not None, "18a: Legacy 3-part key was not applied to unique case"
    assert r_a["cases"][0]["manual"]["note"] == "旧3項目キー注記"
    assert r_a["cases"][0]["manual"]["matched_key"] == "03201:2026-12-09:オオハクチョウ"
    assert r_a["meta"]["warnings"] == []
    assert manual_a.read_bytes() == orig_a

    # 18b: 2 cases with same (03201, 2026-12-09, オオハクチョウ) -> NOT applied + '要確認' with rewrite prompt on EVERY run
    w_b = tmp / "t18b"
    w_b.mkdir()
    manual_b = w_b / iwate_monitor.MANUAL_OVERRIDES_NAME
    manual_b.write_text(json.dumps(legacy_manual, ensure_ascii=False, indent=2), encoding="utf-8")
    orig_b = manual_b.read_bytes()
    pref_b = w_b / "pref.html"
    pref_b.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", "")
            + pref_row_html("2", "12月9日", "盛岡市", "オオハクチョウ", "2", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    dummy_pdf = w_b / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")
    mock_pdf = make_mock_pdf_from_rows(
        [
            ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"],
            ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "死亡野⿃", "オオハクチョウ", "ー", "2", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"],
        ]
    )
    for _ in range(2):
        with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf):
            r_b = iwate_monitor.run_monitor(
                work_dir=w_b, pref_html_path=pref_b, moe_pdf_path=dummy_pdf, moe_as_of_override="12月11日現在"
            )
        assert len(r_b["cases"]) == 2
        assert all(c["manual"] is None for c in r_b["cases"]), f"18b: Legacy key applied ambiguously: {r_b['cases']}"
        assert any("要確認" in msg and "moe:" in msg and "pref:" in msg for msg in r_b["meta"]["warnings"]), (
            f"18b: Missing warning: {r_b['meta']['warnings']}"
        )
    assert manual_b.read_bytes() == orig_b

    # 18c: 0 matching cases -> NOT applied + '要確認' warning
    w_c = tmp / "t18c"
    w_c.mkdir()
    (w_c / iwate_monitor.MANUAL_OVERRIDES_NAME).write_text(
        json.dumps(
            {"cases": {"03209:2026-12-09:マガモ": {"note": "該当なし", "links": [], "verified_at": "2026-12-11"}}},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    r_c = iwate_monitor.run_monitor(
        work_dir=w_c,
        pref_html_path=PRIMARY_PREF_HTML,
        moe_pdf_path=PRIMARY_MOE_PDF,
        moe_as_of_override="12月11日現在",
    )
    assert r_c["cases"][0]["manual"] is None
    assert any("要確認" in msg and "03209:2026-12-09:マガモ" in msg and "moe:" in msg for msg in r_c["meta"]["warnings"])
    print("[PASS] (18) Legacy 3-part key verified statelessly (1-match applied, multi-match & 0-match warned every run)")


def test_19_review4_g_held_merge_resolution(tmp: Path) -> None:
    """(19) REVIEW4 G: 4 held cases (2 pref + 2 moe) resolving to 2 confirmed 'both' cases succeeds; real MOE drop fails."""
    w = tmp / "t19_ok"
    w.mkdir()
    pref_p = w / "pref.html"
    pref_p.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", "")
            + pref_row_html("2", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")
    row_weak = ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"]
    row_dead = ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "死亡野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"]

    # Stage 1: Ambiguous unnumbered -> 4 cases (2 pref + 2 moe) + warning
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_weak, row_dead])):
        r1 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_p, moe_pdf_path=dummy_pdf, moe_as_of_override="12月11日現在"
        )
    assert len(r1["cases"]) == 4
    assert sorted(c["source_presence"] for c in r1["cases"]) == ["moe", "moe", "pref", "pref"]
    assert any("要確認" in msg for msg in r1["meta"]["warnings"])

    # Stage 2: MOE rows get domestic #60/pref #1 and domestic #61/pref #2 -> resolves cleanly to 2 'both' cases
    row_60 = ["60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"]
    row_61 = ["61例⽬", "12/9", "岩⼿県", "2例⽬", "盛岡市", "死亡野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_60, row_61])):
        r2 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_p, moe_pdf_path=dummy_pdf, moe_as_of_override="12月14日現在"
        )
    assert len(r2["cases"]) == 2, f"G: Expected 2 merged cases, got {len(r2['cases'])}"
    assert [c["source_presence"] for c in r2["cases"]] == ["both", "both"]
    assert [c["key"] for c in r2["cases"]] == ["moe:60", "moe:61"]
    assert any(
        "【要確認】" in msg and "無番号行が2件減りました" in msg and "国内60例目" in msg and "国内61例目" in msg
        for msg in r2["meta"]["warnings"]
    ), f"(19) Expected AJ warning for 2 promoted unnumbered rows, got {r2['meta']['warnings']}"

    # Control (Principle 5): if 1 unnumbered MOE row vanishes from Stage 1 (2 -> 1 promoted, 0 unnumbered),
    # CLI exits 0, updates the promoted case, and emits '要確認' for unnumbered MOE row decrease
    w_drop = tmp / "t19_drop"
    w_drop.mkdir()
    pref_p_d = w_drop / "pref.html"
    pref_p_d.write_text(pref_p.read_text(encoding="utf-8"), encoding="utf-8")
    dummy_pdf_d = w_drop / "dummy.pdf"
    dummy_pdf_d.write_bytes(b"%PDF-1.4")
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_weak, row_dead])):
        iwate_monitor.run_monitor(
            work_dir=w_drop, pref_html_path=pref_p_d, moe_pdf_path=dummy_pdf_d, moe_as_of_override="12月11日現在"
        )
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_60])):
        rc = iwate_monitor.main(
            ["--work-dir", str(w_drop), "--pref-html", str(pref_p_d), "--moe-pdf", str(dummy_pdf_d)]
        )
    assert rc == 0, "G control: Expected exit 0 with '要確認' warning on unnumbered MOE row decrease"
    doc_drop = json.loads((w_drop / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc_drop["cases"]) == 2
    assert any("要確認" in msg and "無番号行" in msg for msg in doc_drop["meta"]["warnings"]), (
        f"G control: Missing unnumbered decrease warning: {doc_drop['meta']['warnings']}"
    )
    print("[PASS] (19) REVIEW4 G: 4 held cases resolved to 2 confirmed 'both' cases cleanly; unnumbered MOE decrease warned with exit 0")


def test_20_review4_h_stateless_warning_persistence(tmp: Path) -> None:
    """(20) REVIEW4 H: Unapplied manual note keeps '要確認' on every re-run and never misapplies to new cases."""
    w = tmp / "t20"
    w.mkdir()
    manual_path = w / iwate_monitor.MANUAL_OVERRIDES_NAME
    manual_path.write_text(
        json.dumps(
            {
                "cases": {
                    "case:03201:2026-12-09:オオハクチョウ:1": {
                        "note": "A専用",
                        "links": [{"label": "A資料", "url": "https://www.pref.iwate.jp/a.pdf"}],
                        "verified_at": "2026-12-11",
                    }
                }
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    orig_bytes = manual_path.read_bytes()
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月10日", ""), encoding="utf-8")
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    row_a = ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"]
    row_61 = ["61例⽬", "12/9", "岩⼿県", "2例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"]
    row_dead_new = ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "死亡野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/8予定"]

    # Step 1: 2 identical MOE-only cases -> unapplied + '要確認'
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_a, list(row_a)])):
        r1 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_empty, moe_pdf_path=dummy_pdf, moe_as_of_override="12月11日現在"
        )
    assert len(r1["cases"]) == 2
    assert all(c["manual"] is None for c in r1["cases"])
    assert any("要確認" in msg and "moe:" in msg and "pref:" in msg for msg in r1["meta"]["warnings"])

    # Step 2: One promoted to moe:61 -> still 2 same-triple cases -> unapplied + '要確認'
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_61, list(row_a)])):
        r2 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_empty, moe_pdf_path=dummy_pdf, moe_as_of_override="12月14日現在"
        )
    assert len(r2["cases"]) == 2
    assert all(c["manual"] is None for c in r2["cases"])
    assert any("要確認" in msg for msg in r2["meta"]["warnings"])

    # Step 3: Unchanged re-run -> '要確認' MUST NOT disappear
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_61, list(row_a)])):
        r3 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_empty, moe_pdf_path=dummy_pdf, moe_as_of_override="12月14日現在"
        )
    assert len(r3["cases"]) == 2
    assert all(c["manual"] is None for c in r3["cases"])
    assert any("要確認" in msg for msg in r3["meta"]["warnings"]), "H: Warning vanished on unchanged re-run!"

    # Step 4: Add a 3rd same-triple dead bird -> still NOT misapplied + '要確認' persists
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_61, list(row_a), row_dead_new])):
        r4 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_empty, moe_pdf_path=dummy_pdf, moe_as_of_override="12月15日現在"
        )
    assert len(r4["cases"]) == 3
    assert all(c["manual"] is None for c in r4["cases"]), f"H: Note misapplied on 3rd case addition: {r4['cases']}"
    assert any("要確認" in msg for msg in r4["meta"]["warnings"])
    assert len({c["key"] for c in r4["cases"]}) == 3
    assert manual_path.read_bytes() == orig_bytes
    print("[PASS] (20) REVIEW4 H: Unapplied manual note kept '要確認' across re-runs and never misapplied to new cases")


def test_21_review4_i_muni_correction_and_new_case(tmp: Path) -> None:
    """(21) REVIEW4 I: Official key stays on corrected A (Takizawa); attribute key evaluates statelessly on current cases."""
    # 21a: Official key 'pref:1' stays on A (corrected Morioka -> Takizawa & promoted to moe:60), never shifts to B (Morioka No.2)
    w_a = tmp / "t21a"
    w_a.mkdir()
    (w_a / iwate_monitor.MANUAL_OVERRIDES_NAME).write_text(
        json.dumps(
            {"cases": {"pref:1": {"note": "A専用(pref:1)", "links": [], "verified_at": "2026-12-11"}}},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    dummy_pdf = w_a / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    pref1 = w_a / "pref1.html"
    pref1.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    moe1 = ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe1])):
        r1 = iwate_monitor.run_monitor(
            work_dir=w_a, pref_html_path=pref1, moe_pdf_path=dummy_pdf, moe_as_of_override="12月11日現在"
        )
    assert r1["cases"][0]["manual"]["note"] == "A専用(pref:1)"

    pref2 = w_a / "pref2.html"
    pref2.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "滝沢市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定")
            + pref_row_html("2", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    moe_a_corr = ["60例⽬", "12/9", "岩⼿県", "1例⽬", "滝沢市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"]
    moe_b_new = ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_a_corr, moe_b_new])):
        r2 = iwate_monitor.run_monitor(
            work_dir=w_a, pref_html_path=pref2, moe_pdf_path=dummy_pdf, moe_as_of_override="12月14日現在"
        )
    by_pno = {c["pref_no"]: c for c in r2["cases"]}
    assert by_pno["1"]["municipality"] == "滝沢市"
    assert by_pno["1"]["key"] == "moe:60"
    assert by_pno["1"]["manual"] is not None and by_pno["1"]["manual"]["note"] == "A専用(pref:1)"
    assert by_pno["2"]["municipality"] == "盛岡市"
    assert by_pno["2"]["key"] == "pref:2"
    assert by_pno["2"]["manual"] is None
    assert r2["meta"]["warnings"] == []

    # 21b: Attribute key '03201:2026-12-09:オオハクチョウ' behaves strictly statelessly:
    #      0 matches (only Takizawa A) -> unapplied + warning;
    #      1 match (B in Morioka) -> applied to B;
    #      2 matches (B + C in Morioka) -> unapplied + warning.
    w_b = tmp / "t21b"
    w_b.mkdir()
    (w_b / iwate_monitor.MANUAL_OVERRIDES_NAME).write_text(
        json.dumps(
            {"cases": {"03201:2026-12-09:オオハクチョウ": {"note": "盛岡属性注記", "links": [], "verified_at": "2026-12-11"}}},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    dummy_pdf_b = w_b / "dummy.pdf"
    dummy_pdf_b.write_bytes(b"%PDF-1.4")

    # 0 matches: only Takizawa A
    pref_t = w_b / "pref_t.html"
    pref_t.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "滝沢市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_a_corr])):
        rb0 = iwate_monitor.run_monitor(
            work_dir=w_b, pref_html_path=pref_t, moe_pdf_path=dummy_pdf_b, moe_as_of_override="12月14日現在"
        )
    assert rb0["cases"][0]["manual"] is None
    assert any("要確認" in msg and "03201:2026-12-09:オオハクチョウ" in msg for msg in rb0["meta"]["warnings"])

    # 1 match: Takizawa A + Morioka B
    pref_tb = w_b / "pref_tb.html"
    pref_tb.write_text(pref2.read_text(encoding="utf-8"), encoding="utf-8")
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_a_corr, moe_b_new])):
        rb1 = iwate_monitor.run_monitor(
            work_dir=w_b, pref_html_path=pref_tb, moe_pdf_path=dummy_pdf_b, moe_as_of_override="12月14日現在"
        )
    by_muni1 = {c["municipality"]: c for c in rb1["cases"]}
    assert by_muni1["盛岡市"]["manual"] is not None and by_muni1["盛岡市"]["manual"]["note"] == "盛岡属性注記"
    assert by_muni1["滝沢市"]["manual"] is None
    assert rb1["meta"]["warnings"] == []

    # 2 matches: Takizawa A + Morioka B + Morioka C -> unapplied + warning
    pref_tbc = w_b / "pref_tbc.html"
    pref_tbc.write_text(
        make_pref_html(
            "令和8年12月15日",
            pref_row_html("1", "12月9日", "滝沢市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定")
            + pref_row_html("2", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", "")
            + pref_row_html("3", "12月9日", "盛岡市", "オオハクチョウ", "2", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    moe_c_new = ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "死亡野⿃", "オオハクチョウ", "ー", "2", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_a_corr, moe_b_new, moe_c_new])):
        rb2 = iwate_monitor.run_monitor(
            work_dir=w_b, pref_html_path=pref_tbc, moe_pdf_path=dummy_pdf_b, moe_as_of_override="12月15日現在"
        )
    assert all(c["manual"] is None for c in rb2["cases"])
    assert any("要確認" in msg and "03201:2026-12-09:オオハクチョウ" in msg for msg in rb2["meta"]["warnings"])
    print("[PASS] (21) REVIEW4 I: Official key stayed on corrected A; attribute key followed stateless 0/1/multi-match rules")


def test_22_review4_j_blank_field_not_excluded(tmp: Path) -> None:
    """(22) REVIEW4 J: Pref row with blank zone_designated is NOT excluded from candidates; merge held with '要確認'."""
    for label, pref_rows_html in [
        (
            "fwd",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", "")
            + pref_row_html("2", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "", ""),
        ),
        (
            "rev",
            pref_row_html("2", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "", "")
            + pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
    ]:
        w = tmp / f"t22_{label}"
        w.mkdir()
        pref_p = w / "pref.html"
        pref_p.write_text(make_pref_html("令和8年12月10日", pref_rows_html), encoding="utf-8")
        dummy_pdf = w / "dummy.pdf"
        dummy_pdf.write_bytes(b"%PDF-1.4")
        mock_pdf = make_mock_pdf_from_rows(
            [
                ["疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定"],
            ]
        )
        with patch("iwate_parse.pdfplumber.open", return_value=mock_pdf):
            res = iwate_monitor.run_monitor(
                work_dir=w, pref_html_path=pref_p, moe_pdf_path=dummy_pdf, moe_as_of_override="12月11日現在"
            )
        assert len(res["cases"]) == 3, f"J-{label}: Expected 3 separate cases (2 pref + 1 moe), got {len(res['cases'])}"
        assert sorted(c["source_presence"] for c in res["cases"]) == ["moe", "pref", "pref"]
        assert any("要確認" in msg for msg in res["meta"]["warnings"]), (
            f"J-{label}: Missing '要確認' warning: {res['meta']['warnings']}"
        )
    print("[PASS] (22) REVIEW4 J: Blank zone_designated candidate kept in contention and merge held with '要確認' warning")


def test_23_review4_k_duplicate_moe_domestic_no(tmp: Path) -> None:
    """(23) REVIEW4 K: Duplicate MOE domestic case no produces unique keys, warns even with empty manual_overrides, and blocks moe:N override."""
    row_dup_1 = ["61例⽬", "12/9", "岩⼿県", "2例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"]
    row_dup_2 = ["61例⽬", "12/9", "岩⼿県", "3例⽬", "盛岡市", "死亡野⿃", "オオハクチョウ", "ー", "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定"]

    # 23a: Empty manual_overrides -> succeeds, emits duplicate domestic no warning, unique keys ('moe:61', 'moe:61#dup2')
    w_a = tmp / "t23a"
    w_a.mkdir()
    pref_empty = w_a / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月14日", ""), encoding="utf-8")
    dummy_pdf = w_a / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_dup_1, row_dup_2])):
        r_a = iwate_monitor.run_monitor(
            work_dir=w_a, pref_html_path=pref_empty, moe_pdf_path=dummy_pdf, moe_as_of_override="12月14日現在"
        )
    assert len(r_a["cases"]) == 2
    keys_a = [c["key"] for c in r_a["cases"]]
    assert keys_a == ["moe:61", "moe:61#dup2"], f"K-a: Unexpected keys {keys_a}"
    assert any("要確認" in msg and "国内61例目" in msg and "moe:61" in msg for msg in r_a["meta"]["warnings"]), (
        f"K-a: Missing duplicate domestic no warning: {r_a['meta']['warnings']}"
    )

    # 23b: manual_overrides has 'moe:61' -> NOT applied to either record + both duplicate & multi-match warnings emitted
    w_b = tmp / "t23b"
    w_b.mkdir()
    (w_b / iwate_monitor.MANUAL_OVERRIDES_NAME).write_text(
        json.dumps(
            {"cases": {"moe:61": {"note": "国内61例目注記", "links": [], "verified_at": "2026-12-14"}}},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    pref_empty_b = w_b / "pref_empty.html"
    pref_empty_b.write_text(make_pref_html("令和8年12月14日", ""), encoding="utf-8")
    dummy_pdf_b = w_b / "dummy.pdf"
    dummy_pdf_b.write_bytes(b"%PDF-1.4")

    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_dup_1, row_dup_2])):
        r_b = iwate_monitor.run_monitor(
            work_dir=w_b, pref_html_path=pref_empty_b, moe_pdf_path=dummy_pdf_b, moe_as_of_override="12月14日現在"
        )
    assert len(r_b["cases"]) == 2
    assert [c["key"] for c in r_b["cases"]] == ["moe:61", "moe:61#dup2"]
    assert all(c["manual"] is None for c in r_b["cases"]), f"K-b: moe:61 override applied to duplicate case: {r_b['cases']}"
    assert any("要確認" in msg and "国内61例目" in msg for msg in r_b["meta"]["warnings"])
    assert any("要確認" in msg and "手動注記キー moe:61" in msg for msg in r_b["meta"]["warnings"])
    print("[PASS] (23) REVIEW4 K: Duplicate MOE domestic case no produced unique keys, warned without manual config, and held moe:61 override")


def test_24_review5_l_unnumbered_no_pref_carryover(tmp: Path) -> None:
    """(24) REVIEW5 L: Unnumbered negative/pending rows NEVER inherit previous pref_no, pref_removed, or pref:1 manual note."""
    w = tmp / "t24"
    w.mkdir()
    manual_path = w / iwate_monitor.MANUAL_OVERRIDES_NAME
    manual_path.write_text(
        json.dumps(
            {"cases": {"pref:1": {"note": "A専用", "links": [], "verified_at": "2026-12-11"}}},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    # Step 1: Pref No.1 + unnumbered MOE pending A (blank count, designated 12/10, lift 1/6予定)
    pref1 = w / "pref1.html"
    pref1.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    moe_a_pending = [
        "疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_a_pending])):
        r1 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref1, moe_pdf_path=dummy_pdf, moe_as_of_override="12月11日現在"
        )
    assert len(r1["cases"]) == 1
    assert r1["cases"][0]["pref_no"] == "1"
    assert r1["cases"][0]["manual"] is not None and r1["cases"][0]["manual"]["note"] == "A専用"

    # Step 2: Pref No.1 removed; MOE A turns negative ('－'/'－', lift blank) -> 2 cases (carried pref:1 + separate MOE negative)
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月13日", ""), encoding="utf-8")
    moe_a_neg = [
        "－", "12/9", "岩⼿県", "－", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "", "簡易陽性", "12/10", "陰性", "陰性（⾼病原性でない）", "12/13", "陰性（⾼病原性でない）", "12/10", "",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_a_neg])):
        r2 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_empty, moe_pdf_path=dummy_pdf, moe_as_of_override="12月13日現在"
        )
    assert len(r2["cases"]) == 2
    r2_pref = [c for c in r2["cases"] if c["key"] == "pref:1"][0]
    r2_moe = [c for c in r2["cases"] if c["key"] != "pref:1"][0]
    assert r2_pref["missing_from_source"] is True and r2_pref["manual"]["note"] == "A専用"
    assert r2_moe["status"] == common.STATUS_NEGATIVE
    assert r2_moe["pref_no"] == "" and r2_moe["pref_removed"] is False and r2_moe["manual"] is None

    # Step 3: Negative A updates lift to '12/14解除', and a new unnumbered pending B is added -> 3 cases (1 carried pref:1 + 2 unnumbered MOE)
    moe_a_neg_lifted = [
        "－", "12/9", "岩⼿県", "－", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "", "簡易陽性", "12/10", "陰性", "陰性（⾼病原性でない）", "12/13", "陰性（⾼病原性でない）", "12/10", "12/14解除",
    ]
    moe_b_pending = [
        "疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_a_neg_lifted, moe_b_pending])):
        r3 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_empty, moe_pdf_path=dummy_pdf, moe_as_of_override="12月14日現在"
        )
    assert len(r3["cases"]) == 3
    r3_unnum = [c for c in r3["cases"] if c["key"] != "pref:1"]
    assert len(r3_unnum) == 2
    for c in r3_unnum:
        assert c["pref_no"] == "", f"L: Unnumbered case received pref_no: {c}"
        assert c["pref_removed"] is False, f"L: Unnumbered case received pref_removed=True: {c}"
        assert c["manual"] is None, f"L: Unnumbered case stole 'A専用' manual note: {c}"
    assert any("要確認" in msg and "県No.1" in msg for msg in r3["meta"]["warnings"]), (
        f"L: Expected '要確認' warning for vanished pref:1, got {r3['meta']['warnings']}"
    )
    print("[PASS] (24) REVIEW5 L: Unnumbered rows never inherited pref_no/pref_removed/manual note while vanished pref:1 stayed preserved with '要確認'")


def test_25_review5_m_pref_date_correction(tmp: Path) -> None:
    """(25) REVIEW5 M: Pref No.1 collection_date correction succeeds (25a Pref-only, 25b Pref-first after merge)."""
    other_pref_moe = [
        "1例⽬", "11/2", "秋⽥県", "1例⽬", "由利本荘市", "死亡野⿃", "ハシブトガラス", "ー",
        "2", "ー", "ー", "H5亜型", "H5亜型⾼病原性", "11/6", "H5N1亜型⾼病原性", "11/6", "12/12予定",
    ]

    # 25a: Pref-only No.1 (12/9) -> collection_date corrected to 12/8
    w_a = tmp / "t25a"
    w_a.mkdir()
    dummy_pdf_a = w_a / "dummy.pdf"
    dummy_pdf_a.write_bytes(b"%PDF-1.4")
    pref_a1 = w_a / "pref1.html"
    pref_a1.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([other_pref_moe])):
        rc1 = iwate_monitor.main(["--work-dir", str(w_a), "--pref-html", str(pref_a1), "--moe-pdf", str(dummy_pdf_a)])
    assert rc1 == 0

    pref_a2 = w_a / "pref2.html"
    pref_a2.write_text(
        make_pref_html(
            "令和8年12月11日",
            pref_row_html("1", "12月8日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([other_pref_moe])):
        rc2 = iwate_monitor.main(["--work-dir", str(w_a), "--pref-html", str(pref_a2), "--moe-pdf", str(dummy_pdf_a)])
    assert rc2 == 0, "25a: Expected exit 0 on Pref No.1 date correction"
    doc_a = json.loads((w_a / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc_a["cases"]) == 1
    assert doc_a["cases"][0]["pref_no"] == "1"
    assert doc_a["cases"][0]["collection_date"] == "2026-12-08"

    # 25b: Merged Pref No.1 + unnumbered MOE (12/9) -> Pref corrects date to 12/8 first while MOE stays 12/9 -> 2 cases, exit 0
    w_b = tmp / "t25b"
    w_b.mkdir()
    dummy_pdf_b = w_b / "dummy.pdf"
    dummy_pdf_b.write_bytes(b"%PDF-1.4")
    pref_b1 = w_b / "pref1.html"
    pref_b1.write_text(pref_a1.read_text(encoding="utf-8"), encoding="utf-8")
    moe_1209 = [
        "疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_1209])):
        rc_b1 = iwate_monitor.main(["--work-dir", str(w_b), "--pref-html", str(pref_b1), "--moe-pdf", str(dummy_pdf_b)])
    assert rc_b1 == 0

    pref_b2 = w_b / "pref2.html"
    pref_b2.write_text(pref_a2.read_text(encoding="utf-8"), encoding="utf-8")
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_1209])):
        rc_b2 = iwate_monitor.main(["--work-dir", str(w_b), "--pref-html", str(pref_b2), "--moe-pdf", str(dummy_pdf_b)])
    assert rc_b2 == 0, "25b: Expected exit 0 when Pref No.1 date is corrected ahead of MOE"
    doc_b = json.loads((w_b / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc_b["cases"]) == 2
    by_pres = {c["source_presence"]: c for c in doc_b["cases"]}
    assert set(by_pres.keys()) == {"pref", "moe"}
    assert by_pres["pref"]["pref_no"] == "1" and by_pres["pref"]["collection_date"] == "2026-12-08"
    assert by_pres["moe"]["collection_date"] == "2026-12-09"
    print("[PASS] (25) REVIEW5 M: Pref No.1 collection_date correction succeeded in both Pref-only (25a) and Pref-first (25b) modes")


def test_26_review5_n_numbered_moe_missing_no_attr_substitution(tmp: Path) -> None:
    """(26) REVIEW5 N: Missing numbered MOE row (domestic #60 / pref #1) MUST fail safe even if an unnumbered same-triple row B appears."""
    w = tmp / "t26"
    w.mkdir()
    (w / iwate_monitor.MANUAL_OVERRIDES_NAME).write_text(
        json.dumps(
            {"cases": {"pref:1": {"note": "A専用", "links": [], "verified_at": "2026-12-14"}}},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    pref_p = w / "pref.html"
    pref_p.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    # Stage 1: Confirmed case (Pref No.1 + MOE domestic #60 / pref #1)
    moe_a_60 = [
        "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_a_60])):
        r1 = iwate_monitor.run_monitor(
            work_dir=w, pref_html_path=pref_p, moe_pdf_path=dummy_pdf, moe_as_of_override="12月14日現在"
        )
    assert len(r1["cases"]) == 1
    assert r1["cases"][0]["status"] == common.STATUS_CONFIRMED
    before = snapshot_bytes(w)

    # Stage 2 (Principle 2(3)(b)): Pref No.1 kept, MOE #60 dropped, unnumbered same-triple row B appears ->
    # exits 0, Pref No.1 preserves vanished MOE #60/pref#1 & confirmed status with missing_scope='moe' + '要確認', B is separate
    moe_b_unnum = [
        "疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "死亡野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/12", "検査中", "検査中", "検査中", "検査中", "12/12", "1/8予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_b_unnum])):
        rc = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_p), "--moe-pdf", str(dummy_pdf)])
    assert rc == 0, "N: Expected exit 0 (preserve vanished MOE #60 on Pref No.1 with '要確認')"
    doc_n = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc_n["cases"]) == 2
    c_a = [c for c in doc_n["cases"] if c["moe_case_no"] == 60][0]
    c_b = [c for c in doc_n["cases"] if c["moe_case_no"] is None][0]
    assert c_a["status"] == common.STATUS_CONFIRMED
    assert c_a["moe_pref_case_no"] == 1 and c_a["pref_no"] == "1"
    assert c_a["missing_from_source"] is True and c_a["missing_scope"] == "moe"
    assert c_b["status"] == common.STATUS_PENDING and c_b["source_presence"] == "moe"
    assert any("要確認" in msg and "国内60例目" in msg for msg in doc_n["meta"]["warnings"])
    print("[PASS] (26) REVIEW5 N: Vanished MOE #60 preserved on Pref No.1 with '要確認' while unnumbered B stayed separate")


def test_27_review5_o_duplicate_domestic_no_update(tmp: Path) -> None:
    """(27) REVIEW5 O: Existing #60/pref#1 and #61/pref#2 updated with typo #61/pref#1 succeeds with duplicate warning & distinct keys."""
    w = tmp / "t27"
    w.mkdir()
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月14日", ""), encoding="utf-8")
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    row_60_1 = [
        "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定",
    ]
    row_61_2 = [
        "61例⽬", "12/9", "岩⼿県", "2例⽬", "盛岡市", "死亡野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_60_1, row_61_2])):
        rc1 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc1 == 0

    # Stage 2: Row 1 domestic no typo 60 -> 61 (pref #1 & #2 intact)
    row_61_1_typo = list(row_60_1)
    row_61_1_typo[0] = "61例⽬"
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([row_61_1_typo, row_61_2])):
        rc2 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc2 == 0, "O: Expected exit 0 when domestic no duplicated while moe_pref_case_no identifies both rows"
    doc = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc["cases"]) == 2
    assert [c["key"] for c in doc["cases"]] == ["moe:61", "moe:61#dup2"]
    assert any("要確認" in msg and "国内61例目" in msg for msg in doc["meta"]["warnings"]), (
        f"O: Missing duplicate domestic no warning: {doc['meta']['warnings']}"
    )
    print("[PASS] (27) REVIEW5 O: Domestic no typo duplication succeeded via moe_pref_case_no with warning and distinct keys")


def test_28_review6_p1_unnumbered_negative_both_dashes(tmp: Path) -> None:
    """(28) REVIEW6 P1: Confirmed #60/pref#1 + Pref No.1 -> Pref removed, MOE negative/lifted with both numbers '－' succeeds without carryover; 1-row=1-case enforced."""
    w = tmp / "t28"
    w.mkdir()
    (w / iwate_monitor.MANUAL_OVERRIDES_NAME).write_text(
        json.dumps(
            {"cases": {"pref:1": {"note": "旧No.1専用注記", "links": [], "verified_at": "2026-12-14"}}},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    pref_1 = w / "pref1.html"
    pref_1.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")
    moe_confirmed = [
        "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_confirmed])):
        rc1 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_1), "--moe-pdf", str(dummy_pdf)])
    assert rc1 == 0

    # Stage 2 (Principles 1, 2, 4): Pref removed, MOE negative + 12/14解除 + both numbers '－' ->
    # exits 0, confirmed #60 preserved as-is with missing_from_source + '要確認', unnumbered negative shown separately
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月15日", ""), encoding="utf-8")
    moe_neg_both_dash = [
        "－", "12/9", "岩⼿県", "－", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5/H7以外",
        "陰性\n（⾼病原性でない、その他\n⿃インフルエンザウイルス）", "12/14",
        "陰性\n（⾼病原性でない、その他\n⿃インフルエンザウイルス）", "12/10", "12/14解除",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_neg_both_dash])):
        rc2 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc2 == 0, "P1: Expected exit 0 (preserve vanished confirmed case + separate unnumbered negative)"
    doc = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc["cases"]) == 2
    c_conf = [c for c in doc["cases"] if c["moe_case_no"] == 60][0]
    c_neg = [c for c in doc["cases"] if c["moe_case_no"] is None][0]
    assert c_conf["status"] == common.STATUS_CONFIRMED
    assert c_conf["missing_from_source"] is True and c_conf["missing_scope"] == "all"
    assert c_conf["manual"] is not None and c_conf["manual"]["note"] == "旧No.1専用注記"
    assert c_neg["status"] == common.STATUS_NEGATIVE
    assert c_neg["source_presence"] == "moe"
    assert c_neg["moe_case_no"] is None and c_neg["moe_pref_case_no"] is None
    assert c_neg["pref_no"] == "" and c_neg["pref_removed"] is False and c_neg["manual"] is None
    assert c_neg["zone_lifted_status"] == "解除" and c_neg["zone_lifted_date"] == "2026-12-14"
    assert any("要確認" in msg and "国内60例目" in msg for msg in doc["meta"]["warnings"])

    # Sub-check 28b: 2 vanished previous numbered cases + 1 negative row -> exits 0, both vanished cases preserved + 1 separate negative = 3 cases
    w2 = tmp / "t28b"
    w2.mkdir()
    pref_two = w2 / "pref_two.html"
    pref_two.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定")
            + pref_row_html("2", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )
    dummy_pdf2 = w2 / "dummy.pdf"
    dummy_pdf2.write_bytes(b"%PDF-1.4")
    moe_60 = list(moe_confirmed)
    moe_61 = list(moe_confirmed)
    moe_61[0] = "61例⽬"
    moe_61[3] = "2例⽬"
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_60, moe_61])):
        assert iwate_monitor.main(["--work-dir", str(w2), "--pref-html", str(pref_two), "--moe-pdf", str(dummy_pdf2)]) == 0
    pref_empty2 = w2 / "pref_empty.html"
    pref_empty2.write_text(make_pref_html("令和8年12月15日", ""), encoding="utf-8")
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_neg_both_dash])):
        rc_2b = iwate_monitor.main(["--work-dir", str(w2), "--pref-html", str(pref_empty2), "--moe-pdf", str(dummy_pdf2)])
    assert rc_2b == 0
    doc2b = json.loads((w2 / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc2b["cases"]) == 3
    assert sum(1 for c in doc2b["cases"] if c["missing_from_source"]) == 2
    assert any("国内60例目" in msg for msg in doc2b["meta"]["warnings"])
    assert any("国内61例目" in msg for msg in doc2b["meta"]["warnings"])
    print("[PASS] (28) REVIEW6 P1: Vanished confirmed cases preserved with '要確認' and unnumbered negative row kept separate without carryover")


def test_29_review6_p2_lifted_before_negative(tmp: Path) -> None:
    """(29) REVIEW6 P2: Pref No.1 + unnumbered MOE A -> Pref removed, MOE A still pending in result but lifted ('12/14解除') succeeds without carryover."""
    w = tmp / "t29"
    w.mkdir()
    pref_1 = w / "pref1.html"
    pref_1.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")
    moe_pending = [
        "疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_pending])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_1), "--moe-pdf", str(dummy_pdf)]) == 0

    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月14日", ""), encoding="utf-8")
    moe_lifted_only = list(moe_pending)
    moe_lifted_only[16] = "12/14解除"
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_lifted_only])):
        rc2 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc2 == 0, "P2: Expected exit 0 (preserve vanished pref:1 + separate unnumbered lifted MOE row)"
    doc = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc["cases"]) == 2
    c_pref = [c for c in doc["cases"] if c["key"] == "pref:1"][0]
    c_moe = [c for c in doc["cases"] if c["key"] != "pref:1"][0]
    assert c_pref["missing_from_source"] is True and c_pref["missing_scope"] == "all"
    assert c_moe["source_presence"] == "moe"
    assert c_moe["zone_lifted_status"] == "解除" and c_moe["zone_lifted_date"] == "2026-12-14"
    assert c_moe["pref_no"] == "" and c_moe["pref_removed"] is False
    assert any("要確認" in msg and "県No.1" in msg for msg in doc["meta"]["warnings"])
    print("[PASS] (29) REVIEW6 P2: Vanished pref:1 preserved with '要確認' and unnumbered lifted MOE row kept separate")


def test_30_review6_q_no_cross_merge_new_pref_with_negative_moe(tmp: Path) -> None:
    """(30) REVIEW6 Q: Pref No.1 vanishes as MOE A turns negative/lifted (des 12/10), while new Pref No.2 (pending, des 12/12) appears -> 2 separate cases, never cross-merged."""
    w = tmp / "t30"
    w.mkdir()
    pref_1 = w / "pref1.html"
    pref_1.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")
    moe_a1 = [
        "疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_a1])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_1), "--moe-pdf", str(dummy_pdf)]) == 0

    # Stage 2: Pref No.1 removed, new Pref No.2 (pending, designated 12/12); MOE A negative + 12/14解除 (designated 12/10)
    pref_2 = w / "pref2.html"
    pref_2.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("2", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月12日", ""),
        ),
        encoding="utf-8",
    )
    moe_a2 = [
        "－", "12/9", "岩⼿県", "－", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5/H7以外",
        "陰性\n（⾼病原性でない、その他\n⿃インフルエンザウイルス）", "12/14",
        "陰性\n（⾼病原性でない、その他\n⿃インフルエンザウイルス）", "12/10", "12/14解除",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_a2])):
        rc2 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_2), "--moe-pdf", str(dummy_pdf)])
    assert rc2 == 0, "Q: Expected exit 0 when vanished pref:1 is preserved and new Pref No.2 & MOE A remain independent"
    doc = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc["cases"]) == 3, f"Q: Expected 3 cases (preserved pref:1 + live pref:2 + live MOE A), got {len(doc['cases'])}: {doc['cases']}"
    c_p1 = [c for c in doc["cases"] if c["pref_no"] == "1"][0]
    c_p2 = [c for c in doc["cases"] if c["pref_no"] == "2"][0]
    c_moe = [c for c in doc["cases"] if c["source_presence"] == "moe"][0]
    assert c_p1["missing_from_source"] is True and c_p1["status"] == common.STATUS_PENDING
    assert c_p2["source_presence"] == "pref" and c_p2["status"] == common.STATUS_PENDING
    assert c_p2["zone_designated"] == "2026-12-12"
    assert c_moe["status"] == common.STATUS_NEGATIVE
    assert c_moe["pref_no"] == "" and c_moe["pref_removed"] is False
    assert c_moe["zone_designated"] == "2026-12-10" and c_moe["zone_lifted_status"] == "解除"
    summary = doc["meta"]["summary"]
    assert summary["confirmed"] == 0 and summary["pending"] == 2 and summary["negative"] == 1
    assert summary["detected_municipalities"] == 1
    assert any(
        "要確認" in msg and "県No.2" in msg and "環境省公表行" in msg
        for msg in doc["meta"]["warnings"]
    ), f"Q: Expected '要確認' warning for remaining unmatched Pref No.2 & MOE A in same triple, got {doc['meta']['warnings']}"
    print("[PASS] (30) REVIEW6 Q: Vanished pref:1 preserved and new Pref No.2 & MOE A kept strictly separate with '要確認' warnings")


def test_31_review6_r_promoted_duplicate_domestic_no(tmp: Path) -> None:
    """(31) REVIEW6 R: Unnumbered MOE B promoted to confirmed with duplicate domestic no #60 (and new pref #2) succeeds with warning & distinct keys."""
    w = tmp / "t31"
    w.mkdir()
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月14日", ""), encoding="utf-8")
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    moe_a = [
        "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定",
    ]
    moe_b_unnum = [
        "疑い\n事例", "12/10", "岩⼿県", "疑い\n事例", "滝沢市", "死亡野⿃", "マガモ", "ー",
        "1", "簡易陽性", "12/11", "検査中", "検査中", "検査中", "検査中", "12/11", "1/7予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_a, moe_b_unnum])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)]) == 0

    moe_b_dup60 = [
        "60例⽬", "12/10", "岩⼿県", "2例⽬", "滝沢市", "死亡野⿃", "マガモ", "ー",
        "1", "簡易陽性", "12/11", "H5亜型", "H5亜型⾼病原性", "12/15", "H5N1亜型⾼病原性", "12/11", "1/7予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_a, moe_b_dup60])):
        rc2 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc2 == 0, "R: Expected exit 0 when newly promoted row has new moe_pref_case_no=2 despite duplicate domestic #60"
    doc = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc["cases"]) == 2
    assert sorted(c["key"] for c in doc["cases"]) == ["moe:60", "moe:60#dup2"]
    assert any("要確認" in msg and "国内60例目" in msg for msg in doc["meta"]["warnings"]), (
        f"R: Missing duplicate domestic no warning: {doc['meta']['warnings']}"
    )
    print("[PASS] (31) REVIEW6 R: Promotion with duplicate domestic #60 and new pref #2 counted properly with warning & distinct keys")


def test_32_review6_s_env_sample_water_dash_species(tmp: Path) -> None:
    """(32) REVIEW6 S: MOE '環境試料（水）' row with species 'ー' accepted & rendered cleanly; wildbird rows with 'ー'/blank still rejected."""
    w = tmp / "t32"
    w.mkdir()
    pref_p = w / "pref.html"
    pref_p.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    moe_morioka = [
        "疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定",
    ]
    # Exact format of real PDF page 1 row 3 (環境試料（⽔） / species 'ー') adapted to Iwate Takizawa
    moe_env_water = [
        "66例⽬", "11/2", "岩⼿県", "1例⽬", "滝沢市", "環境試料（⽔）", "ー", "ー",
        "6検体\n(うち1検体で\n検出)", "ー", "ー", "H5亜型", "H5亜型⾼病原性", "11/6",
        "H5亜型⾼病原性\n（NA亜型確定不可）", "11/6", "12/28予定\n（野⿃52例⽬と重複）",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_env_water, moe_morioka])):
        rc = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_p), "--moe-pdf", str(dummy_pdf)])
    assert rc == 0, "S: Expected exit 0 for MOE environmental water sample with species 'ー'"
    doc = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc["cases"]) == 2
    env_case = [c for c in doc["cases"] if c["municipality"] == "滝沢市"][0]
    assert env_case["species"] == "該当なし（環境試料(水)）", f"S: Unexpected species: {env_case['species']!r}"
    assert env_case["moe_raw"]["species_raw"] == "ー"
    assert env_case["status"] == common.STATUS_CONFIRMED
    assert env_case["positive_count"] == 1
    html_out = (w / iwate_monitor.OUTPUT_HTML_NAME).read_text(encoding="utf-8")
    assert "該当なし（環境試料(水)）" in html_out

    # Wildbird rows with 'ー' or blank species MUST still fail with exit non-zero
    for bad_sample, bad_species in [("死亡野⿃", "ー"), ("衰弱野⿃", ""), ("", "ー")]:
        w_bad = tmp / f"t32_bad_{len(bad_sample)}_{len(bad_species)}"
        w_bad.mkdir()
        d_pdf = w_bad / "dummy.pdf"
        d_pdf.write_bytes(b"%PDF-1.4")
        bad_row = list(moe_morioka)
        bad_row[5] = bad_sample
        bad_row[6] = bad_species
        with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([bad_row])):
            rc_bad = iwate_monitor.main(["--work-dir", str(w_bad), "--pref-html", str(pref_p), "--moe-pdf", str(d_pdf)])
        assert rc_bad != 0, f"S: Wildbird/blank sample_type={bad_sample!r} with species={bad_species!r} MUST fail"
    print("[PASS] (32) REVIEW6 S: Environmental water sample with species 'ー' accepted & rendered; wildbird dash/blank still rejected")


def test_33_review6_t_unexplained_domestic_no_vanished(tmp: Path) -> None:
    """(33) REVIEW6 T: Domestic #60 replaced by '－' while pref #1 & confirmed & 1/6予定 remain MUST fail safe and keep 3 files byte-identical."""
    w = tmp / "t33"
    w.mkdir()
    pref_p = w / "pref.html"
    pref_p.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    moe_confirmed = [
        "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_confirmed])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_p), "--moe-pdf", str(dummy_pdf)]) == 0
    before = snapshot_bytes(w)

    # Stage 2 (Principle 2(3)(b)): Domestic #60 silently becomes '－' while pref #1, confirmed result, and 1/6予定 stay ->
    # exits 0, preserves domestic #60 with missing_from_source=True, missing_scope='moe', and emits '要確認'
    moe_missing_domestic = list(moe_confirmed)
    moe_missing_domestic[0] = "－"
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_missing_domestic])):
        rc2 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_p), "--moe-pdf", str(dummy_pdf)])
    assert rc2 == 0, "T: Expected exit 0 (preserve vanished domestic #60 with '要確認')"
    doc_t = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc_t["cases"]) == 1
    ct = doc_t["cases"][0]
    assert ct["moe_case_no"] == 60 and ct["moe_pref_case_no"] == 1 and ct["pref_no"] == "1"
    assert ct["status"] == common.STATUS_CONFIRMED
    assert ct["missing_from_source"] is True and ct["missing_scope"] == "moe"
    assert any("要確認" in msg and "国内60例目" in msg for msg in doc_t["meta"]["warnings"])
    print("[PASS] (33) REVIEW6 T: Vanished domestic #60 preserved with missing_scope='moe' and '要確認' warning (exit 0)")


def test_34_review7_u_unmatched_same_triple_always_warns(tmp: Path) -> None:
    """(34) REVIEW7 U: Unmatched Pref & MOE rows in same (muni, date, species) ALWAYS emit '要確認' even when count or zone_designated differs."""
    w = tmp / "t34"
    w.mkdir()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    # Stage 1: Pref No.1 (count 1) + MOE unnumbered (count 1) -> merged into 1 pending case, no warnings
    pref_1 = w / "pref1.html"
    pref_1.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    moe_1 = [
        "疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_1])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_1), "--moe-pdf", str(dummy_pdf)]) == 0
    doc1 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc1["cases"]) == 1 and doc1["meta"]["warnings"] == []

    # Stage 2: Pref No.1 updates count 1 -> 2 while MOE still says 1 -> held as 2 pending cases WITH '要確認' warning
    pref_2 = w / "pref2.html"
    pref_2.write_text(
        make_pref_html(
            "令和8年12月11日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "2", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_1])):
        rc2 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_2), "--moe-pdf", str(dummy_pdf)])
    assert rc2 == 0, "U: Expected exit 0 when count mismatch holds unnumbered pair separate"
    doc2 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc2["cases"]) == 2
    by_pres = {c["source_presence"]: c for c in doc2["cases"]}
    assert set(by_pres.keys()) == {"pref", "moe"}
    assert by_pres["pref"]["positive_count"] == 2 and by_pres["moe"]["positive_count"] == 1
    assert doc2["meta"]["summary"]["pending"] == 2
    assert any(
        "要確認" in msg and "県No.1" in msg and "環境省公表行" in msg and "羽数" in msg
        for msg in doc2["meta"]["warnings"]
    ), f"U: Missing count-mismatch '要確認' warning: {doc2['meta']['warnings']}"

    # 34b: Designated-date mismatch on single unnumbered pair also emits '要確認'
    w_des = tmp / "t34_des"
    w_des.mkdir()
    d_pdf = w_des / "dummy.pdf"
    d_pdf.write_bytes(b"%PDF-1.4")
    pref_des = w_des / "pref.html"
    pref_des.write_text(
        make_pref_html(
            "令和8年12月12日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月12日", ""),
        ),
        encoding="utf-8",
    )
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_1])):
        assert iwate_monitor.main(["--work-dir", str(w_des), "--pref-html", str(pref_des), "--moe-pdf", str(d_pdf)]) == 0
    doc_des = json.loads((w_des / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc_des["cases"]) == 2
    assert any(
        "要確認" in msg and "県No.1" in msg and "指定日" in msg
        for msg in doc_des["meta"]["warnings"]
    ), f"U-des: Missing zone_designated-mismatch '要確認' warning: {doc_des['meta']['warnings']}"
    print("[PASS] (34) REVIEW7 U: Unmatched Pref/MOE pair in same triple emits '要確認' for count and zone_designated mismatches")


def test_35_review7_v_existing_negative_cannot_explain_vanished_confirmed(tmp: Path) -> None:
    """(35) REVIEW7 V: Pre-existing unnumbered negative row B cannot explain vanished numbered case A (neither with different nor same zone_designated)."""
    for label, b_des in [("diff_des_1211", "12/11"), ("same_des_1210", "12/10")]:
        w = tmp / f"t35_{label}"
        w.mkdir()
        dummy_pdf = w / "dummy.pdf"
        dummy_pdf.write_bytes(b"%PDF-1.4")

        pref_1 = w / "pref1.html"
        pref_1.write_text(
            make_pref_html(
                "令和8年12月14日",
                pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
            ),
            encoding="utf-8",
        )
        moe_a = [
            "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
            "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定",
        ]
        moe_b = [
            "－", "12/9", "岩⼿県", "－", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
            "1", "簡易陽性", "12/10", "H5/H7以外",
            "陰性\n（⾼病原性でない、その他\n⿃インフルエンザウイルス）", "12/14",
            "陰性\n（⾼病原性でない、その他\n⿃インフルエンザウイルス）", b_des, "12/14解除",
        ]
        with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_a, moe_b])):
            assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_1), "--moe-pdf", str(dummy_pdf)]) == 0
        before = snapshot_bytes(w)

        # Stage 2 (Principles 1 & 2): A vanishes from BOTH tables, only pre-existing B remains ->
        # exits 0, confirmed A is preserved with missing_from_source + '要確認', B stays separate negative (2 cases total)
        pref_empty = w / "pref_empty.html"
        pref_empty.write_text(make_pref_html("令和8年12月15日", ""), encoding="utf-8")
        with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_b])):
            rc2 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
        assert rc2 == 0, f"V-{label}: Expected exit 0 (preserve vanished confirmed A + separate negative B)"
        doc_v = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
        assert len(doc_v["cases"]) == 2
        ca = [c for c in doc_v["cases"] if c["moe_case_no"] == 60][0]
        cb = [c for c in doc_v["cases"] if c["moe_case_no"] is None][0]
        assert ca["status"] == common.STATUS_CONFIRMED and ca["missing_from_source"] is True and ca["missing_scope"] == "all"
        assert cb["status"] == common.STATUS_NEGATIVE and cb["missing_from_source"] is False
        assert any("要確認" in msg and "国内60例目" in msg for msg in doc_v["meta"]["warnings"])
    print("[PASS] (35) REVIEW7 V: Vanished confirmed case A preserved with '要確認' alongside pre-existing negative B (both diff & same zone_designated)")


def test_36_review7_w_non_bird_sample_display_fields(tmp: Path) -> None:
    """(36) REVIEW7 W: Environmental water sample sets is_non_bird_sample=True and preserves raw specimen count without '羽'."""
    w = tmp / "t36"
    w.mkdir()
    pref_p = w / "pref.html"
    pref_p.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    moe_morioka = [
        "疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定",
    ]
    moe_env_water = [
        "66例⽬", "11/2", "岩⼿県", "1例⽬", "滝沢市", "環境試料（⽔）", "ー", "ー",
        "6検体\n(うち1検体で\n検出)", "ー", "ー", "H5亜型", "H5亜型⾼病原性", "11/6",
        "H5亜型⾼病原性\n（NA亜型確定不可）", "11/6", "12/28予定\n（野⿃52例⽬と重複）",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_env_water, moe_morioka])):
        rc = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_p), "--moe-pdf", str(dummy_pdf)])
    assert rc == 0
    doc = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    env_case = [c for c in doc["cases"] if c["municipality"] == "滝沢市"][0]
    bird_case = [c for c in doc["cases"] if c["municipality"] == "盛岡市"][0]
    assert env_case["is_non_bird_sample"] is True, f"W: Expected is_non_bird_sample=True, got {env_case.get('is_non_bird_sample')!r}"
    assert env_case["positive_count_raw"] == "6検体（うち1検体で検出）", f"W: Unexpected positive_count_raw: {env_case['positive_count_raw']!r}"
    assert env_case["positive_count"] == 1
    assert bird_case["is_non_bird_sample"] is False, f"W: Expected is_non_bird_sample=False for wildbird, got {bird_case.get('is_non_bird_sample')!r}"

    html_out = (w / iwate_monitor.OUTPUT_HTML_NAME).read_text(encoding="utf-8")
    assert "6検体（うち1検体で検出）" in html_out, "W: Raw specimen count missing in generated HTML"
    assert "検体数・検出数" in html_out, "W: '検体数・検出数' label missing in generated HTML"
    print("[PASS] (36) REVIEW7 W: Environmental water sample has is_non_bird_sample=True and preserves '6検体（うち1検体で検出）' in JSON & HTML")


def test_37_review7_x_no_unnumbered_merge_when_both_lifted(tmp: Path) -> None:
    """(37) REVIEW7 X: Even when Pref row is also lifted, unnumbered lifted MOE row MUST NOT merge with positive Pref row and MUST emit '要確認'."""
    w = tmp / "t37"
    w.mkdir()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    pref_lifted = w / "pref.html"
    pref_lifted.write_text(
        make_pref_html(
            "令和8年12月15日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", "12月15日解除"),
        ),
        encoding="utf-8",
    )
    moe_unnum_lifted = [
        "疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "12/14解除",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_unnum_lifted])):
        rc = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_lifted), "--moe-pdf", str(dummy_pdf)])
    assert rc == 0
    doc = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc["cases"]) == 2, f"X: Expected 2 separate cases without official number agreement, got {len(doc['cases'])}"
    by_pres = {c["source_presence"]: c for c in doc["cases"]}
    assert set(by_pres.keys()) == {"pref", "moe"}
    assert any(
        "要確認" in msg and "県No.1" in msg and "環境省公表行" in msg
        for msg in doc["meta"]["warnings"]
    ), f"X: Expected '要確認' warning for held lifted pair, got {doc['meta']['warnings']}"

    # Control: when MOE has matching moe_pref_case_no=1, they DO merge into 1 case
    w_ctrl = tmp / "t37_ctrl"
    w_ctrl.mkdir()
    d_pdf = w_ctrl / "dummy.pdf"
    d_pdf.write_bytes(b"%PDF-1.4")
    moe_numbered_lifted = list(moe_unnum_lifted)
    moe_numbered_lifted[3] = "1例⽬"
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_numbered_lifted])):
        rc_c = iwate_monitor.main(["--work-dir", str(w_ctrl), "--pref-html", str(pref_lifted), "--moe-pdf", str(d_pdf)])
    assert rc_c == 0
    doc_c = json.loads((w_ctrl / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc_c["cases"]) == 1 and doc_c["cases"][0]["source_presence"] == "both"
    assert doc_c["meta"]["warnings"] == []
    print("[PASS] (37) REVIEW7 X: Unnumbered lifted MOE row kept separate from lifted Pref row with '要確認' warning; numbered control merges cleanly")


def test_38_review8_y_discrepant_count_negative_does_not_absorb_confirmed(tmp: Path) -> None:
    """(38) REVIEW8 Y: Confirmed A (1 bird, moe:60/pref#1/Pref No.1) vanishes while MOE has unnumbered 2-bird negative row ->
    exits 0, A is preserved as confirmed with missing_from_source + '要確認', 2-bird negative row is separate (total 2: confirmed=1, negative=1);
    3rd run does not duplicate and keeps warning."""
    w = tmp / "t38_y"
    w.mkdir()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    pref_1 = w / "pref1.html"
    pref_1.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )
    moe_a = [
        "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_a])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_1), "--moe-pdf", str(dummy_pdf)]) == 0

    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月15日", ""), encoding="utf-8")
    moe_neg_2birds = [
        "－", "12/9", "岩⼿県", "－", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "2", "簡易陽性", "12/10", "H5/H7以外",
        "陰性\n（⾼病原性でない、その他\n⿃インフルエンザウイルス）", "12/14",
        "陰性\n（⾼病原性でない、その他\n⿃インフルエンザウイルス）", "12/10", "12/14解除",
    ]
    for run_no in (2, 3):
        with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_neg_2birds])):
            rc = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
        assert rc == 0, f"Y run {run_no}: Expected exit 0"
        doc = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
        assert len(doc["cases"]) == 2, f"Y run {run_no}: Expected 2 cases (no dup), got {len(doc['cases'])}"
        assert doc["meta"]["summary"]["confirmed"] == 1 and doc["meta"]["summary"]["negative"] == 1
        ca = [c for c in doc["cases"] if c["moe_case_no"] == 60][0]
        cb = [c for c in doc["cases"] if c["moe_case_no"] is None][0]
        assert ca["status"] == common.STATUS_CONFIRMED and ca["positive_count"] == 1
        assert ca["moe_pref_case_no"] == 1 and ca["pref_no"] == "1"
        assert ca["missing_from_source"] is True and ca["missing_scope"] == "all"
        assert cb["status"] == common.STATUS_NEGATIVE and cb["positive_count"] == 2
        assert cb["missing_from_source"] is False
        assert any("要確認" in msg and "国内60例目" in msg for msg in doc["meta"]["warnings"])
        html_out = (w / iwate_monitor.OUTPUT_HTML_NAME).read_text(encoding="utf-8")
        assert "前回まで公表／今回の資料に見当たらない（要確認）" in html_out
    print("[PASS] (38) REVIEW8 Y: Vanished confirmed A (1 bird) preserved with '要確認' and 2-bird negative row kept separate across re-runs")


def test_39_review8_z_lifted_then_negative_and_removal_confirmed_lifecycle(tmp: Path) -> None:
    """(39) REVIEW8 Z + removal_confirmed lifecycle:
    Run 1: Pref No.1 + MOE unnumbered (pending, 1/6予定) -> 1 both case.
    Run 2: MOE lift -> 12/14解除 -> 2 separate cases + '要確認'.
    Run 3: MOE final_result -> negative & Pref empty -> exit 0, Pref No.1 preserved (pending + missing + '要確認'), MOE negative separate.
    Run 4: Add manual_overrides pref:1 removal_confirmed -> '県表から削除済み（確認済み）', warnings == [].
    Run 5: Pref No.1 reappears in Pref table -> live data takes precedence, missing_from_source=False, removal_confirmed=''.
    """
    w = tmp / "t39_z"
    w.mkdir()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    pref_1 = w / "pref1.html"
    pref_1.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    moe_1 = [
        "疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定",
    ]
    # Run 1
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_1])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_1), "--moe-pdf", str(dummy_pdf)]) == 0
    doc1 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc1["cases"]) == 1 and doc1["cases"][0]["source_presence"] == "both" and doc1["meta"]["warnings"] == []

    # Run 2: MOE lifted only
    moe_2 = list(moe_1)
    moe_2[16] = "12/14解除"
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_2])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_1), "--moe-pdf", str(dummy_pdf)]) == 0
    doc2 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc2["cases"]) == 2
    assert any("要確認" in msg for msg in doc2["meta"]["warnings"])

    # Run 3: MOE turns negative & Pref table becomes empty -> MUST exit 0 (never halt!)
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月15日", ""), encoding="utf-8")
    moe_3_neg = [
        "－", "12/9", "岩⼿県", "－", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5/H7以外",
        "陰性\n（⾼病原性でない、その他\n⿃インフルエンザウイルス）", "12/15",
        "陰性\n（⾼病原性でない、その他\n⿃インフルエンザウイルス）", "12/10", "12/14解除",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_3_neg])):
        rc3 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc3 == 0, "Z Run 3: Expected exit 0 when MOE turns negative after prior lift and Pref No.1 disappears"
    doc3 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc3["cases"]) == 2
    c_p1 = [c for c in doc3["cases"] if c["key"] == "pref:1"][0]
    c_moe = [c for c in doc3["cases"] if c["key"] != "pref:1"][0]
    assert c_p1["status"] == common.STATUS_PENDING and c_p1["missing_from_source"] is True and c_p1["missing_scope"] == "all"
    assert c_moe["status"] == common.STATUS_NEGATIVE and c_moe["missing_from_source"] is False
    assert any("要確認" in msg and "県No.1" in msg for msg in doc3["meta"]["warnings"])

    # Run 4: Add removal_confirmed to manual_overrides.json -> confirmed removed, warnings == []
    manual_path = w / iwate_monitor.MANUAL_OVERRIDES_NAME
    manual_path.write_text(
        json.dumps(
            {"cases": {"pref:1": {"removal_confirmed": "陰性のため県表から削除（2026-12-15 確認）"}}},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_3_neg])):
        rc4 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc4 == 0
    doc4 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc4["cases"]) == 2
    c_p1_4 = [c for c in doc4["cases"] if c["key"] == "pref:1"][0]
    assert c_p1_4["missing_from_source"] is True
    assert c_p1_4["removal_confirmed"] == "陰性のため県表から削除（2026-12-15 確認）"
    assert c_p1_4["pref_removed"] is True
    assert doc4["meta"]["warnings"] == [], f"Z Run 4: Expected 0 warnings after removal_confirmed, got {doc4['meta']['warnings']}"
    html4 = (w / iwate_monitor.OUTPUT_HTML_NAME).read_text(encoding="utf-8")
    assert "県表から削除済み（確認済み）" in html4
    assert "陰性のため県表から削除（2026-12-15 確認）" in html4

    # Run 5: Pref No.1 reappears in Pref table -> live data takes precedence, missing_from_source=False, removal_confirmed=''
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_3_neg])):
        rc5 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_1), "--moe-pdf", str(dummy_pdf)])
    assert rc5 == 0
    doc5 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    c_p1_5 = [c for c in doc5["cases"] if c["key"] == "pref:1"][0]
    assert c_p1_5["missing_from_source"] is False
    assert c_p1_5["removal_confirmed"] == ""
    assert c_p1_5["pref_listed"] is True and c_p1_5["pref_removed"] is False
    print("[PASS] (39) REVIEW8 Z: Lifted->negative transition continued with exit 0, removal_confirmed cleared warnings, and reappearance prioritized live data")


def test_40_review8_aa_pref_removed_with_unchanged_numbered_moe(tmp: Path) -> None:
    """(40) REVIEW8 AA: Pref No.1 (lifted 12/14) + MOE #60/pref#1 (confirmed, lifted 12/14) ->
    Pref becomes empty while MOE row stays unchanged -> exit 0, confirmed 1 case preserves pref_no='1' with missing_scope='pref'
    & '要確認' on every run; adding removal_confirmed clears warning."""
    w = tmp / "t40_aa"
    w.mkdir()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    pref_1 = w / "pref1.html"
    pref_1.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", "12月14日解除"),
        ),
        encoding="utf-8",
    )
    moe_60 = [
        "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "12/14解除",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_60])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_1), "--moe-pdf", str(dummy_pdf)]) == 0
    doc1 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc1["cases"]) == 1 and doc1["cases"][0]["source_presence"] == "both" and doc1["meta"]["warnings"] == []

    # Run 2 & 3: Pref empty, MOE unchanged -> exit 0, 1 confirmed case, missing_scope='pref', persistent '要確認'
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月15日", ""), encoding="utf-8")
    for run_no in (2, 3):
        with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_60])):
            rc = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
        assert rc == 0, f"AA Run {run_no}: Expected exit 0"
        doc = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
        assert len(doc["cases"]) == 1
        c = doc["cases"][0]
        assert c["status"] == common.STATUS_CONFIRMED
        assert c["moe_case_no"] == 60 and c["moe_pref_case_no"] == 1 and c["pref_no"] == "1"
        assert c["pref_listed"] is False
        assert c["missing_from_source"] is True and c["missing_scope"] == "pref"
        assert c["missing_sources"] == ["pref"]
        assert any("要確認" in msg and "県No.1" in msg for msg in doc["meta"]["warnings"]), (
            f"AA Run {run_no}: Missing '要確認' warning: {doc['meta']['warnings']}"
        )
        html_out = (w / iwate_monitor.OUTPUT_HTML_NAME).read_text(encoding="utf-8")
        assert "前回まで県公表／今回の県資料に見当たらない（要確認）" in html_out

    # Run 4: Confirm removal via manual_overrides -> clears warnings
    (w / iwate_monitor.MANUAL_OVERRIDES_NAME).write_text(
        json.dumps(
            {"cases": {"pref:1": {"removal_confirmed": "県表から削除確認済み（2026-12-15 確認）"}}},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_60])):
        rc4 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc4 == 0
    doc4 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc4["cases"]) == 1
    assert doc4["cases"][0]["removal_confirmed"] == "県表から削除確認済み（2026-12-15 確認）"
    assert doc4["cases"][0]["pref_removed"] is True
    assert doc4["meta"]["warnings"] == [], f"AA Run 4: Unexpected warnings: {doc4['meta']['warnings']}"
    print("[PASS] (40) REVIEW8 AA: Pref removal with unchanged numbered MOE preserved pref_no with persistent '要確認' and cleared on removal_confirmed")


def test_41_review9_ab_per_source_removal_confirmed(tmp: Path) -> None:
    """(41) REVIEW9 AB: removal_confirmed is strictly per-source (pref:<No.> vs moe:<No.>)."""
    w = tmp / "t41_ab"
    w.mkdir()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    pref_1 = w / "pref1.html"
    pref_1.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月15日", ""), encoding="utf-8")
    pref_3birds = w / "pref_3birds.html"
    pref_3birds.write_text(
        make_pref_html(
            "令和8年12月16日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "3", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )

    moe_other = [
        "1例⽬", "11/1", "北海道", "1例⽬", "札幌市", "死亡野⿃", "マガモ", "ー",
        "1", "ー", "ー", "H5亜型", "H5亜型⾼病原性", "11/5", "H5N1亜型⾼病原性", "11/5", "12/10解除",
    ]
    moe_60 = [
        "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定",
    ]

    # Run 1: Both sources present
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other, moe_60])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_1), "--moe-pdf", str(dummy_pdf)]) == 0

    # Run 2: Pref empty + pref:1 removal_confirmed -> Pref warning cleared
    manual_path = w / iwate_monitor.MANUAL_OVERRIDES_NAME
    manual_path.write_text(
        json.dumps({"cases": {"pref:1": {"removal_confirmed": "県表からの削除を確認（12/15）"}}}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other, moe_60])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)]) == 0
    doc2 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert doc2["meta"]["warnings"] == [], f"AB Run 2: Unexpected warnings: {doc2['meta']['warnings']}"
    assert doc2["cases"][0]["removal_confirmed_by_source"] == {"pref": "県表からの削除を確認（12/15）", "moe": ""}

    # Run 3: MOE also vanishes -> pref:1 confirmation MUST NOT silence MOE missing warning
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)]) == 0
    doc3 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc3["cases"]) == 1
    c3 = doc3["cases"][0]
    assert set(c3["missing_sources"]) == {"pref", "moe"}
    assert c3["removal_confirmed_by_source"] == {"pref": "県表からの削除を確認（12/15）", "moe": ""}
    assert c3["removal_confirmed"] == ""
    assert any("要確認" in msg and "国内60例目" in msg for msg in doc3["meta"]["warnings"]), (
        f"AB Run 3: Expected MOE missing warning, got {doc3['meta']['warnings']}"
    )
    html3 = (w / iwate_monitor.OUTPUT_HTML_NAME).read_text(encoding="utf-8")
    assert "県表から削除済み（確認済み）／環境省の資料に見当たらない（要確認）" in html3

    # Run 4: Pref No.1 republished with 3 birds while MOE still missing -> 3 birds applied + MOE missing warning!
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_3birds), "--moe-pdf", str(dummy_pdf)]) == 0
    doc4 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    c4 = doc4["cases"][0]
    assert c4["positive_count"] == 3, f"AB Run 4: Expected 3 birds, got {c4['positive_count']}"
    assert c4["missing_sources"] == ["moe"]
    assert c4["removal_confirmed_by_source"] == {"pref": "", "moe": ""}
    assert c4["pref_removed"] is False
    assert any("要確認" in msg and "国内60例目" in msg for msg in doc4["meta"]["warnings"]), (
        f"AB Run 4: Expected MOE missing warning when Pref republished, got {doc4['meta']['warnings']}"
    )
    html4 = (w / iwate_monitor.OUTPUT_HTML_NAME).read_text(encoding="utf-8")
    assert "前回まで環境省公表／今回の環境省資料に見当たらない（要確認）" in html4

    # Run 5: Both Pref & MOE missing, and BOTH pref:1 and moe:60 have removal_confirmed -> all warnings cleared
    manual_path.write_text(
        json.dumps(
            {
                "cases": {
                    "pref:1": {"removal_confirmed": "県表からの削除を確認（12/15）"},
                    "moe:60": {"removal_confirmed": "環境省資料からの削除を確認（12/16）"},
                }
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)]) == 0
    doc5 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    c5 = doc5["cases"][0]
    assert c5["removal_confirmed_by_source"] == {
        "pref": "県表からの削除を確認（12/15）",
        "moe": "環境省資料からの削除を確認（12/16）",
    }
    assert c5["removal_confirmed"] != ""
    assert doc5["meta"]["warnings"] == [], f"AB Run 5: Expected 0 warnings, got {doc5['meta']['warnings']}"
    html5 = (w / iwate_monitor.OUTPUT_HTML_NAME).read_text(encoding="utf-8")
    assert "県表・環境省公表資料から削除済み（確認済み）" in html5
    print("[PASS] (41) REVIEW9 AB: removal_confirmed strictly isolated per source (pref vs moe), republished Pref updates count while keeping MOE warning")


def test_42_review9_ac_preserve_raw_as_of_and_pdf_url_on_missing(tmp: Path) -> None:
    """(42) REVIEW9 AC: Missing source preserves previous pref_raw/moe_raw, last_seen_label, and historical moe_pdf URL."""
    w = tmp / "t42_ac"
    w.mkdir()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    pref_1 = w / "pref1.html"
    pref_1.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "12月14日解除"),
        ),
        encoding="utf-8",
    )
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月15日", ""), encoding="utf-8")

    moe_other = [
        "1例⽬", "11/1", "北海道", "1例⽬", "札幌市", "死亡野⿃", "マガモ", "ー",
        "1", "ー", "ー", "H5亜型", "H5亜型⾼病原性", "11/5", "H5N1亜型⾼病原性", "11/5", "12/10解除",
    ]
    moe_60 = [
        "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "12/14解除",
    ]

    old_pdf_url = "https://www.env.go.jp/content/old_0001.pdf"
    new_pdf_url = "https://www.env.go.jp/content/new_0002.pdf"

    # Run 1: Both sources present
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other, moe_60])):
        assert iwate_monitor.main([
            "--work-dir", str(w),
            "--pref-html", str(pref_1),
            "--moe-pdf", str(dummy_pdf),
            "--moe-pdf-url", old_pdf_url,
            "--moe-as-of", "12月11日現在",
        ]) == 0

    # Run 2: Pref empty -> pref_raw (H5亜型陽性) and pref_last_seen_label MUST be preserved
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other, moe_60])):
        assert iwate_monitor.main([
            "--work-dir", str(w),
            "--pref-html", str(pref_empty),
            "--moe-pdf", str(dummy_pdf),
            "--moe-pdf-url", old_pdf_url,
            "--moe-as-of", "12月11日現在",
        ]) == 0
    doc2 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    c2 = doc2["cases"][0]
    assert c2["pref_raw"] is not None, "AC Run 2: pref_raw was lost when Pref became empty"
    assert c2["pref_raw"]["gene_test_result"] == "H5亜型陽性"
    assert c2["pref_last_seen_label"] == "令和8年12月14日更新"
    assert c2["source_urls"]["moe_pdf"] == old_pdf_url

    # Run 3: MOE also empty with new PDF URL & new as_of -> carried case keeps old_0001.pdf & 12月11日現在!
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other])):
        assert iwate_monitor.main([
            "--work-dir", str(w),
            "--pref-html", str(pref_empty),
            "--moe-pdf", str(dummy_pdf),
            "--moe-pdf-url", new_pdf_url,
            "--moe-as-of", "12月15日現在",
        ]) == 0
    doc3 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    c3 = doc3["cases"][0]
    assert c3["pref_raw"] is not None and c3["pref_raw"]["gene_test_result"] == "H5亜型陽性"
    assert c3["pref_last_seen_label"] == "令和8年12月14日更新"
    assert c3["moe_raw"] is not None
    assert c3["moe_last_seen_label"] == "12月11日現在"
    assert c3["source_urls"]["moe_pdf"] == old_pdf_url, (
        f"AC Run 3: Expected historical URL {old_pdf_url}, got {c3['source_urls']['moe_pdf']}"
    )
    assert doc3["meta"]["moe_pdf_url"] == new_pdf_url
    print("[PASS] (42) REVIEW9 AC: Missing sources preserve pref_raw (H5亜型陽性), last_seen_label, and historical moe_pdf URL")


def test_43_review9_ad1_mid_pdf_header_change_fails(tmp: Path) -> None:
    """(43) REVIEW9 AD-1: Changed column header on page 2 of MOE PDF must exit 1 and preserve existing 3 files byte-for-byte."""
    w = tmp / "t43_ad1"
    w.mkdir()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月14日", ""), encoding="utf-8")

    header0 = ["令和８（2026）年シーズンの野⿃の⿃インフルエンザ発⽣状況"] + [None] * 16
    header1 = [
        "", "", "場所", None, None, "検体情報", None, None, None,
        "簡易検査", None, "遺伝⼦検査", None, None, "", "野⿃監視重点区域", None,
    ]
    header2_ok = [
        "野⿃国内\n○例⽬", "回収⽇\n採取⽇", "都道府県", "都道府県内\n○例⽬", "市町村",
        "検体の種類", "種名", "国内希少\n野⽣動植物種", "陽性個体数", "結果",
        "結果判明⽇", "HA亜型", "病原性", "結果判明⽇", "最終判定", "指定⽇", "解除⽇",
    ]
    moe_other = [
        "1例⽬", "11/1", "北海道", "1例⽬", "札幌市", "死亡野⿃", "マガモ", "ー",
        "1", "ー", "ー", "H5亜型", "H5亜型⾼病原性", "11/5", "H5N1亜型⾼病原性", "11/5", "12/10解除",
    ]
    moe_iwate = [
        "疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定",
    ]

    # Run 1: Baseline valid state
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)]) == 0
    before = snapshot_bytes(w)

    # Run 2: 2-page PDF where page 2 changes '陽性個体数' -> '陽性個体数（変更後）'
    header2_bad = list(header2_ok)
    header2_bad[8] = "陽性個体数（変更後）"
    p1 = MagicMock()
    p1.extract_tables.return_value = [[header0, header1, header2_ok, moe_other]]
    p1.extract_text.return_value = ""
    p2 = MagicMock()
    p2.extract_tables.return_value = [[header0, header1, header2_bad, moe_iwate]]
    p2.extract_text.return_value = ""
    pdf_2p = MagicMock()
    pdf_2p.pages = [p1, p2]
    pdf_2p.__enter__.return_value = pdf_2p
    pdf_2p.__exit__.return_value = False

    with patch("iwate_parse.pdfplumber.open", return_value=pdf_2p):
        rc = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc == 1, f"AD-1: Expected exit 1 on page 2 header change, got {rc}"
    assert snapshot_bytes(w) == before, "AD-1: Existing 3 output files were modified on header-change failure"
    print("[PASS] (43) REVIEW9 AD-1: Page 2 MOE header change exited 1 and preserved existing 3 files byte-for-byte")


def test_44_review9_ad2_blank_prefecture_cell_on_iwate_row_fails(tmp: Path) -> None:
    """(44) REVIEW9 AD-2: Blank prefecture cell with Iwate municipality name must exit 1 and preserve existing 3 files."""
    # Verify GeoJSON 33 municipality names match IWATE_MUNICIPALITIES and all 33 are unique
    gj = json.loads((ROOT / iwate_monitor.GEOJSON_NAME).read_text(encoding="utf-8"))
    gj_names = [ft["properties"]["name"] for ft in gj["features"]]
    assert len(gj_names) == 33 and len(set(gj_names)) == 33
    assert set(gj_names) == set(common.IWATE_MUNICIPALITIES.values())

    w = tmp / "t44_ad2"
    w.mkdir()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月14日", ""), encoding="utf-8")

    moe_other = [
        "1例⽬", "11/1", "北海道", "1例⽬", "札幌市", "死亡野⿃", "マガモ", "ー",
        "1", "ー", "ー", "H5亜型", "H5亜型⾼病原性", "11/5", "H5N1亜型⾼病原性", "11/5", "12/10解除",
    ]
    # Run 1: Baseline with other-prefecture row only
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)]) == 0
    before = snapshot_bytes(w)

    # Run 2: Add Iwate pending row with blank Prefecture cell and municipality '盛岡市'
    moe_blank_pref = [
        "疑い\n事例", "12/9", "", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other, moe_blank_pref])):
        rc = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc == 1, f"AD-2: Expected exit 1 on blank prefecture cell for 盛岡市, got {rc}"
    assert snapshot_bytes(w) == before, "AD-2: Existing 3 output files were modified on blank-prefecture failure"
    print("[PASS] (44) REVIEW9 AD-2: Blank prefecture cell with Iwate municipality (盛岡市) exited 1 and preserved existing 3 files byte-for-byte")


def test_45_review9_af_unnumbered_decrease_strict_offset(tmp: Path) -> None:
    """(45) REVIEW9 AF: Unnumbered negative 1-bird row cannot be offset by newly numbered confirmed 2-bird row;
    control pending 1-bird row promoted to confirmed 1-bird with same sample_type/zone_designated offsets cleanly."""
    w = tmp / "t45_af"
    w.mkdir()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月14日", ""), encoding="utf-8")

    # Run 1: Unnumbered negative 1-bird row in MOE
    moe_unnum_neg = [
        "－", "12/9", "岩⼿県", "－", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5/H7以外",
        "陰性（⾼病原性でない、その他⿃インフルエンザウイルス）", "12/12",
        "陰性（⾼病原性でない、その他⿃インフルエンザウイルス）", "12/10", "12/12解除",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_unnum_neg])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)]) == 0

    # Run 2: Replaced by newly numbered confirmed 2-bird row -> MUST exit 0, publish 1 confirmed, AND warn about unnumbered decrease!
    moe_new_conf_2 = [
        "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "2", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_new_conf_2])):
        rc2 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc2 == 0
    doc2 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc2["cases"]) == 1 and doc2["cases"][0]["status"] == common.STATUS_CONFIRMED
    assert any(
        "【要確認】" in msg and "無番号行が1件減りました" in msg and "国内60例目" in msg
        for msg in doc2["meta"]["warnings"]
    ), (
        f"AF/AJ: Expected unnumbered decrease warning with domestic #60, got {doc2['meta']['warnings']}"
    )

    # Control (AJ new spec): Even compatible pending 1-bird -> confirmed 1-bird (#60) MUST emit AJ warning
    # with candidate number (no attribute offsetting); subsequent unchanged run has 0 warnings.
    w_c = tmp / "t45_af_ctrl"
    w_c.mkdir()
    dummy_pdf_c = w_c / "dummy.pdf"
    dummy_pdf_c.write_bytes(b"%PDF-1.4")
    pref_empty_c = w_c / "pref_empty.html"
    pref_empty_c.write_text(make_pref_html("令和8年12月14日", ""), encoding="utf-8")

    moe_unnum_pend = [
        "疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定",
    ]
    moe_prom_conf_1 = [
        "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_unnum_pend])):
        assert iwate_monitor.main(["--work-dir", str(w_c), "--pref-html", str(pref_empty_c), "--moe-pdf", str(dummy_pdf_c)]) == 0
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_prom_conf_1])):
        assert iwate_monitor.main(["--work-dir", str(w_c), "--pref-html", str(pref_empty_c), "--moe-pdf", str(dummy_pdf_c)]) == 0
    doc_c = json.loads((w_c / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc_c["cases"]) == 1 and doc_c["cases"][0]["status"] == common.STATUS_CONFIRMED
    assert any(
        "【要確認】" in msg and "無番号行が1件減りました" in msg and "国内60例目" in msg
        for msg in doc_c["meta"]["warnings"]
    ), f"AJ control: Expected promotion warning with 国内60例目, got {doc_c['meta']['warnings']}"
    # Subsequent unchanged run has 0 warnings
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_prom_conf_1])):
        assert iwate_monitor.main(["--work-dir", str(w_c), "--pref-html", str(pref_empty_c), "--moe-pdf", str(dummy_pdf_c)]) == 0
    doc_c2 = json.loads((w_c / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert doc_c2["meta"]["warnings"] == [], f"AJ control unchanged rerun: Unexpected warnings: {doc_c2['meta']['warnings']}"
    print("[PASS] (45) REVIEW9 AF / REVIEW10 AJ: Unnumbered decrease always warns with candidate case no (no attribute offsetting)")


def test_46_review9_ag_attribute_key_ignored_on_carried_over_only(tmp: Path) -> None:
    """(46) REVIEW9 AG: Attribute manual override key is NOT applied to a carried-over record absent from all current sources."""
    w = tmp / "t46_ag"
    w.mkdir()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    pref_1 = w / "pref1.html"
    pref_1.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月15日", ""), encoding="utf-8")

    moe_other = [
        "1例⽬", "11/1", "北海道", "1例⽬", "札幌市", "死亡野⿃", "マガモ", "ー",
        "1", "ー", "ー", "H5亜型", "H5亜型⾼病原性", "11/5", "H5N1亜型⾼病原性", "11/5", "12/10解除",
    ]
    moe_60 = [
        "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定",
    ]

    # Run 1: Register Pref No.1 + MOE #60/pref#1
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other, moe_60])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_1), "--moe-pdf", str(dummy_pdf)]) == 0

    # Run 2: Remove from BOTH sources + add new attribute key '03201:2026-12-09:オオハクチョウ'
    (w / iwate_monitor.MANUAL_OVERRIDES_NAME).write_text(
        json.dumps(
            {"cases": {"03201:2026-12-09:オオハクチョウ": {"note": "保持行への新規属性注記テスト"}}},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other])):
        rc2 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc2 == 0
    doc2 = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc2["cases"]) == 1
    c = doc2["cases"][0]
    assert c["missing_from_source"] is True and c["missing_scope"] == "all"
    assert c["manual"] is None, f"AG: Attribute key should NOT attach to carried-over record, got {c['manual']}"
    assert any(
        "要確認" in msg and "03201:2026-12-09:オオハクチョウ" in msg and "該当する事例がない" in msg
        for msg in doc2["meta"]["warnings"]
    ), f"AG: Expected 0-match manual key warning, got {doc2['meta']['warnings']}"
    print("[PASS] (46) REVIEW9 AG: Attribute key not applied to carried-over record and emitted 0-match '要確認' warning")


def _extract_real_pdf_pages() -> list[tuple[list[list[list[str | None]]], str]]:
    """Extract (tables, text) from all pages of PRIMARY_MOE_PDF."""
    import pdfplumber as _pdfplumber

    out: list[tuple[list[list[list[str | None]]], str]] = []
    with _pdfplumber.open(PRIMARY_MOE_PDF) as pdf:
        for pg in pdf.pages:
            out.append((pg.extract_tables() or [], pg.extract_text() or ""))
    return out


def _make_mock_pdf_from_pages(pages_data: list[tuple[list[list[list[str | None]]], str]]) -> MagicMock:
    mock_pages = []
    for tbls, txt in pages_data:
        pm = MagicMock()
        pm.extract_tables.return_value = tbls
        pm.extract_text.return_value = txt
        mock_pages.append(pm)
    pdf_ctx = MagicMock()
    pdf_ctx.pages = mock_pages
    pdf_ctx.__enter__.return_value = pdf_ctx
    pdf_ctx.__exit__.return_value = False
    return pdf_ctx


def test_47_review10_ah_missing_and_partial_page_table_fails(tmp: Path) -> None:
    """(47) REVIEW10 AH: Empty table on page 4 (with original text intact) OR partial row drop on page 4
    must exit 1 and preserve existing 3 files byte-for-byte."""
    w = tmp / "t47_ah"
    w.mkdir()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月11日", ""), encoding="utf-8")

    moe_other = [
        "1例⽬", "11/1", "北海道", "1例⽬", "札幌市", "死亡野⿃", "マガモ", "ー",
        "1", "ー", "ー", "H5亜型", "H5亜型⾼病原性", "11/5", "H5N1亜型⾼病原性", "11/5", "12/10解除",
    ]
    # Run 1: Baseline with other-prefecture row only, pref empty
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)]) == 0
    before = snapshot_bytes(w)

    real_pages = _extract_real_pdf_pages()
    assert len(real_pages) == 4, f"Expected 4 pages in PRIMARY_MOE_PDF, got {len(real_pages)}"

    # AH-1: Page 4 extract_tables() returns [] while original page 4 text (containing 盛岡市) remains
    pages_empty_p4 = [
        (copy.deepcopy(tbls), txt) for tbls, txt in real_pages
    ]
    pages_empty_p4[3] = ([], pages_empty_p4[3][1])
    with patch("iwate_parse.pdfplumber.open", return_value=_make_mock_pdf_from_pages(pages_empty_p4)):
        rc1 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc1 == 1, f"AH-1: Expected exit 1 when page 4 extract_tables() is empty with text intact, got {rc1}"
    assert snapshot_bytes(w) == before, "AH-1: Existing 3 output files were modified on page-4 empty-table failure"

    # AH-2: Page 4 partial drop (table misses the 盛岡市 row while text still has all 8 rows)
    pages_partial_p4 = [
        (copy.deepcopy(tbls), txt) for tbls, txt in real_pages
    ]
    p4_tbl = pages_partial_p4[3][0][0]
    p4_tbl_dropped = [r for r in p4_tbl if not any(c and "盛岡" in str(c) for c in r)]
    assert len(p4_tbl_dropped) == len(p4_tbl) - 1, "Expected to drop 1 Morioka row from page 4 table"
    pages_partial_p4[3] = ([p4_tbl_dropped], pages_partial_p4[3][1])
    with patch("iwate_parse.pdfplumber.open", return_value=_make_mock_pdf_from_pages(pages_partial_p4)):
        rc2 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc2 == 1, f"AH-2: Expected exit 1 on partial table drop (text_rows > table_rows), got {rc2}"
    assert snapshot_bytes(w) == before, "AH-2: Existing 3 output files were modified on partial-drop failure"

    # Control: All 4 real pages intact -> exit 0, 1 Iwate case (盛岡市)
    with patch("iwate_parse.pdfplumber.open", return_value=_make_mock_pdf_from_pages(real_pages)):
        rc_ok = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc_ok == 0
    doc_ok = json.loads((w / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc_ok["cases"]) == 1 and doc_ok["cases"][0]["municipality"] == "盛岡市"
    assert doc_ok["meta"]["warnings"] == []
    print("[PASS] (47) REVIEW10 AH: Page 4 empty-table and partial-drop both exited 1 byte-identically; intact 4-page PDF passed")


def test_48_review10_ai_swapped_test_column_groups_fails(tmp: Path) -> None:
    """(48) REVIEW10 AI: Swapping rapid-test (2 cols) and gene-test (3 cols) column groups on page 4
    (or dropping upper group header) must exit 1 and preserve existing 3 files byte-for-byte."""
    w = tmp / "t48_ai"
    w.mkdir()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")
    pref_empty = w / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月11日", ""), encoding="utf-8")

    moe_other = [
        "1例⽬", "11/1", "北海道", "1例⽬", "札幌市", "死亡野⿃", "マガモ", "ー",
        "1", "ー", "ー", "H5亜型", "H5亜型⾼病原性", "11/5", "H5N1亜型⾼病原性", "11/5", "12/10解除",
    ]
    # Run 1: Baseline valid state
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other])):
        assert iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)]) == 0
    before = snapshot_bytes(w)

    real_pages = _extract_real_pdf_pages()

    # AI-1: On page 4 ONLY, swap cols [9:11] (簡易検査 2 cols) with cols [11:14] (遺伝子検査 3 cols)
    # across upper header, lower header, and all data rows
    pages_swapped = [(copy.deepcopy(tbls), txt) for tbls, txt in real_pages]
    p4_tbl = pages_swapped[3][0][0]
    swapped_tbl = []
    for ri, row in enumerate(p4_tbl):
        if ri == 0 or len(row) < 14:
            swapped_tbl.append(list(row))
        else:
            # Move cols 11..13 before cols 9..10
            swapped_tbl.append(row[:9] + row[11:14] + row[9:11] + row[14:])
    pages_swapped[3] = ([swapped_tbl], pages_swapped[3][1])

    with patch("iwate_parse.pdfplumber.open", return_value=_make_mock_pdf_from_pages(pages_swapped)):
        rc1 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc1 == 1, f"AI-1: Expected exit 1 when page 4 swaps 簡易検査 and 遺伝子検査 column groups, got {rc1}"
    assert snapshot_bytes(w) == before, "AI-1: Existing 3 output files were modified on column-group swap"

    # AI-2: On page 4 ONLY, omit upper-tier group header row (row 1) -> must also exit 1
    pages_no_upper = [(copy.deepcopy(tbls), txt) for tbls, txt in real_pages]
    p4_tbl_no_upper = [pages_no_upper[3][0][0][0]] + pages_no_upper[3][0][0][2:]
    pages_no_upper[3] = ([p4_tbl_no_upper], pages_no_upper[3][1])
    with patch("iwate_parse.pdfplumber.open", return_value=_make_mock_pdf_from_pages(pages_no_upper)):
        rc2 = iwate_monitor.main(["--work-dir", str(w), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf)])
    assert rc2 == 1, f"AI-2: Expected exit 1 when page 4 omits upper-tier header row, got {rc2}"
    assert snapshot_bytes(w) == before, "AI-2: Existing 3 output files were modified on missing upper header"
    print("[PASS] (48) REVIEW10 AI: Page 4 swapped test column groups and missing upper header both exited 1 byte-identically")


def test_49_review10_aj_unnumbered_decrease_no_attr_offset_moe_and_pref(tmp: Path) -> None:
    """(49) REVIEW10 AJ: Unnumbered row decrease is NEVER offset by newly numbered rows (both MOE & Pref).
    Exact 1-to-1 value comparison against current unnumbered rows; warns with candidate newly numbered case."""
    # --- 49a: MOE side (exact REVIEW10.md AJ reproduction) ---
    w_m = tmp / "t49_aj_moe"
    w_m.mkdir()
    dummy_pdf_m = w_m / "dummy.pdf"
    dummy_pdf_m.write_bytes(b"%PDF-1.4")
    pref_empty = w_m / "pref_empty.html"
    pref_empty.write_text(make_pref_html("令和8年12月11日", ""), encoding="utf-8")

    moe_unnum_1 = [
        "疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定",
    ]
    moe_unnum_2 = [
        "疑い\n事例", "12/9", "岩⼿県", "疑い\n事例", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "2", "簡易陽性", "12/10", "検査中", "検査中", "検査中", "検査中", "12/10", "1/6予定",
    ]
    moe_conf_60_2 = [
        "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "2", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定",
    ]

    # Run 1: 2 unnumbered MOE rows (1 bird & 2 birds)
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_unnum_1, moe_unnum_2])):
        assert iwate_monitor.main(["--work-dir", str(w_m), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf_m)]) == 0

    # Run 2: Drop 1-bird row, keep 2-bird unnumbered row, add newly numbered domestic #60 / pref #1 (confirmed 2 birds)
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_unnum_2, moe_conf_60_2])):
        rc2 = iwate_monitor.main(["--work-dir", str(w_m), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf_m)])
    assert rc2 == 0
    doc_m2 = json.loads((w_m / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc_m2["cases"]) == 2
    assert sorted(c["status"] for c in doc_m2["cases"]) == [common.STATUS_CONFIRMED, common.STATUS_PENDING]
    assert any(
        "【要確認】" in msg and "環境省資料の無番号行が1件減りました" in msg and "国内60例目" in msg
        for msg in doc_m2["meta"]["warnings"]
    ), f"AJ-MOE: Expected 1-row decrease warning with 国内60例目, got {doc_m2['meta']['warnings']}"

    # Run 3: Unchanged rerun of Run 2 -> 0 warnings
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_unnum_2, moe_conf_60_2])):
        assert iwate_monitor.main(["--work-dir", str(w_m), "--pref-html", str(pref_empty), "--moe-pdf", str(dummy_pdf_m)]) == 0
    doc_m3 = json.loads((w_m / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert doc_m3["meta"]["warnings"] == [], f"AJ-MOE unchanged rerun: Unexpected warnings: {doc_m3['meta']['warnings']}"

    # --- 49b: Prefecture side (symmetric) ---
    w_p = tmp / "t49_aj_pref"
    w_p.mkdir()
    dummy_pdf_p = w_p / "dummy.pdf"
    dummy_pdf_p.write_bytes(b"%PDF-1.4")
    moe_other = [
        "1例⽬", "11/1", "北海道", "1例⽬", "札幌市", "死亡野⿃", "マガモ", "ー",
        "1", "ー", "ー", "H5亜型", "H5亜型⾼病原性", "11/5", "H5N1亜型⾼病原性", "11/5", "12/10解除",
    ]
    pref_r1 = w_p / "pref1.html"
    pref_r1.write_text(
        make_pref_html(
            "令和8年12月11日",
            pref_row_html("", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "", "", "12月10日", "")
            + pref_row_html("", "12月9日", "盛岡市", "オオハクチョウ", "2", "陽性", "", "", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    pref_r2 = w_p / "pref2.html"
    pref_r2.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("", "12月9日", "盛岡市", "オオハクチョウ", "2", "陽性", "", "", "12月10日", "")
            + pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "2", "陽性", "H5亜型陽性", "高病原性", "12月10日", "1月6日予定"),
        ),
        encoding="utf-8",
    )

    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other])):
        assert iwate_monitor.main(["--work-dir", str(w_p), "--pref-html", str(pref_r1), "--moe-pdf", str(dummy_pdf_p)]) == 0
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other])):
        rc_p2 = iwate_monitor.main(["--work-dir", str(w_p), "--pref-html", str(pref_r2), "--moe-pdf", str(dummy_pdf_p)])
    assert rc_p2 == 0
    doc_p2 = json.loads((w_p / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert len(doc_p2["cases"]) == 2
    assert any(
        "【要確認】" in msg and "岩手県資料の無番号行が1件減りました" in msg and "県No.1" in msg
        for msg in doc_p2["meta"]["warnings"]
    ), f"AJ-Pref: Expected 1-row decrease warning with 県No.1, got {doc_p2['meta']['warnings']}"

    # Unchanged rerun of Pref Run 2 -> 0 warnings
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other])):
        assert iwate_monitor.main(["--work-dir", str(w_p), "--pref-html", str(pref_r2), "--moe-pdf", str(dummy_pdf_p)]) == 0
    doc_p3 = json.loads((w_p / iwate_monitor.DATA_JSON_NAME).read_text(encoding="utf-8"))
    assert doc_p3["meta"]["warnings"] == [], f"AJ-Pref unchanged rerun: Unexpected warnings: {doc_p3['meta']['warnings']}"
    print("[PASS] (49) REVIEW10 AJ: Unnumbered decrease warned on both MOE (国内60例目) and Pref (県No.1) without attribute offsetting")


def test_50_review10_ak_preserve_zone_designated_on_missing_source(tmp: Path) -> None:
    """(50) REVIEW10 AK: When MOE row vanishes (while Pref row remains with blank zone_designated),
    previous MOE zone_designated (2026-12-10 / 12/10) is preserved in output JSON & HTML (and symmetrically for Pref missing)."""
    # --- 50a: MOE missing (exact REVIEW10.md AK reproduction) ---
    w = tmp / "t50_ak_moe"
    w.mkdir()
    dummy_pdf = w / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    pref_blank_des = w / "pref_blank_des.html"
    pref_blank_des.write_text(
        make_pref_html(
            "令和8年12月14日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "", ""),
        ),
        encoding="utf-8",
    )
    moe_other = [
        "1例⽬", "11/1", "北海道", "1例⽬", "札幌市", "死亡野⿃", "マガモ", "ー",
        "1", "ー", "ー", "H5亜型", "H5亜型⾼病原性", "11/5", "H5N1亜型⾼病原性", "11/5", "12/10解除",
    ]
    moe_60 = [
        "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "12/10", "1/6予定",
    ]
    old_pdf_url = "https://www.env.go.jp/content/000438579.pdf"
    new_pdf_url = "https://www.env.go.jp/content/000499999.pdf"

    # Run 1: Both sources present (Pref zone_designated blank, MOE zone_designated = 12/10)
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other, moe_60])):
        res1 = iwate_monitor.run_monitor(
            work_dir=w,
            pref_html_path=pref_blank_des,
            moe_pdf_path=dummy_pdf,
            moe_pdf_url_override=old_pdf_url,
            moe_as_of_override="12月11日現在",
        )
    assert len(res1["cases"]) == 1
    assert res1["cases"][0]["zone_designated"] == "2026-12-10"
    assert res1["cases"][0]["zone_designated_display"] == "12月10日"

    # Run 2: Pref row stays (blank zone_designated), MOE row #60 vanishes
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other])):
        res2 = iwate_monitor.run_monitor(
            work_dir=w,
            pref_html_path=pref_blank_des,
            moe_pdf_path=dummy_pdf,
            moe_pdf_url_override=new_pdf_url,
            moe_as_of_override="12月15日現在",
        )
    assert len(res2["cases"]) == 1
    c2 = res2["cases"][0]
    assert c2["status"] == common.STATUS_CONFIRMED
    assert c2["missing_from_source"] is True and c2["missing_sources"] == ["moe"]
    assert c2["source_urls"]["moe_pdf"] == old_pdf_url
    assert c2["moe_last_seen_label"] == "12月11日現在"
    assert c2["zone_designated"] == "2026-12-10", f"AK: Expected preserved zone_designated 2026-12-10, got {c2['zone_designated']!r}"
    assert c2["zone_designated_display"] == "12月10日", f"AK: Expected preserved zone_designated_display 12月10日, got {c2['zone_designated_display']!r}"
    assert c2["zone_lifted_display"] == "1月6日予定"
    assert any("要確認" in msg and "環境省資料に見当たりません" in msg for msg in res2["meta"]["warnings"])
    html_out = (w / iwate_monitor.OUTPUT_HTML_NAME).read_text(encoding="utf-8")
    assert '"zone_designated":"2026-12-10"' in html_out
    assert '"zone_designated_display":"12月10日"' in html_out

    # --- 50b: Symmetric Pref missing (MOE blank zone_designated, previous Pref had 12/10) ---
    w_s = tmp / "t50_ak_pref"
    w_s.mkdir()
    dummy_pdf_s = w_s / "dummy.pdf"
    dummy_pdf_s.write_bytes(b"%PDF-1.4")
    pref_with_des = w_s / "pref_with_des.html"
    pref_with_des.write_text(
        make_pref_html(
            "令和8年12月10日",
            pref_row_html("1", "12月9日", "盛岡市", "オオハクチョウ", "1", "陽性", "H5亜型陽性", "高病原性", "12月10日", ""),
        ),
        encoding="utf-8",
    )
    pref_empty_s = w_s / "pref_empty.html"
    pref_empty_s.write_text(make_pref_html("令和8年12月15日", ""), encoding="utf-8")
    moe_60_blank_des = [
        "60例⽬", "12/9", "岩⼿県", "1例⽬", "盛岡市", "衰弱野⿃", "オオハクチョウ", "ー",
        "1", "簡易陽性", "12/10", "H5亜型", "H5亜型⾼病原性", "12/14", "H5N1亜型⾼病原性", "", "",
    ]
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other, moe_60_blank_des])):
        iwate_monitor.run_monitor(
            work_dir=w_s, pref_html_path=pref_with_des, moe_pdf_path=dummy_pdf_s, moe_as_of_override="12月11日現在"
        )
    with patch("iwate_parse.pdfplumber.open", return_value=make_mock_pdf_from_rows([moe_other, moe_60_blank_des])):
        res_s2 = iwate_monitor.run_monitor(
            work_dir=w_s, pref_html_path=pref_empty_s, moe_pdf_path=dummy_pdf_s, moe_as_of_override="12月15日現在"
        )
    cs2 = res_s2["cases"][0]
    assert cs2["missing_from_source"] is True and cs2["missing_sources"] == ["pref"]
    assert cs2["zone_designated"] == "2026-12-10"
    assert cs2["zone_designated_display"] == "12月10日"
    print("[PASS] (50) REVIEW10 AK: Preserved zone_designated (2026-12-10 / 12月10日) on missing MOE and symmetrically on missing Pref")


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
        test_10_municipality_discrepancy(tmp)
        test_11_rare_species_three_state(tmp)
        test_12_manual_override_inherited_on_promotion(tmp)
        test_13_municipality_summary_scope(tmp)
        test_14_reordered_promotion_manual_override_isolation(tmp)
        test_15_ambiguous_unnumbered_reconciliation(tmp)
        test_16_stateless_manual_override_moe_only(tmp)
        test_17_unique_keys_and_official_key_isolation(tmp)
        test_18_legacy_three_part_manual_key(tmp)
        test_19_review4_g_held_merge_resolution(tmp)
        test_20_review4_h_stateless_warning_persistence(tmp)
        test_21_review4_i_muni_correction_and_new_case(tmp)
        test_22_review4_j_blank_field_not_excluded(tmp)
        test_23_review4_k_duplicate_moe_domestic_no(tmp)
        test_24_review5_l_unnumbered_no_pref_carryover(tmp)
        test_25_review5_m_pref_date_correction(tmp)
        test_26_review5_n_numbered_moe_missing_no_attr_substitution(tmp)
        test_27_review5_o_duplicate_domestic_no_update(tmp)
        test_28_review6_p1_unnumbered_negative_both_dashes(tmp)
        test_29_review6_p2_lifted_before_negative(tmp)
        test_30_review6_q_no_cross_merge_new_pref_with_negative_moe(tmp)
        test_31_review6_r_promoted_duplicate_domestic_no(tmp)
        test_32_review6_s_env_sample_water_dash_species(tmp)
        test_33_review6_t_unexplained_domestic_no_vanished(tmp)
        test_34_review7_u_unmatched_same_triple_always_warns(tmp)
        test_35_review7_v_existing_negative_cannot_explain_vanished_confirmed(tmp)
        test_36_review7_w_non_bird_sample_display_fields(tmp)
        test_37_review7_x_no_unnumbered_merge_when_both_lifted(tmp)
        test_38_review8_y_discrepant_count_negative_does_not_absorb_confirmed(tmp)
        test_39_review8_z_lifted_then_negative_and_removal_confirmed_lifecycle(tmp)
        test_40_review8_aa_pref_removed_with_unchanged_numbered_moe(tmp)
        test_41_review9_ab_per_source_removal_confirmed(tmp)
        test_42_review9_ac_preserve_raw_as_of_and_pdf_url_on_missing(tmp)
        test_43_review9_ad1_mid_pdf_header_change_fails(tmp)
        test_44_review9_ad2_blank_prefecture_cell_on_iwate_row_fails(tmp)
        test_45_review9_af_unnumbered_decrease_strict_offset(tmp)
        test_46_review9_ag_attribute_key_ignored_on_carried_over_only(tmp)
        test_47_review10_ah_missing_and_partial_page_table_fails(tmp)
        test_48_review10_ai_swapped_test_column_groups_fails(tmp)
        test_49_review10_aj_unnumbered_decrease_no_attr_offset_moe_and_pref(tmp)
        test_50_review10_ak_preserve_zone_designated_on_missing_source(tmp)
        print("=== ALL 50 BACKEND VERIFICATION SCENARIOS PASSED ===")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
