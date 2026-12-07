"""Real prepared route offsets and immutable public failure diagnostics."""
from copy import deepcopy
import math

import numpy as np
import pytest

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.network_section_calculator import NetworkSectionCalculationError
from 土石方计算.services.finite_pipe_sections import UnsupportedPipeGeometry
from 土石方计算.services.support_validation import SupportValidationError
from 土石方计算.services.workbench_calculator import prepare_workbench_inputs
from 土石方计算.services.workbench_diagnostics import restore_workbench_diagnostics, restore_workbench_error


def project(two=False):
    networks=[]
    for route,start,x,name in [("A",100.,0.,"渠道甲"),("B",200.,20.,"管道乙")][:2 if two else 1]:
        alignment=NetworkAlignment([{"kind":"line","station_start":start,"station_end":start+10.,"length":10.,
            "start_xy":[x,0.],"end_xy":[x+10.,0.],"tangent_angle":0.}],[],start_station=start)
        asset={"asset_id":"same-id","name":name,"kind":"pressure_pipe","section_type":"circular_siphon",
            "enabled":True,"station_start":start,"station_end":start+10.,"source_identity":"source-"+route,
            "section":{"inner_diameter":1.,"outer_diameter":1.2,"wall_thickness":.1,"material":"steel"},
            "construction":{"target_mode":"restore_terrain","installation_mode":"buried","working_space_left":.2,
                "working_space_right":.2,"bedding_thickness":.1,"bedding_extension":.1,
                "excavation_slope_left":1.,"excavation_slope_right":1.},
            "design_profile":{"reference":"pipe_axis","elements":[{"kind":"line","station_start":start,
                "station_end":start+10.,"z_start":8.,"slope":0.}]}}
        networks.append({"alignment":alignment,"route_id":route,"assets":[asset]})
    tin=TINModel(np.array([[-50.,-50.,10.],[50.,-50.,10.],[50.,50.,10.],[-50.,50.,10.]]),
                 np.array([[0,1,2],[0,2,3]]))
    return tin,{"networks":networks,"pits":[],"excluded":[]}


def prepared(two=False):
    tin,inputs=project(two)
    _,network,_=prepare_workbench_inputs(tin,inputs)
    return network["assets"]


@pytest.mark.parametrize("vertices,holes,public", [
    ([(0, 0), (1, 0), (0, 0)], [], "不同顶点"),
    ([(0, 0), (1, 1), (0, 1), (1, 0)], [], "轮廓交点"),
    ([(0, 0), (4, 0), (4, 4), (0, 4)], [[(5, 5), (6, 5), (6, 6)]], "超出外轮廓的内孔"),
])
def test_geos_failure_keeps_original_evidence_and_describes_geometry(vertices, holes, public):
    from shapely.geometry import Polygon
    from 土石方计算.core.construction_geometry import compute_construction_state

    with pytest.raises(ValueError) as failure:
        compute_construction_state(Polygon(), Polygon(), Polygon(), Polygon(vertices, holes))
    error = failure.value
    raw = str(error)
    restore_workbench_error(error, [{"asset_id": "a", "name": "渡槽"}], coordinate_basis="source",
                            asset_id="a", station=14560.)
    assert "渡槽 K14+560.000" in str(error) and public in str(error)
    assert "[" not in str(error) and error.backend_message == raw


def test_source100_point_restores_real_name_route_side_and_retains_exact_raw_evidence():
    assets=prepared();before=deepcopy(assets)
    raw={"asset_id":"same-id","station":5.25,"side":"left","message":"实际施工范围跨越缺测地形"}
    error=NetworkSectionCalculationError("渠道甲 K5.250: 实际施工范围跨越缺测地形",code="missing_terrain_or_invalid_section",diagnostics=[raw])
    old_message=str(error)
    assert restore_workbench_error(error,assets) is error
    row=error.diagnostics[0]
    assert row["station"]==105.25 and row["station_basis"]=="source"
    assert row["route_id"]=="A" and row["asset_name"]=="渠道甲" and row["source_identity"]=="source-A"
    assert "K0+105.250" in str(error) and "桩前侧" in row["message"] and "缺测地形" in str(error)
    assert "K5.250" not in str(error)
    assert error.backend_message==old_message and error.backend_diagnostics==[raw]
    assert row["backend_diagnostic"]==raw and assets==before


def test_each_side_of_multi_route_collision_uses_its_own_offset_and_identity():
    assets=prepared(True)
    assert [(a["asset_id"],a["station_offset"]) for a in assets]==[("same-id",-100.),("B::same-id",-190.)]
    raw={"asset_id":"B::same-id","station":15.5,"side":"right","other_asset_id":"same-id",
         "other_station":5.25,"other_side":"left","material":"concrete","other_material":"bedding",
         "overlap_area":.00000613,"part_id":2,"other_part_id":0}
    error=NetworkSectionCalculationError("B::same-id K15.500 与 same-id K5.250：concrete/bedding占位冲突",
        code="material_conflict",diagnostics=[raw])
    restore_workbench_error(error,assets);row=error.diagnostics[0]
    assert (row["station"],row["other_station"])==(205.5,105.25)
    assert (row["route_id"],row["other_route_id"])==("B","A")
    assert (row["asset_name"],row["other_asset_name"])==("管道乙","渠道甲")
    assert (row["source_identity"],row["other_source_identity"])==("source-B","source-A")
    assert row["original_asset_id"]==row["other_original_asset_id"]=="same-id"
    assert row["overlap_area"]==raw["overlap_area"] and row["backend_diagnostic"]==raw
    assert "K0+205.500" in str(error) and "K0+105.250" in str(error)
    assert "混凝土/垫层" in str(error) and error.code=="material_conflict"


def test_unconverged_shared_history_is_not_changed_and_repeated_restore_does_not_shift_twice():
    checks=[{"asset_id":"same-id","station_start":0.,"station_end":10.,"scope":"interval",
             "role":"bedding","difference_m3":.7,"allowed_m3":.1,"passed":False},
            {"asset_id":"GLOBAL","role":"bedding","difference_m3":.7,"allowed_m3":.1,"passed":False}]
    history={"checks":checks};before=deepcopy(history)
    error=NetworkSectionCalculationError("断面工程量未收敛",code="not_converged",diagnostics=checks)
    assets=prepared();restore_workbench_error(error,assets);first=deepcopy(error.diagnostics);text=str(error)
    assert history==before and error.backend_diagnostics==checks and error.diagnostics is not checks
    assert error.diagnostics[0]["station_start"]==100. and error.diagnostics[0]["station_end"]==110.
    assert "K0+100.000～K0+110.000" in text and "0.7m³" in text
    assert error.diagnostics[1]["asset_id"]=="GLOBAL" and "全线" in error.diagnostics[1]["message"]
    restore_workbench_error(error,assets)
    assert error.diagnostics==first and str(error)==text and history==before
    assert restore_workbench_diagnostics(first,assets)==first
    error.diagnostics[0]["difference_m3"]=999.
    assert history==before and error.backend_diagnostics==before["checks"]


def test_true_algorithm_unsupported_keeps_type_code_and_true_location_not_missing_data():
    raw={"asset_id":"same-id","station":3.,"side":"right","plan_curvature":.1}
    error=UnsupportedPipeGeometry("算法尚不支持水平圆弧与真实竖向圆弧耦合",diagnostics=[raw])
    restore_workbench_error(error,prepared())
    assert type(error) is UnsupportedPipeGeometry and error.code=="unsupported_coupled_pipe_curve"
    assert error.diagnostics[0]["station"]==103.
    assert "算法尚不支持" in str(error) and "K0+103.000" in str(error) and "缺少" not in str(error)
    assert error.backend_diagnostics==[raw]


def test_support_after_record_restoration_is_already_source_and_never_subtracted_again():
    raw={"asset_id":"same-id","station":105.,"side":"left","code":"support_above_ground",
         "message":"实际支承底高于原地面"}
    error=SupportValidationError("支承核查未通过",[raw])
    restore_workbench_error(error,prepared(),coordinate_basis="source")
    assert type(error) is SupportValidationError and error.code=="unsupported_buried_restore"
    assert error.diagnostics[0]["station"]==105. and error.backend_diagnostics==[raw]
    assert error.backend_station_basis=="source" and "K0+105.000" in str(error) and "K205" not in str(error)


def test_query_context_can_locate_unstructured_error_without_fabricating_backend_diagnostics():
    error=ValueError("施工坡脚未与原地面相交");original_args=error.args
    restore_workbench_error(error,prepared(),asset_id="same-id",station=4.,side="right")
    assert type(error) is ValueError and not hasattr(error,"code")
    assert error.backend_diagnostics is None and error.backend_args==original_args
    assert error.diagnostics[0]["backend_diagnostic"] is None
    assert error.diagnostics[0]["station"]==104. and "桩后侧" in str(error)
    assert "未与原地面相交" in str(error)


def test_unknown_or_ambiguous_identity_is_explicitly_unresolved_instead_of_guessing_route():
    assets=prepared(True)
    assets[0]["asset_id"]="A::same-id"
    raw=[{"asset_id":"same-id","station":5.,"message":"未知材料冲突"},
         {"asset_id":"not-present","station":5.,"message":"未知资料"}]
    rows=restore_workbench_diagnostics(raw,assets)
    assert rows[0]["coordinate_restoration_issue"]=="ambiguous_asset_identity"
    assert rows[1]["coordinate_restoration_issue"]=="unknown_asset_identity"
    assert all(r["station"]==5. and r["station_basis"]=="internal_unresolved" for r in rows)
    assert all("桩号 0+005.000（待核对前缀）" in r["message"] and "route_id" not in r for r in rows)
    assert [r["backend_diagnostic"] for r in rows]==raw


def test_other_interval_fields_restore_with_other_offset_without_touching_numerical_role_data():
    row={"asset_id":"same-id","station_start":1.,"mid_station":2.,"station_end":3.,
         "other_asset_id":"B::same-id","other_station_start":12.,"other_mid_station":13.,"other_station_end":14.,
         "allowed_m3":.1,"difference_m3":.2,"role":"concrete","passed":False}
    restored=restore_workbench_diagnostics([row],prepared(True))[0]
    assert [restored[k] for k in ("station_start","mid_station","station_end")]==[101.,102.,103.]
    assert [restored[k] for k in ("other_station_start","other_mid_station","other_station_end")]==[202.,203.,204.]
    assert restored["allowed_m3"]==.1 and restored["difference_m3"]==.2 and not restored["passed"]
    assert restored["backend_diagnostic"]==row


def test_cause_traceback_and_extra_failure_attributes_survive_same_exception_restoration():
    try:
        try:raise ValueError("原始剖切失败")
        except ValueError as cause:
            error=NetworkSectionCalculationError("对象 K5.000: 原始剖切失败",diagnostics=[{"asset_id":"same-id","station":5.}])
            error.import_report={"original_points":123};raise error from cause
    except NetworkSectionCalculationError as caught:
        trace=caught.__traceback__;cause=caught.__cause__
        restored=restore_workbench_error(caught,prepared())
        assert restored is caught and restored.__traceback__ is trace and restored.__cause__ is cause
        assert restored.import_report=={"original_points":123} and restored.diagnostics[0]["station"]==105.


def test_invalid_coordinate_mode_is_rejected_without_guessing_a_shift():
    with pytest.raises(ValueError,match="coordinate_basis"):
        restore_workbench_diagnostics([{"asset_id":"same-id","station":5.}],prepared(),coordinate_basis="unknown")


@pytest.mark.parametrize("two",[False,True])
def test_public_calculate_failure_restores_prepared_route_locations_and_preserves_backend_evidence(monkeypatch,two):
    from 土石方计算.services import workbench_calculator as public
    tin,inputs=project(two)
    raw={"asset_id":"B::same-id" if two else "same-id","station":15. if two else 5.,"side":"left",
         "material":"concrete","other_material":"bedding","overlap_area":.00000613}
    if two:raw.update(other_asset_id="same-id",other_station=5.,other_side="right")
    error=NetworkSectionCalculationError("后台材料冲突",code="material_conflict",diagnostics=[raw])
    def fail(*_a,**_k):raise error
    monkeypatch.setattr(public,"calculate_network_request",fail)
    monkeypatch.setattr(public,"calculate_network_sections",fail)
    with pytest.raises(NetworkSectionCalculationError) as failure:public.calculate_workbench(tin,inputs)
    assert failure.value is error and error.code=="material_conflict"
    assert error.diagnostics[0]["station"]==(205. if two else 105.)
    if two:assert error.diagnostics[0]["other_station"]==105.
    assert error.backend_diagnostics==[raw] and raw["station"]==(15. if two else 5.)


def test_public_query_actual_coupled_curve_error_has_source100_chainage_and_preserves_algorithm_code():
    from 土石方计算.services import workbench_calculator as public
    tin,inputs=project();network=inputs["networks"][0];a=network["assets"][0]
    network["alignment"]=NetworkAlignment([{"kind":"arc","station_start":100.,"station_end":110.,"length":10.,
        "start_xy":[10.,0.],"end_xy":[10*math.cos(1.),10*math.sin(1.)],"center_xy":[0.,0.],
        "radius":10.,"start_angle":0.,"sweep_angle":1.}],[],start_station=100.)
    a["design_profile"]={"reference":"pipe_axis","elements":[{"kind":"arc","station_start":100.,
        "station_end":110.,"center_station":105.,"center_elevation":28.,"radius":20.,"branch":-1}]}
    before=deepcopy(a)
    with pytest.raises(NetworkSectionCalculationError) as failure:
        public.query_workbench_section(tin,inputs,"same-id",103.,side="left")
    error=failure.value
    assert error.code=="unsupported_coupled_pipe_curve" and "算法尚不支持" in str(error)
    assert error.diagnostics[0]["station"]==103. and error.diagnostics[0]["side"]=="left"
    assert error.backend_diagnostics[0]["station"]==3. and "K0+103.000" in str(error)
    assert a==before


def test_public_query_support_failure_after_source_record_does_not_shift_twice(monkeypatch):
    from 土石方计算.services import workbench_calculator as public,support_validation
    tin,inputs=project();seen=[]
    def fail(asset,record):
        seen.append(record["station"])
        raise SupportValidationError("真实支承未通过",[{"asset_id":record["asset_id"],"station":record["station"],
            "side":record["side"],"message":"支承底高于原地面"}])
    monkeypatch.setattr(support_validation,"require_section_support",fail)
    with pytest.raises(SupportValidationError) as failure:public.query_workbench_section(tin,inputs,"same-id",105.)
    error=failure.value
    assert seen==[105.] and error.diagnostics[0]["station"]==105.
    assert error.backend_diagnostics[0]["station"]==105. and error.backend_station_basis=="source"


def test_public_calculate_support_failure_after_source_rows_does_not_shift_twice(monkeypatch):
    from 土石方计算.services import workbench_calculator as public,support_validation
    tin,inputs=project()
    seen=[]
    def fail(assets,records,**kw):
        record = next(row for row in records if row["station"] == 105.)
        seen.append(record["station"])
        raise SupportValidationError("真实支承未通过",[{"asset_id":record["asset_id"],"station":record["station"],
            "side":record["side"],"message":"支承底高于原地面"}])
    monkeypatch.setattr(support_validation,"require_workbench_support",fail)
    with pytest.raises(SupportValidationError) as failure:public.calculate_workbench(tin,inputs,accuracy={"profile_step":5.})
    error=failure.value
    assert seen==[105.] and error.diagnostics[0]["station"]==105.
    assert error.backend_diagnostics[0]["station"]==105. and error.backend_station_basis=="source"


def test_public_not_converged_restores_real_interval_without_mutating_failed_result_history(monkeypatch):
    from 土石方计算.services import workbench_calculator as public
    from 土石方计算.services.network_section_calculator import NetworkSectionCalculationResult
    tin,inputs=project()
    checks=[{"asset_id":"same-id","station_start":1.,"station_end":9.,"scope":"interval",
        "role":"concrete","difference_m3":.2,"allowed_m3":.1,"passed":False}]
    result=NetworkSectionCalculationResult({},[],[],[],[{"checks":checks}],{"converged":False})
    before=deepcopy(result.convergence_history)
    monkeypatch.setattr(public,"calculate_network_request",lambda *_a,**_kw:(result,None))
    with pytest.raises(NetworkSectionCalculationError) as failure:public.calculate_workbench(tin,inputs)
    error=failure.value
    assert error.code=="not_converged"
    assert (error.diagnostics[0]["station_start"],error.diagnostics[0]["station_end"])==(101.,109.)
    assert result.convergence_history==before and error.backend_diagnostics==checks
    assert "K0+101.000～K0+109.000" in str(error)
