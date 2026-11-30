"""Saved READY labels cannot publish a pipe with undefined axis transitions."""
from copy import deepcopy
import json

import pytest

from 土石方计算.io.section_exporter import export_section_result
from 土石方计算.services.design_profiles import normalize_design_profile
from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench
from test_section_workbench_geometry import asset, network, terrain


def pipe_asset(reference="common_outer_bottom", *, multi=True):
    a = asset("circular_siphon")
    a["section"] = {"pipe_spacing": .5, "pipes": [
        {"inner_diameter": 1., "outer_diameter": 1.2,
         "wall_thickness": .1, "material": "steel"}]}
    if multi:
        a["section"]["pipes"].append(
            {"inner_diameter": 2., "outer_diameter": 2.4,
             "wall_thickness": .2, "material": "concrete"})
    a["design_profile"] = normalize_design_profile([
        {"station": 0., "elevation": 2.},
        {"station": 5., "elevation": 2.},
        {"station": 10., "elevation": 7.}], reference=reference)
    a.pop("profile_points")
    return a


@pytest.fixture
def saved_pipe():
    route = network(pipe_asset("pipe_axis", multi=False))
    route["network_id"] = "N"
    _, payload = calculate_checked_workbench(terrain(), {"networks": [route]})
    return json.loads(json.dumps(payload))


@pytest.mark.parametrize("reference", ["common_outer_bottom", "pipe_axis"])
def test_ready_and_current_algorithm_do_not_hide_a_derived_multi_pipe_jump(tmp_path, reference, saved_pipe):
    payload = saved_pipe
    payload["inputs"]["workbench"]["networks"][0]["assets"][0] = pipe_asset(reference)
    original = deepcopy(payload)
    target = tmp_path / "保留的工程量.json"
    target.write_bytes(b"previous-deliverable")
    with pytest.raises(ValueError, match="管轴.*跳变|管轴.*过渡|管轴.*连接"):
        export_section_result(payload, target)
    assert target.read_bytes() == b"previous-deliverable"
    assert not target.with_suffix(".json.audit.json").exists()
    assert payload == original


def test_imported_first_axis_single_pipe_remains_continuous_and_exports(tmp_path, saved_pipe):
    payload = saved_pipe
    target = tmp_path / "实际首管轴线.json"
    export_section_result(payload, target)
    assert json.loads(target.read_text(encoding="utf8")) == payload
    assert json.loads(target.with_suffix(".json.audit.json").read_text(encoding="utf8"))["saved_reopened"]


@pytest.mark.parametrize("excluded", ["exposed", "disabled", "tunnel", "pit"])
def test_unmeasured_read_only_asset_does_not_block_other_export_ranges(tmp_path, excluded, saved_pipe):
    payload = saved_pipe
    a = pipe_asset()
    a["asset_id"] = "read-only"
    payload["inputs"]["workbench"]["networks"][0]["assets"].append(a)
    if excluded == "exposed":
        a["construction"]["installation_mode"] = "exposed"
    elif excluded == "disabled":
        a["enabled"] = False
    else:
        a["section_type"] = "arch_tunnel" if excluded == "tunnel" else "box_foundation"
    target = tmp_path / (excluded + ".json")
    export_section_result(payload, target)
    assert json.loads(target.read_text(encoding="utf8")) == payload
