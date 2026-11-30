"""Unconverged material progress must not abort the next refinement."""
from copy import deepcopy

from 土石方计算.services.network_section_calculator import _convergence_progress_detail


def test_unconverged_dynamic_material_progress_has_name_and_safe_fallback():
    assets=[{"asset_id":"A","section":{"component_specs":[
        {"component_id":"mortar","name":"M10砂浆找平","unit":"m3"}]}}]
    failed=[{"asset_id":"A","role":"component__mortar","difference_m3":2.,
             "allowed_m3":.1,"station_start":10.,"station_end":20.,"passed":False}]
    original=deepcopy(failed)
    detail=_convergence_progress_detail(failed,assets)
    assert "M10砂浆找平" in detail and "K10.000～20.000" in detail
    assert "差2>0.1m³" in detail and "1项未达标" in detail
    assert failed==original
    assert "材料构件 mortar" in _convergence_progress_detail(failed,[])
    global_failed=[{**failed[0],"asset_id":"GLOBAL"}]
    assert "M10砂浆找平" in _convergence_progress_detail(global_failed,assets)
    assert _convergence_progress_detail([],assets)==""
