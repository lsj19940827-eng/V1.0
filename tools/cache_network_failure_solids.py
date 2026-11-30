"""Persist exact Manifold objects held by a failed production traceback.

No calculations or booleans are repeated. Object ids deduplicate aliases across
traceback frames. Each Mesh64 is written and reread before its temporary arrays
are released, so the full set is never materialized as Python mesh arrays.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import shutil
import time

import manifold3d as manifold
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
RELATION_DTYPES = {"merge_from_vert": np.uint64, "merge_to_vert": np.uint64, "run_index": np.uint64,
    "run_original_id": np.uint32, "run_transform": np.float64, "run_flags": np.uint8,
    "face_id": np.uint64, "halfedge_tangent": np.float64}
SOLID_VARIABLES = {
    "main": ("result",),
    "_model": ("calculation", "solid"),
    "_sections": ("calculation", "solid"),
    "calculate_network": ("final", "previous_final", "scopes", "previous_scopes", "final_scopes", "roles",
        "role_parts", "soil", "domain", "cut", "retained", "occupancy", "void", "target", "conflict",
        "conflict_alternative", "natural_void", "occupied_cut",
        "fill", "backfill", "embankment", "hierarchy_correction", "local_union", "swept", "excavation_clip",
        "target_clip", "outside_daylight", "children"),
    "_allocate": ("final", "scopes", "remaining", "outside", "allocated", "scope", "inside", "remainder",
                  "solid", "last_outside", "role_parts", "components", "net_parts", "raw", "net", "common",
                  "earlier", "cross", "soil", "void", "overlap", "natural", "a", "b"),
    "_checked": ("solid",),
}
CONTEXT_VARIABLES = ("origin", "index", "asset", "role", "label", "volume", "refinement", "chord", "step",
    "cells", "arc_segments", "current", "previous", "difference", "quantities", "absolute_tolerance",
    "relative_tolerance", "history", "rows", "old_rows", "unallocated", "global_passed", "passed",
    "conflict_volume", "cut_partition_error", "net_role", "i", "j", "pair_index", "pair_indices",
    "partition_error", "sum_error", "allocation_validation", "checks", "max_overlap", "maximum_overlap",
    "role_a", "role_b", "ia", "ib", "earlier_indices", "net_checks")


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def simple(value):
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(float(value)) else repr(float(value))
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.ndarray):
        return simple(value.tolist()) if value.size <= 10000 else {"shape": list(value.shape), "dtype": str(value.dtype)}
    if isinstance(value, Mapping):
        return {str(k): simple(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [simple(v) for v in value]
    return repr(value)


def cache_failure_solids(error, output, *, source_bindings=None, progress=None):
    """Return an on-disk manifest for selected real exception-frame objects."""
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    target = output/"geometry_manifest.json"
    started = time.monotonic()
    frames, trace = [], error.__traceback__
    while trace is not None:
        frame = trace.tb_frame
        if frame.f_code.co_name in SOLID_VARIABLES:
            frames.append((frame, trace.tb_lineno))
        trace = trace.tb_next
    origin = next((np.asarray(frame.f_locals["origin"], dtype=np.float64)
                   for frame, _ in frames if frame.f_code.co_name == "calculate_network" and "origin" in frame.f_locals), None)
    if origin is None:
        for frame, _ in frames:
            held = frame.f_locals.get("calculation", frame.f_locals.get("result"))
            if held is not None and hasattr(held, "origin") and isinstance(getattr(held, "solids", None), Mapping):
                origin = np.asarray(held.origin, dtype=np.float64)
                break
    manifest = {"schema_version": "1.0", "complete": False, "purpose": "unchanged_production_traceback_actual_Mesh64_replay",
                "created_utc": datetime.now(timezone.utc).isoformat(), "error": repr(error),
                "origin": None if origin is None else origin.tolist(), "solids": {}, "references": {}, "frames": [],
                "source_bindings": {}, "helper": {"path": str(Path(__file__).resolve()), "sha256": sha(__file__)}}
    for relative, expected in (source_bindings or {}).items():
        path = ROOT/relative
        actual = sha(path)
        archive = output/"sources"/relative
        archive.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, archive)
        manifest["source_bindings"][relative] = {"loaded_sha256": expected, "actual_sha256": actual,
            "matches_loaded": actual == expected, "snapshot": str(archive)}
    manifest["source_bindings_match_loaded"] = all(row["matches_loaded"] for row in manifest["source_bindings"].values())
    seen = {}

    def save_manifest():
        manifest["elapsed_seconds"] = time.monotonic()-started
        temporary = target.with_suffix(".json.partial")
        temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
        temporary.replace(target)

    def store(solid, reference):
        object_id = id(solid)
        if object_id in seen:
            key = seen[object_id]
            manifest["references"][reference] = key
            return {"solid_id": key}
        key = f"solid_{len(seen):05d}"
        seen[object_id] = key
        manifest["references"][reference] = key
        manifest["active_reference"] = reference
        path = output/(key+".npz")
        row = {"path": str(path), "python_object_id": object_id, "first_reference": reference,
               "status": str(solid.status()), "volume_m3": solid.volume(), "empty": solid.is_empty()}
        tolerance_method = getattr(solid, "get_tolerance", None)
        original_tolerance = None if tolerance_method is None else float(tolerance_method())
        row["original_manifold_tolerance"] = original_tolerance
        mesh = solid.to_mesh64()
        vertices = np.asarray(mesh.vert_properties[:, :3])
        faces = np.asarray(mesh.tri_verts)
        if vertices.dtype != np.dtype("float64") or not np.isfinite(vertices).all():
            raise ValueError("失败中间体没有有限原double坐标："+reference)
        temporary = path.with_suffix(".npz.partial")
        arrays = {"vertices": vertices, "faces": faces, "origin": np.array([]) if origin is None else origin}
        if original_tolerance is not None:
            arrays["mesh_tolerance"] = np.asarray(original_tolerance, dtype=np.float64)
        # OriginalID/faceID/transform relations can affect nearly coincident
        # boolean decisions. Preserve them separately for provenance replay;
        # default reload remains a fresh Mesh64 built from unchanged XYZ/faces.
        if mesh.vert_properties.shape[1] != 3:
            arrays["mesh_vert_properties"] = np.asarray(mesh.vert_properties)
        for name, dtype in RELATION_DTYPES.items():
            arrays["mesh_"+name] = np.asarray(getattr(mesh, name), dtype=dtype)
        with temporary.open("wb") as stream:
            np.savez_compressed(stream, **arrays)
        with np.load(temporary, allow_pickle=False) as saved:
            if not all(np.array_equal(saved[name], values) for name, values in arrays.items()):
                raise ValueError("中间体缓存回读不完全相等："+reference)
        temporary.replace(path)
        row.update(sha256=sha(path), bytes=path.stat().st_size, vertices=len(vertices), faces=len(faces),
                   vertex_dtype=str(vertices.dtype), face_dtype=str(faces.dtype), all_xyz_and_faces_exact=True,
                   original_mesh_relations_preserved=True)
        manifest["solids"][key] = row
        del vertices, faces, mesh, arrays
        if len(seen) % 10 == 0:
            save_manifest()
            if progress is not None:
                progress(len(seen), reference)
        return {"solid_id": key}

    def walk(value, reference):
        if isinstance(value, manifold.Manifold):
            return store(value, reference)
        if isinstance(getattr(value, "solids", None), Mapping):
            return {"solids": walk(value.solids, reference+".solids"), "origin": simple(value.origin)}
        if isinstance(value, Mapping):
            return {str(k): walk(v, reference+"."+str(k)) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [walk(v, reference+f"[{index}]") for index, v in enumerate(value)]
        return simple(value)

    try:
        save_manifest()
        for index, (frame, lineno) in enumerate(frames):
            name = frame.f_code.co_name
            prefix = f"frame{index}.{name}"
            values = frame.f_locals
            record = {"function": name, "file": frame.f_code.co_filename, "line": lineno,
                      "context": {key: simple(values[key]) for key in CONTEXT_VARIABLES if key in values}, "variables": {}}
            if name == "calculate_network" and "assets" in values:
                record["assets"] = simple(values["assets"])
            manifest["frames"].append(record)
            for key in SOLID_VARIABLES[name]:
                if key in values:
                    record["variables"][key] = walk(values[key], prefix+"."+key)
            save_manifest()
        manifest["complete"] = True
        manifest["solid_count"] = len(seen)
        manifest["reference_count"] = len(manifest["references"])
        manifest.pop("active_reference", None)
        save_manifest()
    except BaseException as cache_error:
        manifest["cache_error"] = repr(cache_error)
        save_manifest()
        raise
    return {"path": str(target), "sha256": sha(target), "complete": True, "solid_count": len(seen),
            "reference_count": len(manifest["references"]), "source_bindings_match_loaded": manifest["source_bindings_match_loaded"]}


def load_cached_solid(manifest_or_path, solid_id_or_reference, *, preserve_relations=False):
    """Reconstruct one local Mesh64; return source arrays for independent checks.

    ``preserve_relations`` passes cached metadata/tolerance to the constructor.
    The backend may recalculate tolerance and collapse thin geometry anyway;
    reloaded NoError does not establish equivalence to the original DAG.
    """
    data = json.loads(Path(manifest_or_path).read_text(encoding="utf8")) if isinstance(manifest_or_path, (str, Path)) else manifest_or_path
    key = data["references"].get(solid_id_or_reference, solid_id_or_reference)
    row = data["solids"][key]
    if sha(row["path"]) != row["sha256"]:
        raise ValueError("缓存字节变化："+key)
    with np.load(row["path"], allow_pickle=False) as saved:
        vertices, faces, origin = saved["vertices"], saved["faces"], saved["origin"]
        properties = saved["mesh_vert_properties"] if preserve_relations and "mesh_vert_properties" in saved.files else vertices
        relations = {name: np.ascontiguousarray(saved["mesh_"+name], dtype=dtype)
                     for name, dtype in RELATION_DTYPES.items() if preserve_relations and "mesh_"+name in saved.files}
        if preserve_relations and "mesh_tolerance" in saved.files:
            relations["tolerance"] = float(saved["mesh_tolerance"])
    solid = manifold.Manifold(manifold.Mesh64(np.ascontiguousarray(properties), np.ascontiguousarray(faces, dtype=np.uint64), **relations))
    return solid, vertices, faces, origin
