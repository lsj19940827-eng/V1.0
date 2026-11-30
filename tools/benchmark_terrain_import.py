"""Measure original survey import through the production workbench cache.

Examples (use the project Python environment)::

    python tools/benchmark_terrain_import.py --case mapeng --output outputs/terrain_before
    python tools/benchmark_terrain_import.py --source survey.dxf --output outputs/terrain_after
    python tools/benchmark_terrain_import.py --case luojisi --output outputs/terrain_profile --profile

The normal run uses only lightweight function timers. ``--profile`` adds
cProfile overhead and must be a separate diagnostic run, never a speed result.
Original files and existing workbench caches are preserved. Every run writes
its own clean drawing and directs the real workbench cache into its output.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import cProfile
from datetime import datetime, timezone
import functools
import hashlib
import inspect
import json
import os
from pathlib import Path
import platform
import pstats
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _emit(event, **values):
    print(json.dumps({"event": event, **values}, ensure_ascii=False, default=str), flush=True)


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


class Timings:
    def __init__(self):
        self.started = time.perf_counter()
        self.events = []
        self.depth = 0
        self.restores = []

    @contextmanager
    def stage(self, name):
        start = time.perf_counter()
        row = {"stage": name, "depth": self.depth,
               "started_after_seconds": start - self.started}
        self.events.append(row)
        self.depth += 1
        _emit("stage_started", **row)
        try:
            yield
        except BaseException as error:
            row["status"] = "failed"
            row["error"] = str(error)
            raise
        else:
            row["status"] = "passed"
        finally:
            row["seconds"] = time.perf_counter() - start
            self.depth -= 1
            _emit("stage_finished", **row)

    def wrap(self, owner, name, label=None):
        descriptor = inspect.getattr_static(owner, name, None)
        if descriptor is None:
            return
        original = (descriptor.__func__ if isinstance(descriptor, (staticmethod, classmethod))
                    else getattr(owner, name))

        @functools.wraps(original)
        def measured(*args, **kwargs):
            with self.stage(label or name):
                return original(*args, **kwargs)

        self.restores.append((owner, name, descriptor))
        if isinstance(descriptor, staticmethod):
            measured = staticmethod(measured)
        elif isinstance(descriptor, classmethod):
            measured = classmethod(measured)
        setattr(owner, name, measured)

    def restore(self):
        for owner, name, original in reversed(self.restores):
            setattr(owner, name, original)


class _NeverCancelled:
    is_cancelled = False

    def raise_if_cancelled(self):
        return None


def _arrays(tin):
    import numpy as np

    curves = [np.asarray(v, dtype=np.float64).reshape(-1, 3)
              for v in getattr(tin, "source_contours", [])]
    return {
        "points": np.asarray(tin.points),
        "triangles": np.asarray(tin.triangles),
        "constraint_edges": np.asarray([[v.i, v.j] for v in tin.constraint_edges], dtype=np.int64).reshape(-1, 2),
        "measured_points": np.asarray(getattr(tin, "measured_points", np.empty((0, 3))), dtype=np.float64),
        "used_measured_points": np.asarray(getattr(tin, "used_measured_points", getattr(tin, "measured_points", np.empty((0, 3)))), dtype=np.float64),
        "source_contour_points": np.concatenate(curves) if curves else np.empty((0, 3), dtype=np.float64),
        "source_contour_offsets": np.r_[0, np.cumsum([len(v) for v in curves])].astype(np.int64),
    }


def _compare(tin, restored):
    import numpy as np

    before, after = _arrays(tin), _arrays(restored)
    result = {name: {"array_equal": bool(np.array_equal(value, after[name])),
                     "shape": list(value.shape), "dtype": str(value.dtype)}
              for name, value in before.items()}
    identities = {name: getattr(tin, name, []) == getattr(restored, name, [])
                  for name in ("point_source_identities", "contour_source_identities")}
    return {"method": "numpy.array_equal (no coordinate tolerance)", "arrays": result,
            "source_identities_equal": identities,
            "all_equal": all(v["array_equal"] for v in result.values()) and all(identities.values())}


def _json_sha256(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _compare_baseline(baseline_path, current_record, tin, load_terrain):
    """Verify the saved baseline bytes, then compare without any tolerance."""
    baseline_path = baseline_path.resolve()
    baseline = json.loads(baseline_path.read_text(encoding="utf-8-sig"))
    baseline_report = baseline.get("import_report", {})
    cache_artifact = baseline.get("artifacts", {}).get("cache", {})
    cache = Path(cache_artifact.get("path") or baseline_report["cache_path"])
    expected = cache_artifact.get("sha256") or baseline_report.get("cache_sha256")
    digest = _sha256(cache)
    if not expected or digest != expected:
        raise ValueError("Baseline cache checksum failed: " + str(cache))
    before = load_terrain(cache)
    arrays = _compare(before, tin)
    current_report = current_record["import_report"]
    required_reports = {"quality_report", "clean_drawing_quality_report", "boundary_report",
                        "conflicts", "conflict_resolutions", "conflict_rule", "conflict_policy",
                        "contour_crossing_policy", "contour_crossing_resolutions",
                        "duplicate_point_policy", "duplicate_point_resolutions", "duplicate_point_excluded_count",
                        "automatic_constraint_releases", "explicit_constraint_releases",
                        "user_excluded_entities", "requires_confirmation", "source_snapshot_sha256"}
    for key in set(baseline_report) | set(current_report):
        if any(word in key for word in ("quality", "boundary", "conflict", "duplicate", "constraint_release")):
            required_reports.add(key)
    reports = {}
    for key in sorted(required_reports):
        present_before, present_after = key in baseline_report, key in current_report
        first, last = baseline_report.get(key), current_report.get(key)
        reports[key] = {"equal": present_before == present_after and first == last,
                        "present_before": present_before, "present_after": present_after,
                        "before_sha256": _json_sha256(first), "after_sha256": _json_sha256(last)}
    clean_before, clean_after = baseline_report.get("clean_terrain", {}), current_report.get("clean_terrain", {})
    clean_keys = ("retained_xyz_sha256", "sources_sha256", "point_count", "contour_count", "vertex_count",
                  "layers", "coordinates", "source_unchanged")
    clean = {key: {"equal": (key in clean_before) == (key in clean_after) and clean_before.get(key) == clean_after.get(key),
                   "before": clean_before.get(key), "after": clean_after.get(key)} for key in clean_keys}
    source_equal = baseline.get("source", {}).get("sha256_before") == current_record["source"]["sha256_before"]
    before_options = {key: value for key, value in baseline.get("terrain_options", {}).items() if key != "clean_output_dir"}
    after_options = {key: value for key, value in current_record["terrain_options"].items() if key != "clean_output_dir"}
    settings_equal = before_options == after_options and baseline.get("terrain_mode") == current_record["terrain_mode"]
    valid_baseline = baseline.get("status") == "passed"
    return {"baseline_report": str(baseline_path), "baseline_report_sha256": _sha256(baseline_path),
            "baseline_status_passed": valid_baseline, "baseline_cache": str(cache),
            "baseline_cache_sha256": digest, "baseline_cache_hash_verified": True,
            "source_sha256_equal": source_equal, "settings_equal_ignoring_output_directory": settings_equal,
            "arrays_and_source_identities": arrays, "reports": reports, "clean_sources": clean,
            "all_equal": valid_baseline and source_equal and settings_equal and arrays["all_equal"]
                         and all(value["equal"] for value in reports.values())
                         and all(value["equal"] for value in clean.values()),
            "timing_comparable_without_profiler": not baseline.get("profile_enabled") and not current_record["profile_enabled"],
            "baseline_usable_seconds": baseline.get("usable_seconds"),
            "current_usable_seconds": current_record.get("usable_seconds")}


def _profile_report(profiler, output):
    path = output / "terrain_import.prof"
    profiler.dump_stats(str(path))
    stats = pstats.Stats(profiler)
    rows = [{"filename": filename, "line": line, "function": name,
             "primitive_calls": data[0], "total_calls": data[1],
             "self_seconds": data[2], "cumulative_seconds": data[3]}
            for (filename, line, name), data in stats.stats.items()]
    return {"path": str(path), "sha256": _sha256(path),
            "top_cumulative": sorted(rows, key=lambda v: v["cumulative_seconds"], reverse=True)[:60],
            "top_self": sorted(rows, key=lambda v: v["self_seconds"], reverse=True)[:60]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--source", type=Path)
    source_group.add_argument("--case", choices=("mapeng", "luojisi"))
    parser.add_argument("--output", type=Path, required=True, help="New dedicated benchmark directory")
    parser.add_argument("--profile", action="store_true", help="Diagnostic cProfile run; unsuitable for speed comparison")
    parser.add_argument("--compare-baseline", type=Path, help="Saved baseline benchmark JSON; verify exact terrain equivalence")
    args = parser.parse_args(argv)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    report_path = output / "terrain_import_benchmark.json"
    if report_path.exists():
        parser.error("Benchmark report already exists; preserve it and choose a new --output")

    # Import before the timer, like an already running desktop application.
    import numpy as np
    from tools.run_earthwork_cases import CASES, SOURCE
    from 土石方计算.io import independent_terrain as terrain
    from 土石方计算.io import terrain_preprocessor, terrain_clean_export, terrain_quality
    from 土石方计算.io.dxf_terrain_reader import DXFTerrainReader
    from 土石方计算.core.tin_builder import TINBuilder
    from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel

    production_owners = (terrain, TINBuilder, SectionWorkbenchPanel, DXFTerrainReader,
                         terrain_quality, terrain_clean_export, terrain_preprocessor)
    production_sources = {}
    for owner in production_owners:
        module = owner if inspect.ismodule(owner) else inspect.getmodule(owner)
        path = Path(module.__file__).resolve()
        production_sources[path.name] = {"path": str(path), "sha256_before": _sha256(path)}

    source = (SOURCE / CASES[args.case][1] if args.case else args.source).resolve()
    if not source.is_file():
        parser.error("Source does not exist: " + str(source))
    options = {"conflict_policy": "points_priority", "duplicate_point_policy": "max",
               "contour_crossing_policy": "release_conflicting_segments",
               "clean_output_dir": str(output / "地形自动净化" / source.stem)}
    source_before = _sha256(source)
    timing = Timings()
    for name in ("_build_survey_tin", "_resolve_duplicate_measurements", "_check_source_conflicts",
                 "_resolve_crossing_constraints", "_yield_contour_constraints", "_finish_survey",
                 "_snapshot_digest", "save_terrain"):
        timing.wrap(terrain, name)
    timing.wrap(terrain_preprocessor, "convert_dwg_to_dxf")
    timing.wrap(DXFTerrainReader, "read_terrain_sources")
    timing.wrap(terrain_quality, "clean_terrain_sources")
    timing.wrap(TINBuilder, "build", "TINBuilder.build")
    for name in ("_run_cdt", "_clip_automatic_boundary", "_build_spatial_index", "_build_signature"):
        timing.wrap(TINBuilder, name, "TINBuilder." + name)
    timing.wrap(terrain_clean_export, "export_clean_terrain_sources")
    profiler = cProfile.Profile() if args.profile else None
    record = {"schema_version": "1.0", "started_utc": datetime.now(timezone.utc).isoformat(),
              "status": "running", "source": {"path": str(source), "sha256_before": source_before,
                                                       "bytes": source.stat().st_size},
              "case": args.case, "terrain_mode": "combined", "terrain_options": options,
              "profile_enabled": bool(profiler), "usable_time_excludes": ["Python/module startup", "post-save readback verification"],
              "timing_notes": "Stages are nested/inclusive; do not add them. Compare only runs with profile_enabled=false.",
              "runtime": {"python": sys.version, "executable": sys.executable,
                          "platform": platform.platform(), "numpy": np.__version__},
              "benchmark_script_sha256": _sha256(__file__), "production_sources": production_sources}
    previous_local = os.environ.get("LOCALAPPDATA")
    os.environ["LOCALAPPDATA"] = str(output / "工作台缓存")
    ready_start = time.perf_counter()
    try:
        if profiler:
            profiler.enable()
        with timing.stage("load_terrain_original"):
            tin = terrain.load_terrain(source, terrain_mode="combined", terrain_options=options)
        with timing.stage("workbench_cache_tin"):
            tin = SectionWorkbenchPanel._cache_tin(tin, _NeverCancelled(), options)
        record["usable_seconds"] = time.perf_counter() - ready_start
        if profiler:
            profiler.disable()
        record["mesh"] = {"vertex_count": len(tin.points), "face_count": len(tin.triangles),
                          "constraint_edge_count": len(tin.constraint_edges),
                          "original_point_count": len(getattr(tin, "measured_points", [])),
                          "original_contour_count": len(getattr(tin, "source_contours", []))}
        record["import_report"] = tin.import_report
        cache = Path(tin.import_report["cache_path"])
        with timing.stage("saved_cache_readback"):
            restored = terrain.load_terrain(cache)
            record["readback"] = _compare(tin, restored)
        with timing.stage("source_and_artifact_hash_verification"):
            record["source"]["sha256_after"] = _sha256(source)
            record["source"]["unchanged"] = source_before == record["source"]["sha256_after"]
            receipt = tin.import_report.get("clean_terrain", {})
            artifacts = {"cache": (cache, tin.import_report.get("cache_sha256"))}
            for name, path_key, sha_key in (("clean_dxf", "dxf_path", "dxf_sha256"),
                                             ("measured_points_csv", "points_path", "points_sha256"),
                                             ("source_records", "sources_path", "sources_sha256"),
                                             ("clean_report", "report_path", "report_sha256")):
                if receipt.get(path_key):
                    artifacts[name] = (Path(receipt[path_key]), receipt.get(sha_key))
            record["artifacts"] = {name: {"path": str(path), "bytes": path.stat().st_size,
                                                  "sha256": _sha256(path), "expected_sha256": expected}
                                   for name, (path, expected) in artifacts.items()}
            for value in record["artifacts"].values():
                value["hash_verified"] = value["sha256"] == value["expected_sha256"]
            for value in production_sources.values():
                value["sha256_after"] = _sha256(value["path"])
                value["unchanged_during_run"] = value["sha256_before"] == value["sha256_after"]
        if args.compare_baseline:
            with timing.stage("before_after_baseline_equivalence"):
                record["before_after_equivalence"] = _compare_baseline(args.compare_baseline, record, tin, terrain.load_terrain)
        record["dwg_conversion_cache_hit"] = tin.import_report.get("dwg_conversion", {}).get("conversion_cache_hit")
        verified = record["readback"]["all_equal"] and record["source"]["unchanged"] and all(v["hash_verified"] for v in record["artifacts"].values())
        verified = verified and all(value.get("unchanged_during_run", False) for value in production_sources.values())
        if args.compare_baseline:
            verified = verified and record["before_after_equivalence"]["all_equal"]
        record["status"] = "passed" if verified else "failed_verification"
    except BaseException as error:
        if profiler:
            profiler.disable()
        record.update(status="failed", error=str(error), traceback=traceback.format_exc(),
                      elapsed_until_error_seconds=time.perf_counter() - ready_start)
        if getattr(error, "import_report", None):
            record["import_report"] = error.import_report
        _emit("failed", error=str(error))
    finally:
        timing.restore()
        if previous_local is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = previous_local
        record["stages"] = timing.events
        record["benchmark_total_seconds"] = time.perf_counter() - timing.started
        if profiler:
            record["profile"] = _profile_report(profiler, output)
        report_path.write_text(json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False, default=str), encoding="utf-8")
        _emit("completed", status=record["status"], usable_seconds=record.get("usable_seconds"), report=str(report_path))
    return 0 if record["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
