"""Independent arithmetic and source-elevation checks on completed workflows."""
from __future__ import annotations
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def verify(directory):
    from shapely.geometry import shape
    from 土石方计算.services.design_profiles import evaluate_profile, profile_spatial_length
    from 土石方计算.services.quantity_workflow import read_quantity_profile, prepare_quantity_inputs
    result = json.loads((directory/"计算结果.json").read_text(encoding="utf8"))
    inputs = result["inputs"]["workbench"]
    sections = {s["section_id"]: s for s in result["sections"]}
    assert len(sections) == len(result["sections"])
    report = {"directory": str(directory.resolve()), "sources": [], "volume_checks": {},
              "section_geometry_count": 0, "axis_check_count": 0, "trenchless_checks": []}
    for source in inputs["input_files"]:
        actual = hashlib.sha256(Path(source["path"]).read_bytes()).hexdigest()
        assert actual == source["sha256"], source["path"]
        report["sources"].append({"path": source["path"], "sha256": actual, "unchanged": True})
    assert result["allocation_policy"] == "independent_sections_no_overlap_deduction"
    assert result["validation"]["overlap_deduction_applied"] is False
    max_area_difference = 0.
    for section in sections.values():
        for role in section["roles"].values():
            if role.get("geometry"):
                measured = shape(role["geometry"]).area
                difference = abs(measured-role["area"])
                assert difference <= 1e-7
                max_area_difference = max(max_area_difference, difference)
                report["section_geometry_count"] += 1
    report["maximum_polygon_area_difference_m2"] = max_area_difference
    for role in ("excavation", "backfill", "embankment", "bedding", "concrete"):
        key = role+"_volume"
        rederived = 0.
        for segment in result["segments"]:
            start = sections[segment["start_section_id"]]["roles"][role]["weighted_area"]
            end = sections[segment["end_section_id"]]["roles"][role]["weighted_area"]
            quantity = (start+end)/2*segment["length"]
            assert math.isclose(quantity, segment[key], rel_tol=1e-10, abs_tol=1e-7)
            rederived += quantity
        assert math.isclose(rederived, result["quantities"][key], rel_tol=1e-10, abs_tol=1e-6)
        asset_total = sum(a[key] for a in result["assets"])
        assert math.isclose(asset_total, rederived, rel_tol=1e-10, abs_tol=1e-6)
        report["volume_checks"][key] = {"independent_endpoint_integration": rederived,
            "result": result["quantities"][key], "asset_sum": asset_total, "passed": True}
    supplied = inputs.get("supplied_profile") or {}
    axis_sources = {}
    for network in inputs["networks"]:
        for asset in network["assets"]:
            source = asset.get("profile_source_file")
            if not source and asset.get("axis_source") == "supplied_profile_dxf":
                source = supplied
            if not source or not source.get("path"):
                continue
            raw, identity = read_quantity_profile(source["path"], reference=source.get("reference", "pipe_axis"))
            assert identity["sha256"] == source["sha256"]
            offset = source["station_offset_m"]
            scale = source.get("coordinate_scale_to_m", 1.)
            source_report = axis_sources.setdefault(source["path"], {"path": source["path"],
                "sha256": source["sha256"], "station_offset_m": offset, "checks": 0,
                "maximum_elevation_difference_m": 0., "asset_names": []})
            source_report["asset_names"].append(asset.get("name"))
            for section in result["sections"]:
                if section.get("original_asset_id", section["asset_id"]) != asset["asset_id"]:
                    continue
                local = (section["station"]-offset)/scale
                # File decimal endpoint rounding is below one millimetre.
                local = min(raw["station_end"], max(raw["station_start"], local))
                expected = evaluate_profile(raw, local)[0]*scale
                actual = evaluate_profile(asset["design_profile"], section["station"])[0]
                assert abs(actual-expected) < .001
                report["axis_check_count"] += 1
                source_report["checks"] += 1
                source_report["maximum_elevation_difference_m"] = max(
                    source_report["maximum_elevation_difference_m"], abs(actual-expected))
    report["axis_sources"] = list(axis_sources.values())
    for row in result["trenchless_excavation_rows"]:
        expected = math.pi*(row["pipe_diameter_m"]+.4)**2/4*row["length_m"]
        assert math.isclose(expected, row["trenchless_excavation_volume"], rel_tol=1e-12)
        assert row["length_basis"] == "design_profile_spatial"
        report["trenchless_checks"].append({"name": row["name"], "length_m": row["length_m"],
            "bore_diameter_m": row["bore_diameter_m"], "volume_m3": expected, "passed": True})
    fresh_project = json.loads((directory/"水面线计算工程.qxproj").read_text(encoding="utf8"))
    additional = [{"asset_name": p["asset_name"], "path": p["source"]["path"],
                   "profile_units": p["mapping"].get("source_units", "m"),
                   "profile_reference": p["source"].get("reference", "pipe_axis")}
                  for p in inputs.get("additional_profiles", [])]
    fresh = prepare_quantity_inputs(fresh_project, options=inputs["workflow_parameters"],
        profile_path=supplied["path"], additional_profiles=additional)
    old_axes = {a["asset_id"]: a["design_profile"] for n in inputs["networks"] for a in n["assets"]
                if a.get("axis_source") == "supplied_profile_dxf" or a.get("profile_source_file")}
    for n in fresh["networks"]:
        for a in n["assets"]:
            if a["asset_id"] in old_axes:
                assert a["design_profile"] == old_axes[a["asset_id"]]
    report.update(common_import_helper_geometry_exact=True, status="PASSED",
        section_count=len(sections), segment_count=len(result["segments"]),
        input_hash=result["input_hash"], overlap_policy="independent_sections")
    return report


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("output", type=Path)
    args = parser.parse_args(); sys.stdout.reconfigure(encoding="utf8")
    reports = [verify(p.parent) for p in args.output.glob("*/计算结果.json")]
    target = args.output/"独立数量及来源核验.json"
    target.write_text(json.dumps({"status": "PASSED", "cases": reports}, ensure_ascii=False, indent=2), encoding="utf8")
    print(target.resolve())
    for row in reports:
        print(row["directory"], row["status"], row["axis_check_count"], row["section_geometry_count"])

if __name__ == "__main__":
    main()
