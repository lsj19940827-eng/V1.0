"""独立验收必须拒绝被宽容差或分项抵消掩盖的施工量错误。"""
from copy import deepcopy
import json

from tools.run_rhino8_native_acceptance import verify_quantity_contract


def fixture(directory):
    totals = {"cut_volume": 3430.078280994108, "backfill_volume": 3140.4381133788556,
              "embankment_volume": 0.0, "fill_volume": 3140.4381133788556}
    row = {**totals, **{"ref_" + key: value for key, value in totals.items()},
           "segment_id": "curve:0", "geometry_ids": ["cut", "backfill"],
           "validation_status": "PASS", "diagnostics": [],
           "reference_method": "independent_input_sections_scanline_membership_adaptive_gauss2"}
    result = {"totals": totals, "rows": [row], "validation": {
        "closed_solids": True, "nonnegative_volumes": True, "topology_valid": True,
        "section_check_passed": True, "overlap_resolved": True}}
    snapshot = {"settings": {"volume_absolute_tolerance": .001, "section_relative_tolerance": .005}}
    reference = {"expected_totals": deepcopy(totals),
                 "reference_kind": "independent_numerical_convergence_not_zero_error_analytic"}
    (directory / "draft_geometry_totals.json").write_text(json.dumps(totals), encoding="utf-8")
    return result, snapshot, reference


def test_independent_reference_accepts_matching_result(tmp_path):
    result, snapshot, reference = fixture(tmp_path)
    assert verify_quantity_contract(result, snapshot, reference, tmp_path)["passed"]


def test_missing_pipe_bedding_overlap_is_not_hidden_by_relative_tolerance(tmp_path):
    result, snapshot, reference = fixture(tmp_path)
    for key in ("backfill_volume", "fill_volume"):
        result["totals"][key] -= .14010280223758537
        result["rows"][0][key] = result["totals"][key]
        result["rows"][0]["ref_" + key] = result["totals"][key]
    (tmp_path / "draft_geometry_totals.json").write_text(json.dumps(result["totals"]), encoding="utf-8")
    report = verify_quantity_contract(result, snapshot, reference, tmp_path)
    assert not report["passed"]
    assert report["quantity_checks"]["backfill_volume"]["allowed_difference"] == .005
    assert "独立参考工程量不符：backfill_volume" in report["errors"]


def test_partition_stage_errors_cannot_cancel_in_total_fill(tmp_path):
    result, snapshot, reference = fixture(tmp_path)
    draft = deepcopy(result["totals"])
    draft["backfill_volume"] -= 1
    draft["embankment_volume"] += 1
    (tmp_path / "draft_geometry_totals.json").write_text(json.dumps(draft), encoding="utf-8")
    report = verify_quantity_contract(result, snapshot, reference, tmp_path)
    assert not report["passed"]
    assert "分区与全线实体不守恒：backfill_volume" in report["errors"]
    assert "分区与全线实体不守恒：embankment_volume" in report["errors"]


def test_final_solid_sections_do_not_count_as_independent_input_reference(tmp_path):
    result, snapshot, reference = fixture(tmp_path)
    result["rows"][0]["reference_method"] = "native_parallel_solid_sections_adaptive_gauss2"
    report = verify_quantity_contract(result, snapshot, reference, tmp_path)
    assert not report["passed"]
    assert any("缺少施工输入独立断面参考" in error for error in report["errors"])


def test_same_geometry_cannot_be_counted_twice(tmp_path):
    result, snapshot, reference = fixture(tmp_path)
    result["rows"][0]["geometry_ids"].append("backfill")
    report = verify_quantity_contract(result, snapshot, reference, tmp_path)
    assert not report["passed"]
    assert "同一成果几何被重复计入分区：backfill" in report["errors"]
