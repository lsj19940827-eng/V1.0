"""Height dimensions use real active column cuts; exports add no quantity pages."""
from copy import deepcopy

import ezdxf
import pytest
from openpyxl import load_workbook

from tests.test_aqueduct_frame_generation import asset, alignment, terrain, weathering_layout
from 土石方计算.io.workbench_drawings import save_dxf,save_xlsx,_component_role,NAMES
from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
from 土石方计算.services.workbench_calculator import calculate_workbench


def test_actual_column_cuts_get_height_dimensions_and_short_levels_without_text_pages(tmp_path):
    ground, route = terrain(), alignment()
    current = generate_aqueduct_frames(asset(), ground, layout=weathering_layout("weak"), alignment=route)
    columns = list(current["section"]["discrete_components"])
    for column in columns:
        proof = column["frame_height_basis"]
        current["section"]["discrete_components"].append({
            "component_id": "footing_"+column["component_id"], "name": "TEST指定基础",
            "material": "concrete", "grade": "C30", "scope_category": "foundation",
            "station_start": column["frame_station"]-1., "station_end": column["frame_station"]+1.,
            "offset": column["offset"], "width": 2., "excavate": True,
            "bottom_elevation": proof["foundation_bottom_elevation"],
            "top_elevation": proof["foundation_top_elevation"],
            "construction": {**{f"working_space_{side}": .5 for side in ("left", "right", "front", "back")},
                             **{f"excavation_slope_{side}": 0. for side in ("left", "right", "front", "back")},
                             "bedding_thickness": 0., "bedding_extension": 0.},
        })
    _, payload = calculate_workbench(ground, {"networks": [{"network_id": "TEST", "alignment": route, "assets": [current]}]},
                                     accuracy={"profile_step": 10.})
    original = deepcopy(payload)
    path = tmp_path/"按图标柱高.dxf"
    audit = save_dxf(payload, path, all_sections=True, include_plan=False, include_profile=False)
    saved = ezdxf.readfile(path)
    assert payload == original
    assert audit["saved_no_overlap"] and audit["saved_viewport_group_isolation_verified"]
    assert not any(layout.name.startswith("附属计量") for layout in saved.layouts)
    # Dimstyle overrides are stored as DSTYLE xdata, not always direct DXF
    # attributes, so resolve the effective style used by each saved dimension.
    dims = [entity for entity in saved.modelspace().query("DIMENSION")
            if entity.override().get("dimpost") == "H=<>m"]
    assert dims
    expected = {round(column["frame_height_basis"]["height_m"], 6) for column in columns}
    assert {round(entity.get_measurement(), 6) for entity in dims} == expected
    active = {record["section_id"] for record in payload["sections"]
              if any(spec.get("generated_aqueduct_frame") and spec.get("geometry", {}).get("coordinates")
                     for spec in record.get("structure_geometry", {}).get("component_regions", {}).values())}
    full_details=[view for view in audit["detail_views"] if view["geometry_origin"]=="saved_frame_columns_and_full_foundations"]
    assert {view["station"] for view in full_details}=={110.,130.}
    allowed_views={str(value)+":cross" for value in active}|{view["view_id"] for view in full_details}
    assert all(entity.get_xdata("QX_DRAWING_VIEW")[0].value in allowed_views for entity in dims)
    labels = {entity.dxf.text for entity in saved.modelspace().query("TEXT")}
    for column in columns:
        proof = column["frame_height_basis"]
        assert f"基顶▽{proof['foundation_top_elevation']:.3f}" in labels
        assert f"基底▽{proof['foundation_bottom_elevation']:.3f}" in labels
    _assert_full_frame_footings(saved,audit,current)


def _assert_full_frame_footings(saved,audit,current):
    members={member["component_id"]:member for member in current["section"]["discrete_components"]}
    full_details=[view for view in audit["detail_views"] if view["geometry_origin"]=="saved_frame_columns_and_full_foundations"]
    assert full_details
    for view in full_details:
        assert view["quantity_status"]=="display_only_not_added_to_totals"
        assert len(view["foundation_component_ids"])==len(view["column_component_ids"])==2
        ox,oy=view["model_offset"]
        for cid in view["foundation_component_ids"]:
            member=members[cid];layer=NAMES[_component_role(member)]
            outlines=[entity for entity in saved.modelspace().query("LWPOLYLINE")
                if entity.dxf.layer==layer and entity.get_xdata("QX_DRAWING_VIEW")[0].value==view["view_id"]]
            assert outlines
            expected=(member["offset"]-member["width"]/2,member["bottom_elevation"],
                member["offset"]+member["width"]/2,member["top_elevation"])
            bounds=[]
            for entity in outlines:
                coordinates=list(entity.get_points("xy"))
                bounds.append((min(point[0] for point in coordinates)-ox,min(point[1] for point in coordinates)-oy,
                    max(point[0] for point in coordinates)-ox,max(point[1] for point in coordinates)-oy))
            assert any(value==pytest.approx(expected) for value in bounds)
        dimensions=[entity for entity in saved.modelspace().query("DIMENSION")
            if entity.get_xdata("QX_DRAWING_VIEW")[0].value==view["view_id"]]
        for prefix,key in (("W=<>m","width"),("T=<>m",None)):
            expected={round(members[cid][key] if key else members[cid]["top_elevation"]-members[cid]["bottom_elevation"],6)
                for cid in view["foundation_component_ids"]}
            assert {round(entity.get_measurement(),6) for entity in dimensions if entity.override().get("dimpost")==prefix}==expected


def _automatic_foundation_payload():
    ground,route=terrain(),alignment()
    config=weathering_layout("weak")
    config["weathering_foundation"]["weak_bottom_depth_m"]=None
    config["foundation"]={"enabled":True,"length_m":2.,"width_m":2.,"material":"concrete","grade":"C30",
        "pit_construction":{**{f"working_space_{side}":.5 for side in ("left","right","front","back")},
            **{f"excavation_slope_{side}":0. for side in ("left","right","front","back")},
            "bedding_thickness":0.,"bedding_extension":0.}}
    current=generate_aqueduct_frames(asset(),ground,layout=config,alignment=route)
    _,payload=calculate_workbench(ground,{"networks":[{"network_id":"TEST","alignment":route,"assets":[current]}]},accuracy={"profile_step":10.})
    return current,payload


def test_automatic_foundations_export_complete_each_frame_and_real_pit_sections_without_recounting(tmp_path):
    current,payload=_automatic_foundation_payload()
    original=deepcopy(payload)
    foundations=[member for member in current["section"]["discrete_components"] if member.get("generated_aqueduct_foundation_member")]
    assert len(foundations)==4
    path=tmp_path/"自动完整柱基础.dxf"
    audit=save_dxf(payload,path,interval=20.,include_plan=False,include_profile=False)
    saved=ezdxf.readfile(path)
    assert payload==original and audit["saved_no_overlap"] and audit["saved_viewport_group_isolation_verified"]
    assert audit["supplementary_quantities"]["saved_hidden_records_exact"]
    hidden=next(table for table in audit["supplementary_quantities"]["hidden_records"]["tables"] if table["title"]=="排架扩大基础")
    hidden_rows=[dict(zip(hidden["headers"],row)) for row in hidden["records"]]
    assert {row["基础构件编号"] for row in hidden_rows}=={member["component_id"] for member in foundations}
    measured={row["asset_id"]:row for row in payload["rows"]}
    assert all(row["已计基坑回填m3"]==measured[row["独立基坑编号"]]["backfill_volume"] for row in hidden_rows)
    _assert_full_frame_footings(saved,audit,current)
    assert {view["station"] for view in audit["detail_views"]
        if view["geometry_origin"]=="saved_frame_columns_and_full_foundations"}=={110.,130.}
    pits={pit["asset_id"] for pit in payload["inputs"]["workbench"]["pits"] if pit.get("generated_aqueduct_foundation")}
    assert pits<={view["asset_id"] for view in audit["sections"]}
    for view in audit["sections"]:
        if view["asset_id"]!=current["asset_id"]:continue
        expected={member["component_id"] for member in foundations
            if member["station_start"]<view["station"]<member["station_end"]
            or view["station"]==member["station_start"] and ":left" not in view["section_id"]
            or view["station"]==member["station_end"] and ":left" in view["section_id"]}
        assert set(view["display_foundation_component_ids"])==expected
    labels=[entity.dxf.text for entity in saved.modelspace().query("TEXT")]
    assert "L=2.000m" in labels
    assert not any(layout.name.startswith(("附属计量","计量范围")) for layout in saved.layouts)


def test_automatic_foundation_excel_and_hidden_records_match_separately_counted_pit_rows(tmp_path):
    current,payload=_automatic_foundation_payload()
    original=deepcopy(payload)
    path=tmp_path/"自动基础独立清单.xlsx"
    save_xlsx(payload,path)
    saved=load_workbook(path,read_only=True,data_only=True)
    try:
        values=list(saved["排架扩大基础"].values)
        rows=[dict(zip(values[0],row)) for row in values[1:]]
        assert len(rows)==4
        measured={row["asset_id"]:row for row in payload["rows"]}
        columns={member["component_id"] for member in current["section"]["discrete_components"] if member.get("generated_aqueduct_frame")}
        assert {row["关联柱编号"] for row in rows}==columns
        for row in rows:
            source=measured[row["独立基坑编号"]]
            assert row["沿线基础长m"]==row["横向基础宽m"]==2.
            assert row["基础范围地形最低高程m"]<row["基础范围地形最高高程m"]
            assert row["基础平面面积m2"]==row["有效地形覆盖面积m2"]==pytest.approx(4.)
            assert row["已计基础混凝土m3"]==pytest.approx(source["concrete_volume"])
            assert row["已计基坑开挖m3"]==pytest.approx(source["excavation_volume"])
            assert row["已计基坑回填m3"]==pytest.approx(source["backfill_volume"])
            assert row["采用持力层底高程m"] is None
            assert "不另相加" in row["计量归属"]
    finally:saved.close()
    assert payload==original
