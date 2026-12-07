from copy import deepcopy
import json
import math

import ezdxf
import numpy as np
from openpyxl import load_workbook
import pytest

from app_渠系计算前端.project_codec import ProjectCodec
from tests.test_aqueduct_frame_generation import asset
from tests.test_aqueduct_parametric_workbench import measured_route
from 土石方计算.io.section_exporter import export_section_result
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.aqueduct_frames import frame_sources_changed, generate_aqueduct_frames, validate_aqueduct_frame_generation
from 土石方计算.services.aqueduct_substructure_presets import default_layout
from 土石方计算.services.workbench_calculator import calculate_workbench
from 土石方计算.services.workbench_identity import result_contract_is_current


def mixed_project():
    ground = TINModel(np.array([[-40.,-40.,6.],[110.,-40.,6.],[110.,40.,6.],[-40.,40.,6.]]),
                      np.array([[0,1,2],[0,2,3]]))
    route = measured_route(100., 165.)
    owner = asset()
    owner["station_end"] = 165.
    layout = default_layout()
    stations = [100.,115.,130.,145.,160.]
    types = ["YDS_END_BASE","YDS_S1_SPREAD","YDS_S2_SPREAD","YDS_SP_PILE","YDS_DP_PILE"]
    heights = [0.,4.6,13.6,13.1,16.6]
    layout.update(stations=stations, piers=[
        {"pier_id": f"p{i}", "station": s, "preset_id": kind, "elevation_mode": "explicit_height",
         "overrides": {"frame_height_m": h, "pile_length_m": 13.}} for i,(s,kind,h) in enumerate(zip(stations,types,heights),1)])
    owner["profile_points"] = [{"station": s, "elevation": h+5.5} for s,h in zip(stations,heights)]
    owner["profile_points"].append({"station": 165., "elevation": 22.1})
    adopted = generate_aqueduct_frames(owner, ground, layout=layout, alignment=route)
    return ground, route, adopted


def test_mixed_piers_project_calculation_and_exports(tmp_path):
    ground, route, adopted = mixed_project()
    inputs = {"networks":[{"network_id":"试验渠", "alignment":route.to_dict(), "assets":[adopted]}]}
    result, payload = calculate_workbench(ground, inputs, accuracy={"profile_step":20.})
    assert payload["inputs"]["accuracy"]["overlap_policy"] == "independent_sections"
    assert result_contract_is_current(payload)
    piers = payload["aqueduct_substructure_piers"]
    assert len(piers) == 5 and piers[0]["frame_height_m"] == 0. and piers[0]["boundary_overhang"]
    assert not [i for i in payload["quantity_scope_issues"] if i.get("scope_category") in {"pier","foundation","support"}]
    assert len([i for i in result.quantity_items if i.get("component_id")=="substructure_tie_net"]) == 1
    expected = sum(p["quantities"]["total_net"] for p in piers)
    body = next(r["concrete_volume"] for r in payload["rows"] if r["asset_id"] == adopted["asset_id"])
    assert payload["all_concrete_volume"] == pytest.approx(body+expected, abs=1e-5)
    assert result.quantities["all_concrete_volume"] == payload["all_concrete_volume"]
    assert math.isclose(sum(p["pit_quantities"]["excavation_volume"] for p in piers),
                        sum(p["pit_quantities"][k] for p in piers for k in ("overburden_volume", "bedrock_volume")))

    path = tmp_path/"五型混排.qxproj"
    path.write_text(json.dumps({"version":"2.0","earthwork_panel":{"schema_version":"1.0","kind":"section_workbench",
        "project_id":"mixed-v2","workbench_inputs":inputs,"last_result":payload}},ensure_ascii=False), encoding="utf8")
    loaded = ProjectCodec.read(str(path))["earthwork_panel"]
    assert loaded["workbench_inputs"] == inputs
    assert loaded["last_result"]["aqueduct_substructure_piers"] == piers
    validate_aqueduct_frame_generation(loaded["workbench_inputs"]["networks"][0]["assets"][0],ground,alignment=route)

    report = tmp_path/"五型混排.xlsx"
    export_section_result(payload,report,write_audit=False)
    book = load_workbook(report,read_only=True,data_only=True)
    try:
        def rows(sheet):
            headers,*values = book[sheet].values
            return [dict(zip(headers,row)) for row in values]
        piles = rows("灌注桩成孔明细")
        assert len(piles)==6
        assert sum(p["桩身混凝土（m³）"] for p in piles) == pytest.approx(6*13*math.pi/4)
        foundation = rows("排架基础与基坑")
        assert len(foundation)==5
        board = next(r for r in foundation if r["基础型式"] == "台阶板基")
        assert board["排架柱序号"] == "1、2"
        assert board["关联柱编号"].split("、") == ["p2-column-1", "p2-column-2"]
        assert board["采用持力层底高程（m）"] < board["采用持力层顶高程（m）"]
        upper = sum(p["上部排架合计（m³）"] for p in rows("渡槽下部结构逐墩明细"))
        lower = sum(p[k] for p in foundation for k in ("基础砼（m³）","垫层砼（m³）","桩顶系梁净砼（m³）","桩身砼（m³）","基底换填砼（m³）"))
        assert upper+lower == pytest.approx(expected,abs=1e-5)
        summary_concrete = sum(r["数量"] for r in rows("结构形式汇总")
                               if r["单位"]=="m³" and (r["项目"]=="结构混凝土" or r["项目"].startswith(("C20","C25"))))
        assert summary_concrete == pytest.approx(payload["all_concrete_volume"],abs=1e-5)
    finally:
        book.close()

    drawing = tmp_path/"五型混排.dxf"
    export_section_result(payload,drawing,drawing_options={"scale":0,"sections_only":True})
    audit = json.loads(drawing.with_suffix(".dxf.audit.json").read_text(encoding="utf8"))
    views = [v for v in audit["detail_views"] if v.get("geometry_origin")=="aqueduct_substructure_2.0"]
    assert len(views)==15 and {v["projection"] for v in views}=={"front","side","plan"}
    assert audit["saved_no_overlap"] and audit["supplementary_quantities"]["saved_hidden_records_exact"]
    assert len(audit["supplementary_quantities"]["hidden_records"]["aqueduct_substructure_piers"])==5
    assert "灌注桩" in next(p for p in audit["profile"] if p["asset_id"]==adopted["asset_id"])["drawn_levels"]
    doc = ezdxf.readfile(drawing)
    assert len([s for s in doc.layouts if s.name.startswith("下部结构")]) == 5
    # Yingdingshan CAD standards: zero LINE entities, native CAD DIMENSIONs, aligned colors/styles/hatches
    assert len(list(doc.modelspace().query("LINE"))) == 0
    for ly in doc.layouts:
        if ly.name != "Model":
            assert len(list(ly.query("LINE"))) == 0, f"Unexpected LINE in layout {ly.name}"
    assert doc.styles.get("ttfs0.7").dxf.font == "simfang.ttf"
    assert doc.styles.get("ttfs0.7").dxf.width == pytest.approx(0.7)
    assert doc.styles.get("仿宋").dxf.font == "simfang.ttf"
    assert doc.layers.get("渡槽结构线").color == 4
    assert doc.layers.get("渡槽中心线").color == 1 and doc.layers.get("渡槽中心线").dxf.linetype == "CENTER"
    assert doc.layers.get("渡槽标注").color == 3
    assert doc.layers.get("渡槽文字").color == 3
    assert doc.layers.get("图框").color == 9
    yds_dim = doc.dimstyles.get("YDS_DIM")
    assert yds_dim.dxf.dimtxsty == "ttfs0.7"
    assert yds_dim.dxf.dimclrd == 3 and yds_dim.dxf.dimfxlon == 1 and yds_dim.dxf.dimzin == 8
    sub_dims = [d for d in doc.modelspace().query("DIMENSION") if d.dxf.dimstyle == "YDS_DIM"]
    assert len(sub_dims) >= 40
    assert all(d.dxf.layer == "渡槽标注" for d in sub_dims)
    sub_hatches = [h for h in doc.modelspace().query("HATCH") if h.dxf.layer == "渡槽标注"]
    assert len(sub_hatches) >= 10 and all(
        h.dxf.pattern_name == "AR-CONC" and h.dxf.color in (3, 256) for h in sub_hatches
    )
    saved_audit = audit["aqueduct_substructure"]
    assert saved_audit["dimension_count"] == len(sub_dims)
    assert saved_audit["masked_dimension_count"] == len(sub_dims)
    assert saved_audit["dimension_clearance"]["checked_dimensions"] == len(sub_dims)
    assert saved_audit["dimension_clearance"]["collision_count"] == 0
    assert saved_audit["pile_length_reference_count"] == 2 * sum(bool(p["piles"]) for p in piers)
    printed = saved_audit["printed_text_clearance"]
    assert printed["checked_views"] == len(views) + saved_audit["full_pit_view_count"]
    assert printed["checked_texts"] == saved_audit["dimension_clearance"]["checked_texts"] + 3 * saved_audit["full_pit_view_count"]
    assert min(printed["minimum_text_to_stroke_mm"], printed["minimum_text_to_text_mm"]) > 0
    cap_thickness = next(d for d in sub_dims if d.get_xdata("QX_DRAWING_VIEW")[0].value.endswith("p5:front")
                         and d.get_measurement() == pytest.approx(1.4))
    cap_label = cap_thickness.get_geometry_block().query("MTEXT")[0]
    assert cap_thickness.override().get("dimtfill") == 1 and cap_label.plain_text() == "1.4"
    assert cap_label.dxf.bg_fill == 3 and cap_label.dxf.box_fill_scale == pytest.approx(1.08)
    assert saved_audit["column_hatch_count"] == len(sub_hatches)
    pile_circles = doc.modelspace().query('LWPOLYLINE[linetype=="HIDDEN"]')
    assert len(pile_circles) == saved_audit["hidden_pile_circle_count"] == 4
    for circle in pile_circles:
        assert circle.closed and [b for _,_,b in circle.get_points("xyb")] == [1., 1.]
        assert circle.dxf.ltscale == pytest.approx(6.)
    assert saved_audit["minimum_dimension_text_height_mm"] == pytest.approx(2.5)
    for layout_name in ("横断面001", "纵断面001"):
        assert {t.dxf.style for t in doc.layouts.get(layout_name).query("MTEXT")} == {"ttfs0.7"}
    pit_views = [v for v in audit["detail_views"] if v.get("geometry_origin") == "aqueduct_excavation_2.0"]
    assert len(pit_views) == saved_audit["full_pit_view_count"] > 0
    assert set(saved_audit["full_pit_annotations"]) == {v["view_id"] for v in pit_views}
    for view in pit_views:
        pid, direction = view["view_id"].rsplit(":", 2)[-2:]
        pier = next(p for p in piers if p["pier_id"] == pid)
        source = pier["contours"][direction.removeprefix("pit_")]
        expected = sorted((x,y) for p in source if p["kind"] == "excavation" for x,y in p["points"])
        actual = sorted((x-view["model_offset"][0],y) for e in doc.modelspace().query('LWPOLYLINE[layer=="基坑坡线"]')
                        if e.get_xdata("QX_DRAWING_VIEW")[0].value == view["view_id"] for x,y in e.get_points("xy"))
        np.testing.assert_allclose(actual, expected, rtol=0, atol=1e-7)
    high_pier = max(piers, key=lambda p: p["beam_tiers"])
    frame = high_pier["preset"]["frame"]
    pitch = frame["beam_y_height"] + frame["beam_clear_vertical"]
    repeated = f'{high_pier["beam_tiers"]-1}×{pitch:g}='
    assert any(d.dxf.text == repeated + "<>" and
               d.get_measurement() == pytest.approx((high_pier["beam_tiers"]-1)*pitch)
               for d in sub_dims if d.get_xdata("QX_DRAWING_VIEW")[0].value.endswith(high_pier["pier_id"]+":front"))
    # Front and side elevation views share the exact same CAD scale per pier
    by_pier = {}
    for v in views:
        by_pier.setdefault(v["view_id"].rsplit(":", 1)[0], {})[v["projection"]] = v["scale"]
    assert all(pair["front"] == pair["side"] for pair in by_pier.values())


def test_saved_dimension_clearance_detects_witness_arrow_adjacent_dimension_and_slope(tmp_path):
    from 土石方计算.io.aqueduct_annotation_geometry import PrintedTextClearance, annotation_box, dimension_clearance

    doc = ezdxf.new("R2013", setup=True)
    model = doc.modelspace()
    dim = model.add_linear_dim(base=(0, 3), p1=(0, 0), p2=(4, 0))
    dim.render()
    neighbour = model.add_linear_dim(base=(10, 3), p1=(10, 0), p2=(14, 0))
    neighbour.render()
    label = dim.dimension.get_geometry_block().query("MTEXT")[0]
    # Place the labels in empty space, then deliberately run four kinds of visible
    # entities across the first label. The other label remains completely clear.
    label.dxf.insert = (1, 8)
    label.set_bg_color("canvas", scale=1.08)
    neighbour.dimension.get_geometry_block().query("MTEXT")[0].dxf.insert = (12, 8)
    cx, cy = annotation_box(label).centroid.coords[0]
    dim.dimension.get_geometry_block().query("LINE")[0].dxf.end = (cx, cy)
    dim.dimension.get_geometry_block().query("INSERT")[0].dxf.insert = (cx, cy)
    neighbour.dimension.get_geometry_block().query("LINE")[0].dxf.end = (cx, cy)
    model.add_lwpolyline([(cx - 2, cy), (cx + 2, cy)], dxfattribs={"layer": "基坑坡线"})
    path = tmp_path / "尺寸文字与笔画.dxf"
    doc.saveas(path)
    saved = ezdxf.readfile(path)
    counts, conflicts = dimension_clearance(list(saved.modelspace()), scale=100)
    assert counts["checked_dimensions"] == 2
    assert sorted(role for _, _, role, _ in conflicts) == ["基坑坡线", "相邻尺寸", "自身尺寸", "自身尺寸"]
    with pytest.raises(ValueError, match="打印字形"):
        PrintedTextClearance(saved).check_view("试验", list(saved.modelspace()), 100)


def test_detail_sheet_reports_pier_when_material_label_cannot_fit():
    from 土石方计算.io.aqueduct_substructure_dxf import detail_sheets

    _, _, owner = mixed_project()
    pier = owner["section"]["aqueduct_frame_layout"]["generated_snapshot"]["piers"][1]
    pier.update(asset_id="aqueduct", name="渡槽")
    pier["preset"]["frame"]["concrete_grade"] = "很长的自定义材料名称" * 30
    doc = ezdxf.new("R2013")
    with pytest.raises(ValueError, match="2#的结构立面图.*当前分栏"):
        detail_sheets(doc, doc.modelspace(), {"aqueduct_substructure_piers": [pier]}, 0, 420, 297, [])


def test_mixed_sources_change_and_explicit_regeneration():
    ground,route,owner = mixed_project()
    assert not frame_sources_changed(owner,alignment=route)
    for change in ("profile","layout","snapshot"):
        edited = deepcopy(owner)
        layout = edited["section"]["aqueduct_frame_layout"]
        if change=="profile":
            edited["profile_points"][0]["elevation"] += .1
        elif change=="layout":
            layout["piers"][1]["overrides"]["beam_tiers"] = 0
        else:
            layout["generated_snapshot"]["piers"][0]["quantities"]["footing"] += 1.
        if change!="snapshot":
            assert frame_sources_changed(edited,alignment=route)
        with pytest.raises(ValueError,match="重新生成"):
            validate_aqueduct_frame_generation(edited,ground,alignment=route)
        refreshed=generate_aqueduct_frames(edited,ground,alignment=route)
        validate_aqueduct_frame_generation(refreshed,ground,alignment=route)

    points = ground.points.copy()
    points[:,2] += .15
    new_ground = TINModel(points,ground.triangles.copy())
    from 土石方计算.services.aqueduct_frames import _height_terrain_basis
    assert frame_sources_changed(owner,alignment=route,terrain_basis=_height_terrain_basis(new_ground))
    with pytest.raises(ValueError,match="重新生成"):
        validate_aqueduct_frame_generation(owner,new_ground,alignment=route)
    refreshed = generate_aqueduct_frames(owner,new_ground,alignment=route)
    rows = refreshed["section"]["aqueduct_frame_layout"]["generated_snapshot"]["piers"]
    assert [p["ground_elevation"] for p in rows] == pytest.approx([6.15]*5)
    assert rows[1]["frame_height_m"] == pytest.approx(4.6)


def test_optional_bearing_pads_reconcile_as_separate_concrete(tmp_path):
    ground, route, owner = mixed_project()
    layout = deepcopy(owner["section"]["aqueduct_frame_layout"])
    layout["top_interface"].update(bearing_pad_include_in_concrete=True, bearing_height_m=.08,
                                   bearing_pad_grade="C30")
    owner = generate_aqueduct_frames(owner, ground, layout=layout, alignment=route)
    inputs = {"networks":[{"network_id":"试验渠", "alignment":route.to_dict(), "assets":[owner]}]}
    _, payload = calculate_workbench(ground, inputs, accuracy={"profile_step":20.})
    path = tmp_path/"垫石单列.xlsx"
    export_section_result(payload, path, write_audit=False)
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        def records(sheet):
            headers, *data = book[sheet].values
            return [dict(zip(headers, row)) for row in data]
        pads = sum(r["垫石混凝土（m³）"] for r in records("渡槽下部结构逐墩明细") if r["垫石等级"]=="C30")
        assert pads == pytest.approx(5*2*.4*.4*.12)
        assert sum(r["数量"] for r in records("结构形式汇总") if r["项目"]=="C30垫石混凝土") == pytest.approx(pads)
    finally:
        book.close()


def test_catalogue_revision_preserves_adopted_dimensions(monkeypatch):
    from 土石方计算.services import aqueduct_substructure_presets as presets
    ground,route,owner = mixed_project()
    revised = presets.builtin_presets()
    revised["YDS_S1_SPREAD"]["frame"]["col_width_y"] += .03
    monkeypatch.setattr(presets,"builtin_presets",lambda:deepcopy(revised))
    assert not frame_sources_changed(owner,alignment=route)
    assert generate_aqueduct_frames(owner,ground,alignment=route)==owner
