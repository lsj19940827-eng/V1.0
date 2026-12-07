import ezdxf
import pytest
from openpyxl import load_workbook

from tests.test_aqueduct_parametric_workbench import adopted, flat_ground, measured_route
from 土石方计算.io.concise_quantities import save_concise_xlsx
from 土石方计算.io.workbench_drawings import _body_export_table, save_dxf, save_xlsx
from 土石方计算.services.workbench_calculator import calculate_workbench


def test_rectangular_span_dimensions_match_workbook_and_dxf(tmp_path):
    source = adopted()
    source["section_type"] = "aqueduct_rectangular"
    body = source["section"]["aqueduct_body"]
    body.update(template_id="RECT", material_grade="C40W6", spans=[15.,15.])
    body["overrides"].update(InnerChamfer=.10, ChamferAngle=45.)
    route = measured_route(100., 130.)
    _, result = calculate_workbench(flat_ground(), {"networks":[{"network_id":"渠", "alignment":route,
                                    "assets":[source]}]}, accuracy={"profile_step":20.})
    span = result["aqueduct_body_spans"][0]
    for writer in (save_concise_xlsx, save_xlsx):
        path = tmp_path / f"{writer.__name__}.xlsx"
        writer(result, path)
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            header, *rows = wb["渡槽槽身逐跨"].values
            record = dict(zip(header, rows[0]))
            assert record["截面形式"] == "矩形" and "内半径 R（m）" not in header
            assert record["矩形槽净宽 B（m）"] == span["inner_width_m"]
            assert record["矩形槽净高 H（m）"] == span["inner_height_m"]
            assert record["内倒角水平宽（m）"] == .10 and record["混凝土等级"] == "C40W6"
            assert sum(row[-1] for row in rows) == pytest.approx(result["all_concrete_volume"])
        finally:
            wb.close()
    for concise in (False, True):
        path = tmp_path / f"矩形渡槽-{concise}.dxf"
        save_dxf(result, path, sections_only=True, concise=concise)
        doc = ezdxf.readfile(path)
        captions = " ".join(entity.plain_text() for layout in doc.layouts for entity in layout.query("TEXT MTEXT"))
        assert f"净宽 B={span['inner_width_m']:.3f}m" in captions
        assert f"净高 H={span['inner_height_m']:.3f}m" in captions
        assert "矩形" in captions and "内半径" not in captions


def test_mixed_sheet_separates_legacy_u_and_rectangular_dimensions():
    old = dict(name="旧渡槽", template_id="SZ1", inner_radius_m=1.1, straight_height_m=.4, total_m3=10.)
    rectangular = dict(name="新渡槽", template_id="RECT", inner_width_m=2., straight_height_m=1.5, total_m3=12.)
    _, headers, rows = _body_export_table({"aqueduct_body_spans":[old, rectangular]})
    u, rect = [dict(zip(headers, row)) for row in rows]
    assert u["直段高（m）"] == .4 and u["矩形槽净高 H（m）"] is None
    assert rect["矩形槽净高 H（m）"] == 1.5 and rect["直段高（m）"] is None
    assert rect["内半径 R（m）"] is None
    _, legacy_headers, old_rows = _body_export_table({"aqueduct_body_spans":[old]})
    assert "截面形式" not in legacy_headers and old_rows[0][-1] == 10.
