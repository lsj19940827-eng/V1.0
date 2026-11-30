"""User cradle angle/base-depth inputs reach actual fixed-section earthwork."""
import hashlib
import json
import math
import os
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import shape

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.design_profiles import normalize_design_profile
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.network_section_calculator import calculate_network_sections


def run_case(angle, base_thickness):
    # The measured surface, actual axis and outside diameter are unchanged
    # across cases. Only the two exposed cradle controls change.
    tin = TINModel(np.array([[-20., -20., 10.], [30., -20., 10.],
                             [30., 20., 10.], [-20., 20., 10.]]),
                   np.array([[0, 1, 2], [0, 2, 3]]))
    axis = normalize_design_profile(
        [{"station": 0., "elevation": 7.5}, {"station": 10., "elevation": 7.5}],
        reference="pipe_axis")
    asset = {"asset_id": "cradle-parameter-check", "name": "DN900 bedding cradle",
             "kind": "pipe", "section_type": "circular_culvert", "workbench_geometry": True,
             "station_start": 0., "station_end": 10., "design_profile": axis,
             "section": {"earthwork_envelope_only": True, "outer_diameter": .9},
             "construction": {"installation_mode": "buried", "burial_mode": "actual_axis",
                 "target_mode": "restore_terrain", "excavation_base_mode": "flat",
                 "topsoil_stripping_thickness_m": 0.,
                 "working_space_reference": "pipe_outer", "working_space_left": .8,
                 "working_space_right": .8, "excavation_slope_left": 1., "excavation_slope_right": 1.,
                 "bedding_thickness": 0., "bedding_extension": 0.,
                 "pipe_seat": {"enabled": True, "material_role": "bedding",
                     "bottom_width_mode": "trench_bottom", "support_angle": angle,
                     "base_thickness": base_thickness}}}
    alignment = build_ip_alignment([{"x": 0., "y": 0.}, {"x": 10., "y": 0.}])
    result = calculate_network_sections(tin, {"alignment": alignment, "assets": [asset]},
        profile_step=10., sampling_mode="fixed", max_refinements=0, arc_segments=1024,
        terrain_event_policy="regular", material_joint_policy="section_union",
        overlap_policy="independent_sections")
    assert sorted({s["station"] for s in result.sections}) == [0., 10.]
    floor = 7.5-.45-base_thickness
    width = 2.5
    depth = 10.-floor
    hand_excavation = (width*depth + depth**2)*10.
    half_angle = math.radians(angle)/2
    rise = .45*(1-math.cos(half_angle))
    circular_segment = .45**2*(half_angle-math.sin(half_angle)*math.cos(half_angle))
    height=base_thickness+rise
    hand_bedding = (width*height+height**2-circular_segment)*10.
    assert result.quantities["excavation_volume"] == pytest.approx(hand_excavation, abs=1e-9)
    assert result.quantities["bedding_volume"] == pytest.approx(hand_bedding, abs=1e-4)
    assert result.quantities["backfill_volume"] == pytest.approx(
        hand_excavation-math.pi*.45**2*10.-hand_bedding, abs=1e-4)
    assert result.quantities["embankment_volume"] == 0.
    assert result.quantities["concrete_volume"] == 0.
    section_evidence = []
    for section in result.sections:
        geometry = section["structure_geometry"]
        outer = shape(geometry["outer"])
        bedding = shape(geometry["materials"]["bedding"])
        assert geometry["pipe_centers"] == [[0., 7.5]]
        assert geometry["pipes"][0]["outer_diameter"] == .9
        assert outer.bounds == pytest.approx((-.45, 7.05, .45, 7.95))
        assert bedding.bounds == pytest.approx((-width/2-height, floor, width/2+height, 7.05+rise))
        assert geometry["bedding_side_boundary"]["resolved_from_actual_excavation"] is True
        assert geometry["bedding_side_boundary"]["mode"]=="excavation"
        assert section["construction_floor"][0] == pytest.approx((-1.25, floor))
        assert section["construction_floor"][-1] == pytest.approx((1.25, floor))
        assert bedding.intersection(outer).area == pytest.approx(0., abs=1e-10)
        section_evidence.append({"station": section["station"], "construction_floor": section["construction_floor"],
            "pipe_axis": geometry["pipe_centers"], "outer_bounds": list(outer.bounds),
            "bedding_bounds": list(bedding.bounds), "bedding_area": bedding.area})
    return {"support_angle_degrees": angle, "base_thickness_m": base_thickness,
            "outer_diameter_m": .9, "axis_elevation_m": 7.5, "floor_elevation_m": floor,
            "cradle_bottom_width_m": width, "bottom_width_mode":"trench_bottom", "hand_excavation_volume_m3": hand_excavation,
            "hand_bedding_volume_m3": hand_bedding, "quantities": result.quantities,
            "sections": section_evidence}


def test_user_cradle_angle_and_pipe_bottom_depth_both_change_actual_earthwork(tmp_path):
    angles = [run_case(angle, .2) for angle in (90., 120., 150.)]
    depths = [run_case(120., .1), angles[1], run_case(120., .3)]
    assert angles[0]["quantities"]["bedding_volume"] < angles[1]["quantities"]["bedding_volume"] < angles[2]["quantities"]["bedding_volume"]
    assert angles[0]["quantities"]["backfill_volume"] > angles[1]["quantities"]["backfill_volume"] > angles[2]["quantities"]["backfill_volume"]
    assert len({v["floor_elevation_m"] for v in angles}) == 1
    assert len({v["quantities"]["excavation_volume"] for v in angles}) == 1
    assert depths[0]["floor_elevation_m"] > depths[1]["floor_elevation_m"] > depths[2]["floor_elevation_m"]
    assert depths[0]["quantities"]["excavation_volume"] < depths[1]["quantities"]["excavation_volume"] < depths[2]["quantities"]["excavation_volume"]
    assert depths[0]["quantities"]["backfill_volume"] < depths[1]["quantities"]["backfill_volume"] < depths[2]["quantities"]["backfill_volume"]
    evidence = {"status": "PASS", "method": "production fixed 10m section calculation on measured plane TIN and actual pipe_axis",
                "only_changed_inputs": ["construction.pipe_seat.support_angle", "construction.pipe_seat.base_thickness"],
                "angle_cases": angles, "base_depth_cases": depths,
                "test_file": str(Path(__file__).resolve()), "source_sha256": {}}
    root = Path(__file__).resolve().parents[1]
    for path in [Path(__file__), root/"土石方计算/services/section_geometry.py",
                 root/"土石方计算/services/network_section_calculator.py"]:
        evidence["source_sha256"][str(path.resolve())] = hashlib.sha256(path.read_bytes()).hexdigest()
    directory = Path(os.environ.get("QX_PIPE_CRADLE_EVIDENCE_DIR", str(tmp_path)))
    directory.mkdir(parents=True, exist_ok=True)
    (directory/"管座包角与管底厚度_实际10m算量回归.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
