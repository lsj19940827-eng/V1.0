"""Compare complete-drawing and GCD/JQX/SQX-only terrain import evidence.

Run both inputs with ``tools/benchmark_terrain_import.py`` first, then::

    python tools/compare_terrain_layer_benchmarks.py --full full/terrain_import_benchmark.json \
        --subset subset/terrain_import_benchmark.json --output comparison.json

This read-only verifier deliberately permits different input paths and hashes.
It does not call the same-source optimization-baseline comparator. Drawing
preparation is outside the recorded import time. Cache readback verification is
also outside import time, exactly as in the benchmark tool.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.benchmark_terrain_import import _arrays, _compare, _json_sha256, _sha256


_REQUIRED_ARTIFACTS = {"cache", "clean_dxf", "measured_points_csv", "source_records", "clean_report"}
_REQUIRED_REPORTS = {
    "quality_report", "clean_drawing_quality_report", "boundary_report", "conflicts",
    "conflict_resolutions", "conflict_rule", "conflict_policy", "contour_crossing_policy",
    "contour_crossing_resolutions", "duplicate_point_policy", "duplicate_point_resolutions",
    "duplicate_point_excluded_count", "automatic_constraint_releases",
    "explicit_constraint_releases", "user_excluded_entities", "requires_confirmation",
    "source_snapshot_sha256",
}
_REQUIRED_CLEAN = {
    "retained_xyz_sha256", "sources_sha256", "points_sha256", "point_count", "contour_count",
    "vertex_count", "layers", "coordinates", "source_unchanged",
}
# These differences describe input packaging, removed non-terrain entities or
# output locations. They are listed individually in the result, not discarded.
_EXPECTED_REPORT_DIFFERENCES = {
    "reader": "Input format may select a different reader; see timing conditions.",
    "source_layer_types": "The subset intentionally removes non-terrain layers and entities.",
    "candidate_layer_types": "Non-terrain candidate entities are absent from the subset.",
    "ignored_label_count": "Labels on removed non-terrain layers are absent.",
    "ignored_entity_count": "Removed non-terrain entities no longer need to be ignored.",
    "dwg_conversion": "Each source has its own conversion hashes, profile path and format conditions.",
    "path": "The subset is a separate saved drawing; originals are preserved.",
    "source_path": "The subset is a separate saved drawing; originals are preserved.",
    "source_sha256": "Different source bytes are expected after saving a layer subset.",
    "source_file_sha256": "Different source bytes are expected after saving a layer subset.",
    "sourcefile_sha256": "Different source bytes are expected after saving a layer subset.",
    "terrain_options": "Only clean_output_dir may differ; options are checked separately.",
    "clean_terrain": "Output paths, clean DXF metadata and clean-report hashes may differ; retained sources are checked separately.",
    "cache_path": "Each run saves its own workbench cache.",
    "cache_sha256": "Cache bytes include input and output provenance; terrain arrays are compared exactly.",
    "terrain_sha256": "Terrain signature may include input provenance; arrays and source identities are compared exactly.",
}
_EXPECTED_CLEAN_DIFFERENCES = {
    "output_dir", "source_path", "source_sha256", "dxf_path", "dxf_sha256", "points_path",
    "points_csv_path", "sources_path", "report_path", "report_sha256",
}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _read_json(path):
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    _require(isinstance(value, dict), f"Expected JSON object: {path}")
    return value


def _verify_file(path_value, expected, label, expected_bytes=None):
    _require(bool(path_value), f"Missing file path: {label}")
    path = Path(path_value).resolve()
    _require(path.is_file(), f"Missing file: {label}: {path}")
    _require(isinstance(expected, str) and len(expected) == 64, f"Missing SHA256: {label}")
    actual = _sha256(path)
    _require(actual == expected, f"SHA256 mismatch: {label}: {path}")
    size = path.stat().st_size
    if expected_bytes is not None:
        _require(size == expected_bytes, f"Byte count mismatch: {label}: {path}")
    return {"path": str(path), "bytes": size, "sha256": actual, "hash_verified": True}


def _verify_record(path, label):
    record = _read_json(path)
    _require(record.get("status") == "passed", f"{label} benchmark did not pass")
    _require(record.get("profile_enabled") is False and not record.get("profile"),
             f"{label} benchmark used a profiler or lacks an explicit false profile_enabled")
    _require(record.get("readback", {}).get("all_equal") is True, f"{label} benchmark readback did not pass")
    source = record.get("source", {})
    _require(source.get("unchanged") is True and source.get("sha256_before") == source.get("sha256_after"),
             f"{label} source changed during the benchmark")
    verified_source = _verify_file(source.get("path"), source.get("sha256_before"),
                                   f"{label} source", source.get("bytes"))
    artifacts = record.get("artifacts", {})
    _require(_REQUIRED_ARTIFACTS <= artifacts.keys(), f"{label} missing artifacts: {_REQUIRED_ARTIFACTS - artifacts.keys()}")
    verified_artifacts = {}
    for name, value in artifacts.items():
        _require(value.get("hash_verified") is True and value.get("sha256") == value.get("expected_sha256"),
                 f"{label} artifact was not verified by its benchmark: {name}")
        verified_artifacts[name] = _verify_file(value.get("path"), value.get("sha256"),
                                               f"{label} artifact {name}", value.get("bytes"))
    report = record.get("import_report", {})
    _require(report.get("source_sha256") == verified_source["sha256"], f"{label} import source SHA256 disagrees")
    _require(report.get("source_unchanged") is True, f"{label} import report does not preserve source")
    for key in ("quality_report", "boundary_report"):
        _require(isinstance(report.get(key), dict) and bool(report[key]), f"{label} lacks {key}")
    if Path(verified_source["path"]).suffix.lower() == ".dwg":
        conversion = report.get("dwg_conversion", {})
        _require(conversion.get("passed") is True and conversion.get("source_unchanged") is True,
                 f"{label} DWG conversion did not preserve its source")
        _require(conversion.get("source_sha256") == verified_source["sha256"],
                 f"{label} DWG conversion source SHA256 disagrees")
        _require(isinstance(conversion.get("conversion_cache_hit"), bool)
                 and record.get("dwg_conversion_cache_hit") == conversion["conversion_cache_hit"],
                 f"{label} DWG conversion cache state is missing or inconsistent")
    _require(report.get("cache_sha256") == verified_artifacts["cache"]["sha256"], f"{label} cache SHA256 disagrees")
    _require(Path(report.get("cache_path", "")).resolve() == Path(verified_artifacts["cache"]["path"]),
             f"{label} cache path disagrees")
    clean = report.get("clean_terrain", {})
    for artifact, key in (("clean_dxf", "dxf_sha256"), ("measured_points_csv", "points_sha256"),
                          ("source_records", "sources_sha256"), ("clean_report", "report_sha256")):
        _require(clean.get(key) == verified_artifacts[artifact]["sha256"], f"{label} clean receipt disagrees: {key}")
    _require(clean.get("source_sha256") == verified_source["sha256"], f"{label} clean receipt source disagrees")
    _require(clean.get("source_unchanged") is True, f"{label} clean receipt does not preserve source")
    _require(bool(report.get("source_snapshot_sha256")), f"{label} lacks source snapshot SHA256")
    _require(bool(clean.get("retained_xyz_sha256")), f"{label} lacks retained XYZ SHA256")
    production = record.get("production_sources", {})
    _require(bool(production), f"{label} lacks production-source fingerprints")
    verified_production = {}
    for name, value in production.items():
        _require(value.get("unchanged_during_run") is True
                 and value.get("sha256_before") == value.get("sha256_after"),
                 f"{label} production source changed during the benchmark: {name}")
        verified_production[name] = _verify_file(value.get("path"), value.get("sha256_before"),
                                                f"{label} production source {name}")
    benchmark_script = ROOT / "tools" / "benchmark_terrain_import.py"
    verified_script = _verify_file(benchmark_script, record.get("benchmark_script_sha256"), f"{label} benchmark script")
    seconds = record.get("usable_seconds")
    _require(isinstance(seconds, (int, float)) and math.isfinite(seconds) and seconds > 0,
             f"{label} invalid usable_seconds")
    stages = record.get("stages")
    _require(isinstance(stages, list) and bool(stages), f"{label} lacks stage timings")
    for row in stages:
        _require(row.get("status") == "passed" and isinstance(row.get("seconds"), (int, float))
                 and math.isfinite(row["seconds"]) and row["seconds"] >= 0,
                 f"{label} invalid or failed stage: {row.get('stage')}")
    return record, {"benchmark": {"path": str(path), "sha256": _sha256(path), "status_passed": True,
                                   "profiler_disabled": True},
                    "source": verified_source, "artifacts": verified_artifacts,
                    "production_sources": verified_production, "benchmark_script": verified_script}


def _comparison(first, last, keys):
    return {key: {"equal": (key in first) == (key in last) and first.get(key) == last.get(key),
                   "present_full": key in first, "present_subset": key in last,
                   "full_sha256": _json_sha256(first.get(key)),
                   "subset_sha256": _json_sha256(last.get(key))}
            for key in sorted(keys)}


def _delta(full, subset):
    if full is None or subset is None:
        return {"full": full, "subset": subset, "reduction": None, "reduction_percent": None}
    return {"full": full, "subset": subset, "reduction": full - subset,
            "reduction_percent": (full - subset) / full * 100 if full else None}


def _stage_summary(record):
    result = {}
    for row in record["stages"]:
        entry = result.setdefault(row["stage"], {"calls": 0, "inclusive_seconds": 0.0, "depths": set()})
        entry["calls"] += 1
        entry["inclusive_seconds"] += row["seconds"]
        entry["depths"].add(row.get("depth"))
    for entry in result.values():
        entry["depths"] = sorted(entry["depths"], key=lambda value: -1 if value is None else value)
    return result


def _count_summary(record):
    report = record["import_report"]
    clean, quality = report.get("clean_terrain", {}), report.get("quality_report", {})
    layer_types = report.get("source_layer_types", {})
    return {"source_bytes": record["source"]["bytes"],
            "raw_entity_count_from_source_layer_types": sum(layer_types.values()) if layer_types else None,
            "raw_entities_by_layer_and_type": layer_types,
            "recognized_entity_count": report.get("recognized_entity_count"),
            "ignored_entity_count": report.get("ignored_entity_count"),
            "ignored_label_count": report.get("ignored_label_count"),
            "point_entity_count": report.get("point_entity_count"),
            "contour_entity_count": report.get("contour_entity_count"),
            "clean_counts": {key: clean.get(key) for key in ("point_count", "contour_count", "vertex_count")},
            "quality_counts": {key: value for key, value in quality.items() if key.endswith("_count")},
            "mesh_counts": record.get("mesh", {})}


def compare(full_path, subset_path):
    full, full_verified = _verify_record(full_path, "full")
    subset, subset_verified = _verify_record(subset_path, "subset")
    full_report, subset_report = full["import_report"], subset["import_report"]
    full_options = {key: value for key, value in full["terrain_options"].items() if key != "clean_output_dir"}
    subset_options = {key: value for key, value in subset["terrain_options"].items() if key != "clean_output_dir"}
    settings_equal = full_options == subset_options and full.get("terrain_mode") == subset.get("terrain_mode")
    production_equal = ({key: value["sha256"] for key, value in full_verified["production_sources"].items()}
                        == {key: value["sha256"] for key, value in subset_verified["production_sources"].items()})
    benchmark_script_equal = full.get("benchmark_script_sha256") == subset.get("benchmark_script_sha256")
    full_format = Path(full["source"]["path"]).suffix.lower()
    subset_format = Path(subset["source"]["path"]).suffix.lower()
    cache_full, cache_subset = full.get("dwg_conversion_cache_hit"), subset.get("dwg_conversion_cache_hit")
    cache_known = ((full_format != ".dwg" or isinstance(cache_full, bool))
                   and (subset_format != ".dwg" or isinstance(cache_subset, bool)))
    timing_conditions = {
        "profile_disabled_for_both": True,
        "full_input_format": full_format, "subset_input_format": subset_format,
        "same_input_format": full_format == subset_format,
        "full_conversion_cache_hit": cache_full, "subset_conversion_cache_hit": cache_subset,
        "conversion_cache_state_recorded_when_applicable": cache_known,
        "same_conversion_cache_hit": cache_known and cache_full == cache_subset,
        "same_production_source_hashes": production_equal,
        "same_benchmark_script_hash": benchmark_script_equal,
        "same_runtime": full.get("runtime") == subset.get("runtime"),
        "same_settings_ignoring_clean_output_dir": settings_equal,
        "same_time_exclusions": full.get("usable_time_excludes") == subset.get("usable_time_excludes"),
    }
    timing_conditions["suitable_for_layer_only_speed_claim"] = all(
        timing_conditions[key] for key in ("profile_disabled_for_both", "same_input_format",
        "same_conversion_cache_hit", "same_production_source_hashes", "same_benchmark_script_hash",
        "same_runtime", "same_settings_ignoring_clean_output_dir", "same_time_exclusions"))

    # Only the production loader opens the saved cache; this is not a rebuild or
    # comparison of benchmark JSON claims alone.
    from 土石方计算.io.independent_terrain import load_terrain
    full_tin = load_terrain(Path(full_verified["artifacts"]["cache"]["path"]))
    subset_tin = load_terrain(Path(subset_verified["artifacts"]["cache"]["path"]))
    exact = _compare(full_tin, subset_tin)
    # Store only metadata here, releasing temporary concatenated contour and
    # constraint arrays before making the next large set.
    first_specs = {name: (value.shape, value.dtype) for name, value in _arrays(full_tin).items()}
    last_specs = {name: (value.shape, value.dtype) for name, value in _arrays(subset_tin).items()}
    for name, (shape, dtype) in first_specs.items():
        row = exact["arrays"][name]
        row["subset_shape"] = list(last_specs[name][0])
        row["subset_dtype"] = str(last_specs[name][1])
        row["dtype_equal"] = dtype == last_specs[name][1]
        row["shape_equal"] = shape == last_specs[name][0]
    exact["all_equal"] = exact["all_equal"] and all(
        row["dtype_equal"] and row["shape_equal"] for row in exact["arrays"].values())
    required_reports = set(_REQUIRED_REPORTS)
    for key in set(full_report) | set(subset_report):
        if any(word in key for word in ("quality", "boundary", "conflict", "duplicate", "constraint_release")):
            required_reports.add(key)
    reports = _comparison(full_report, subset_report, required_reports)
    clean_full, clean_subset = full_report["clean_terrain"], subset_report["clean_terrain"]
    clean_keys = _REQUIRED_CLEAN | ((set(clean_full) | set(clean_subset)) - _EXPECTED_CLEAN_DIFFERENCES)
    clean = _comparison(clean_full, clean_subset, clean_keys)
    remaining = (set(full_report) | set(subset_report)) - required_reports - _EXPECTED_REPORT_DIFFERENCES.keys()
    other_reports = _comparison(full_report, subset_report, remaining)
    expected = _comparison(full_report, subset_report, _EXPECTED_REPORT_DIFFERENCES)
    for key, value in expected.items():
        value["reason_difference_is_expected"] = _EXPECTED_REPORT_DIFFERENCES[key]
    expected_clean = _comparison(clean_full, clean_subset, _EXPECTED_CLEAN_DIFFERENCES)
    # The saved cache must still contain the same semantic reports captured by
    # its benchmark. Loading can add cache_path/sha, which are not semantic keys.
    saved_reports = {
        "full": _comparison(full_report, getattr(full_tin, "import_report", {}), required_reports),
        "subset": _comparison(subset_report, getattr(subset_tin, "import_report", {}), required_reports),
    }
    saved_clean = {
        "full": _comparison(clean_full, getattr(full_tin, "import_report", {}).get("clean_terrain", {}), clean_keys),
        "subset": _comparison(clean_subset, getattr(subset_tin, "import_report", {}).get("clean_terrain", {}), clean_keys),
    }
    all_equal = (exact["all_equal"] and settings_equal and production_equal and benchmark_script_equal
                 and all(row["equal"] for group in (reports, clean, other_reports,
                     *saved_reports.values(), *saved_clean.values()) for row in group.values()))
    stages_full, stages_subset = _stage_summary(full), _stage_summary(subset)
    stages = {name: {"seconds": _delta(stages_full.get(name, {}).get("inclusive_seconds"),
                                       stages_subset.get(name, {}).get("inclusive_seconds")),
                     "full": stages_full.get(name), "subset": stages_subset.get(name)}
              for name in sorted(set(stages_full) | set(stages_subset))}
    counts_full, counts_subset = _count_summary(full), _count_summary(subset)
    return {"status": "passed" if all_equal else "failed_equivalence", "verification": {"full": full_verified, "subset": subset_verified},
            "test_conditions": timing_conditions,
            "source_difference": {"source_paths_equal": full_verified["source"]["path"] == subset_verified["source"]["path"],
                                  "source_sha256_equal": full_verified["source"]["sha256"] == subset_verified["source"]["sha256"],
                                  "different_paths_and_hashes_are_expected": True},
            "terrain_equivalence": {"all_equal": all_equal, "arrays_and_source_identities": exact,
                                    "required_reports": reports, "clean_sources": clean,
                                    "other_semantic_reports": other_reports,
                                    "saved_cache_reports_match_benchmarks": saved_reports,
                                    "saved_cache_clean_sources_match_benchmarks": saved_clean},
            "expected_provenance_and_noise_differences": expected,
            "expected_clean_output_differences": expected_clean,
            "performance": {"usable_seconds": _delta(full["usable_seconds"], subset["usable_seconds"]),
                            "stages": stages, "source_bytes": _delta(counts_full["source_bytes"], counts_subset["source_bytes"]),
                            "raw_entity_count": _delta(counts_full["raw_entity_count_from_source_layer_types"],
                                                       counts_subset["raw_entity_count_from_source_layer_types"])},
            "counts": {"full": counts_full, "subset": counts_subset},
            "timing_scope": {"start": "Production import starts with an already running application's dependencies imported.",
                             "end": "Terrain preprocessing and usable workbench cache save complete.",
                             "excluded": ["Preparing/saving the GCD/JQX/SQX-only drawing", "Python/module startup",
                                          "Post-save cache readback and comparison verification"],
                             "stage_warning": "Stage timings are nested/inclusive; do not sum them.",
                             "interpretation": "Different formats or conversion-cache states confound a layer-only speed claim. Single runs also include normal machine timing variation."}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--full", type=Path, required=True, help="Complete-drawing benchmark JSON")
    parser.add_argument("--subset", type=Path, required=True, help="GCD/JQX/SQX-only benchmark JSON")
    parser.add_argument("--output", type=Path, required=True, help="New comparison report JSON; never overwrite")
    args = parser.parse_args(argv)
    output = args.output.resolve()
    if output.exists():
        parser.error("Comparison report already exists; choose a new --output")
    result = {"schema_version": "1.0", "compared_utc": datetime.now(timezone.utc).isoformat(),
              "comparison_script": {"path": str(Path(__file__).resolve()), "sha256": _sha256(__file__)}}
    try:
        result.update(compare(args.full.resolve(), args.subset.resolve()))
    except Exception as error:
        result.update(status="failed_verification", error=str(error), traceback=traceback.format_exc())
    output.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation preserves any prior evidence even if a concurrent tool
    # happened to create the same report after the initial existence check.
    with output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
    print(json.dumps({"status": result["status"], "report": str(output),
                      "error": result.get("error"), "performance": result.get("performance", {}).get("usable_seconds"),
                      "suitable_for_layer_only_speed_claim": result.get("test_conditions", {}).get("suitable_for_layer_only_speed_claim")},
                     ensure_ascii=False), flush=True)
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
