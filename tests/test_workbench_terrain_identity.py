import json
import numpy as np

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.workbench_calculator import calculate_workbench,DEFAULT_ACCURACY
from 土石方计算.services.independent_project import input_hash,terrain_identity


def inputs():
    return {"alignment":build_ip_alignment([{"x":0.,"y":0.},{"x":10.,"y":0.}]),"assets":[
        {"asset_id":"a","section_type":"rectangular_culvert","station_start":0.,"station_end":10.,"enabled":True,
         "profile_points":[{"station":0.,"elevation":8.},{"station":10.,"elevation":8.}],
         "section":{"inner_width":2.,"inner_height":1.,"wall_thickness":.2,"base_thickness":.2,"roof_thickness":.2},
         "construction":{"target_mode":"restore_terrain","bedding_thickness":.1,"bedding_extension":.2,"working_space_left":.5,
                         "working_space_right":.5,"excavation_slope_left":0.,"excavation_slope_right":0.}}]}


def tin(mode,z=10.,tolerance=.01):
    value=TINModel(np.array([[-100.,-100.,z],[100.,-100.,z],[100.,100.,z],[-100.,100.,z]]),np.array([[0,1,2],[0,2,3]]))
    value.import_report={"source_sha256":"same_original_dwg_test_identity","terrain_mode":mode,"units":"m",
                         "terrain_options":{"curve_tolerance":tolerance}}
    return value


def test_same_original_file_distinct_actual_mode_has_distinct_saved_identity():
    _,points=calculate_workbench(tin("points"),inputs())
    _,combined=calculate_workbench(tin("combined"),inputs())
    assert terrain_identity(points["terrain"])==terrain_identity(combined["terrain"])
    assert points["input_hash"]!=combined["input_hash"]
    assert points["inputs"]["terrain_choice"]["terrain_mode"]=="points"
    restored=json.loads(json.dumps(points))
    assert input_hash(restored["inputs"],terrain_identity(restored["terrain"]))==restored["input_hash"]


def test_same_mode_same_source_hash_actual_geometry_and_options_bound():
    _,first=calculate_workbench(tin("points"),inputs())
    _,higher=calculate_workbench(tin("points",11.),inputs())
    _,options=calculate_workbench(tin("points",tolerance=.005),inputs())
    assert first["inputs"]["terrain_choice"]["actual_mesh_sha256"]!=higher["inputs"]["terrain_choice"]["actual_mesh_sha256"]
    assert len({first["input_hash"],higher["input_hash"],options["input_hash"]})==3
    assert first["excavation_volume"]!=higher["excavation_volume"]


def test_current_defaults_preserve_fixed_spacing_and_independent_section_contract():
    # The first-version adaptive defaults were removed on 2026-10-18.
    assert DEFAULT_ACCURACY["sampling_mode"] == "fixed"
    assert DEFAULT_ACCURACY["profile_step"] == 20.
    assert DEFAULT_ACCURACY["max_refinements"] == 0
    assert DEFAULT_ACCURACY["lateral_refinement"] is False
    assert DEFAULT_ACCURACY["overlap_policy"] == "independent_sections"
