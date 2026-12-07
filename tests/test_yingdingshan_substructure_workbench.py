"""在总图实测点建立 TIN，以原施工图桩号、图示排架高和 13m 桩长回归整线。"""
import json
import math
from pathlib import Path

import pytest
from shapely.geometry import LineString, Polygon, box, shape

from tests.test_aqueduct_substructure_geometry import PIERS, RHINO_NET
from 土石方计算.core.tin_builder import TINBuilder
from 土石方计算.models.terrain import TerrainPoint
from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
from 土石方计算.services.aqueduct_substructure_presets import default_layout, yingdingshan_piers
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.workbench_calculator import calculate_workbench


STATIONS = [4,12,26,40,54,68,82,96,110,124,138,152,166,180,194,202]
GCD_POINTS = Path(__file__).with_name("fixtures") / "yingdingshan_gcd_points.json"
pytestmark = pytest.mark.skipif(not GCD_POINTS.is_file(), reason="需要本地营顶山实测点文件")


def measured_alignment_inputs():
    start, end = 14506.625,14712.625
    xy0, xy1 = [574939.1966,3079586.2865],[575036.5315,3079404.7323]
    angle = math.atan2(xy1[1]-xy0[1],xy1[0]-xy0[0])
    route = NetworkAlignment([dict(kind="line",length=206.,station_start=start,station_end=end,
                                   tangent_angle=angle,start_xy=xy0,end_xy=xy1)],[],start_station=start)
    source = dict(asset_id="YDS",name="营顶山渡槽",kind="aqueduct",section_type="aqueduct_u",
                  station_start=start,station_end=end,
                  profile_points=[dict(station=start,elevation=1081.599),dict(station=end,elevation=1081.391)],
                  section=dict(inner_radius=.95, inner_height=1.56,base_thickness=.30,
                               wall_thickness_left=.15,wall_thickness_right=.15),
                  construction=dict(target_mode="restore_terrain",working_space_left=0.,working_space_right=0.,
                                    bedding_thickness=0.,bedding_extension=0.,excavation_slope_left=0.,excavation_slope_right=0.))
    layout = default_layout()
    layout["top_interface"]["sync_from_body"] = False
    layout["piers"] = yingdingshan_piers(start)
    layout["stations"] = [row["station"] for row in layout["piers"]]
    points = [TerrainPoint(x,y,z,source=handle) for handle,x,y,z in json.loads(GCD_POINTS.read_text(encoding="utf8"))]
    builder = TINBuilder()
    builder.add_elevation_points(points)
    return source,route,builder.build(),layout


def run_yingdingshan():
    source,route,tin,layout = measured_alignment_inputs()
    generated = generate_aqueduct_frames(source,tin,alignment=route,layout=layout)
    networks = [dict(network_id="南干渠",alignment=route,assets=[generated])]
    _,payload = calculate_workbench(tin,{"networks":networks},accuracy={"profile_step":20.})
    return tin,payload


def test_adopted_haunched_body_closes_over_measured_terrain():
    from PySide6.QtWidgets import QApplication
    from app_渠系计算前端.earthwork.aqueduct_body_dialog import AqueductBodyDialog
    from 土石方计算.services.aqueduct_body_supports import unmatched_support_stations
    app = QApplication.instance() or QApplication([])
    source, route, tin, layout = measured_alignment_inputs()
    editor = AqueductBodyDialog(source)
    assert editor.apply_button.isEnabled(), editor.notice.text()
    assert editor.template_choice.currentData() == "SZ1"
    editor.inset_check.setChecked(True)
    editor.inlet_inset.setText("4")
    editor.outlet_inset.setText("4")
    editor.spans_edit.setText("8 + 14×13 + 8")
    adopted = editor.validated_asset()
    assert adopted is not None, editor.notice.text()
    editor.close()
    owner = generate_aqueduct_frames(adopted,tin,alignment=route,layout=layout)
    assert unmatched_support_stations(owner) == ([],[])
    _, payload = calculate_workbench(tin, {"networks":[dict(network_id="南干渠",alignment=route,assets=[owner])]},
                                     accuracy={"profile_step":20.})
    spans = payload["aqueduct_body_spans"]
    assert len(spans) == 15
    assert sum(span["haunches_m3"] for span in spans) > 0
    piers = payload["aqueduct_substructure_piers"]
    assert len(piers) == 16
    from app_渠系计算前端.earthwork.aqueduct_results import steep_pits
    pits = [p for p in payload["assets"] if p.get("generated_aqueduct_foundation")]
    flagged = steep_pits(pits, piers)
    assert {p["substructure_pier_id"] for p in pits if p["asset_id"] in flagged} == {"pier-15","pier-16"}


def test_measured_dxf_terrain_and_rhino_reference_close_in_workbench():
    tin, payload = run_yingdingshan()
    assert (tin.num_points,tin.num_triangles) == (581,1139)
    rows = payload["aqueduct_substructure_piers"]
    assert [row["station"]-14506.625 for row in rows] == STATIONS
    assert [row["beam_tiers"] for row in rows] == [n for _,_,n,_ in PIERS]
    assert [row["quantities"]["total_gross"] for row in rows] == pytest.approx(
        [v for _,_,_,v in PIERS],abs=1e-6,rel=0)
    assert sum(len(r["piles"]) for r in rows) == 26
    assert sum(r["quantities"]["total_net"] for r in rows) == pytest.approx(RHINO_NET,abs=2e-6,rel=0)
    pit_ids = {key for row in rows for key in row["pit_ids"]}
    assert len(pit_ids) == 16
    partial_tie = rows[9]
    assert partial_tie["foundation_top_elevation"] > partial_tie["ground_elevation"]
    assert partial_tie["pit_floor_elevation"] < partial_tie["terrain"]["pit_ground_max"]
    assert partial_tie["pit_quantities"]["excavation_volume"] == pytest.approx(16.610448,abs=1e-4)
    for row in rows:
        for view in ("front","side"):
            ground = next(p for p in row["contours"][view] if p["kind"]=="ground")
            assert ground["points"] == row["terrain"]["view_profiles"][view]
        pit = row["pit_quantities"]
        assert pit["overburden_volume"]+pit["bedrock_volume"] == pytest.approx(pit["excavation_volume"],abs=1e-6)
    actual = sum(i["quantity"] for i in payload["quantity_items"] if i["unit"]=="m3" and (
        i["component_id"].startswith("substructure_") or
        (i["asset_id"] in pit_ids and i["component_id"] in ("concrete","bedding"))
    ))
    assert actual == pytest.approx(RHINO_NET,abs=2e-6,rel=0)
    assert payload["inputs"]["accuracy"]["overlap_policy"] == "independent_sections"
    from 土石方计算.services.workbench_identity import result_contract_is_current
    old_policy = {"aqueduct_substructure_policy": "aqueduct_substructure_2.0"}
    historical = {**payload, **old_policy, "inputs": {**payload["inputs"], **old_policy}}
    assert result_contract_is_current(payload) and not result_contract_is_current(historical)
    assert [rows[i]["pit_quantities"]["backfill_volume"] for i in (1, 14)] == pytest.approx(
        [355.279372, 564.766285], abs=1e-6, rel=0)
    for pier in rows:
        sections = [s for s in payload["sections"] if s["asset_id"] in pier["pit_ids"]]
        assert any(s["station"] == 0 for s in sections)
        caps = [[Polygon(v["points"]) for v in pier["contours"][name] if v["kind"] == "cap"]
                for name in ("front", "side")]
        if not caps[0]:
            assert not caps[1] and pier["foundation_kind"] == "end_abutment"
            continue
        (cross,), (side,) = caps
        xmin, zmin, xmax, zmax = side.bounds
        for section in sections:
            if not xmin-1e-9 <= section["station"] <= xmax+1e-9:
                continue
            station = min(xmax, max(xmin, section["station"]))
            # At an outer end face the sample on the exterior side represents
            # the following interval and intentionally has no cap occupancy.
            if ((abs(station-xmin) < 1e-9 and section["side"] == "left")
                    or (abs(station-xmax) < 1e-9 and section["side"] == "right")):
                continue
            extent = side.intersection(LineString([(station, zmin-1), (station, zmax+1)]))
            cap = cross.intersection(box(cross.bounds[0], extent.bounds[1], cross.bounds[2], extent.bounds[3]))
            assert cap.intersection(shape(section["roles"]["backfill"]["geometry"])).area < 1e-9, (
                pier["label"], section["station"], section["side"])
