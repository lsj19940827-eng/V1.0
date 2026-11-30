from copy import deepcopy
import pytest
from shapely.geometry import mapping

from 土石方计算.services.section_geometry import section_structure,add_foundation_materials,structure_mapping
from 土石方计算.services.support_validation import inspect_section_support,require_section_support,SupportValidationError


def case(z=9.8,bedding=.1):
    asset={"asset_id":"pipe","name":"真实支承参照","kind":"pipe","section_type":"circular_siphon","workbench_geometry":True,
        "section":{"inner_diameter":1.,"wall_thickness":.1,"material":"concrete"},
        "construction":{"installation_mode":"buried","target_mode":"restore_terrain","bedding_thickness":bedding,"bedding_extension":.2}}
    structure=add_foundation_materials(section_structure(asset,elevation=z),asset["construction"])
    record={"asset_id":"pipe","station":5.,"side":"left","ground_points":[[-2.,10.],[2.,10.]],
        "structure_geometry":structure_mapping(structure),"construction_geometry":{"measured":mapping(structure["measured"])}}
    return asset,record


def test_floating_buried_restore_rejected_without_changing_axis_or_geometry():
    asset,record=case(12.);before=deepcopy(record)
    with pytest.raises(SupportValidationError,match="恢复原地面无法支承") as error:require_section_support(asset,record)
    assert error.value.code=="unsupported_buried_restore"
    assert error.value.diagnostics[0]["gap_m"]==pytest.approx(1.3)
    assert record==before


def test_supported_pipe_crown_may_remain_exposed():
    asset,record=case()
    assert record["structure_geometry"]["pipes"][0]["outer_top"]>10.
    assert require_section_support(asset,record)["passed"]


def test_every_original_ground_break_inside_support_footprint_is_checked():
    asset,record=case()
    record["ground_points"]=[[-2.,10.],[-.1,10.],[0.,8.9],[.1,10.],[2.,10.]]
    report=inspect_section_support(asset,record)
    assert not report["passed"]
    assert any(d.get("offset")==0. and d.get("gap_m")==pytest.approx(.2) for d in report["diagnostics"])


def test_no_bedding_checks_real_pipe_bottom_not_roof():
    asset,record=case(bedding=0.)
    assert require_section_support(asset,record)["checked_contacts"]==1
    asset,record=case(12.,bedding=0.)
    assert inspect_section_support(asset,record)["diagnostics"][0]["gap_m"]==pytest.approx(1.4)


@pytest.mark.parametrize("ground",[[[-.1,10.],[.1,10.]],[[-2.,10.],[0.,None],[2.,10.]],[]])
def test_missing_or_uncovered_terrain_rejected_without_extrapolation(ground):
    asset,record=case();record["ground_points"]=ground
    report=inspect_section_support(asset,record)
    assert not report["passed"] and report["diagnostics"][0]["code"]=="unknown_buried_support"


def test_exposed_pipe_skipped_but_closed_culvert_checks_support():
    asset,record=case(12.)
    asset["construction"]["installation_mode"]="exposed"
    assert not inspect_section_support(asset,record)["applicable"]
    asset["construction"]["installation_mode"]="buried";asset["section_type"]="circular_culvert";asset["kind"]="culvert"
    assert inspect_section_support(asset,record)["applicable"] and not inspect_section_support(asset,record)["passed"]


@pytest.mark.parametrize("stype",["rectangular_culvert","arch_culvert","circular_culvert"])
@pytest.mark.parametrize("floating",[False,True])
def test_actual_closed_culverts_restore_support_and_exposed_roofs(stype,floating):
    from 土石方计算.models.terrain import TINModel
    from 土石方计算.services.network_alignment import build_ip_alignment
    from 土石方计算.services.workbench_calculator import calculate_workbench,query_workbench_section
    import numpy as np
    z=12. if floating else (9.8 if stype=="circular_culvert" else 9.5)
    asset={"asset_id":"culvert","name":"真实暗涵支承","kind":"culvert","section_type":stype,"enabled":True,
        "station_start":0.,"station_end":10.,"profile_points":[{"station":0.,"elevation":z},{"station":10.,"elevation":z}],
        "section":{"inner_width":2.,"inner_height":1.,"wall_height":1.,"inner_diameter":1.,"wall_thickness":.2,
                   "base_thickness":.2,"roof_thickness":.2,"material":"concrete"},
        "construction":{"installation_mode":"buried","target_mode":"restore_terrain","bedding_thickness":.1,"bedding_extension":.2,
                        "working_space_left":.5,"working_space_right":.5,"excavation_slope_left":0.,"excavation_slope_right":0.}}
    tin=TINModel(np.array([[-100.,-100.,10.],[100.,-100.,10.],[100.,100.,10.],[-100.,100.,10.]]),np.array([[0,1,2],[0,2,3]]))
    network={"alignment":build_ip_alignment([{"x":0.,"y":0.},{"x":10.,"y":0.}]),"assets":[asset]}
    accuracy={"profile_step":5.,"max_refinements":2}
    if floating:
        _,payload=calculate_workbench(tin,network,accuracy=accuracy)
        assert payload["validation"]["automatic_unsupported_only"]
        assert payload["excluded_assets"][0]["reason"]=="管道悬空"
        assert query_workbench_section(tin,network,"culvert",5.,accuracy=accuracy)["skipped"]
    else:
        _,payload=calculate_workbench(tin,network,accuracy=accuracy)
        assert payload["status"]=="READY" and payload["support_validation"]["passed"]
        record=query_workbench_section(tin,network,"culvert",5.,accuracy=accuracy)
        assert record["support_validation"]["passed"]


@pytest.mark.parametrize("axis,valid",[(12.,False),(9.8,True)])
def test_formal_calculate_and_query_guard_before_ready(axis,valid):
    from 土石方计算.models.terrain import TINModel
    from 土石方计算.services.network_alignment import build_ip_alignment
    from 土石方计算.services.workbench_calculator import calculate_workbench,query_workbench_section
    import numpy as np
    asset,_=case(axis);asset.update(station_start=0.,station_end=10.,enabled=True,
        profile_points=[{"station":0.,"elevation":axis},{"station":10.,"elevation":axis}])
    asset["construction"].update(working_space_left=.5,working_space_right=.5,excavation_slope_left=0.,excavation_slope_right=0.)
    network={"alignment":build_ip_alignment([{"x":0.,"y":0.},{"x":10.,"y":0.}]),"assets":[asset]}
    tin=TINModel(np.array([[-100.,-100.,10.],[100.,-100.,10.],[100.,100.,10.],[-100.,100.,10.]]),np.array([[0,1,2],[0,2,3]]))
    accuracy={"profile_step":5.,"relative_tolerance":1e-5,"absolute_tolerance":1e-6,"max_refinements":2}
    if valid:
        _,payload=calculate_workbench(tin,network,accuracy=accuracy)
        assert payload["status"]=="READY" and payload["support_validation"]["passed"]
        record=query_workbench_section(tin,network,"pipe",5.,accuracy=accuracy)
        assert record["support_validation"]["passed"]
        assert record["structure_geometry"]["pipes"][0]["outer_top"]>10.
    else:
        _,payload=calculate_workbench(tin,network,accuracy=accuracy)
        assert payload["validation"]["automatic_unsupported_only"]
        assert query_workbench_section(tin,network,"pipe",5.,accuracy=accuracy)["skipped"]
