"""Refresh real saved-mesh precision evidence after rebuilding the reader."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import numpy as np
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.terrain_mesh_reader.reader import DIRECTORY, _sha256, read_mesh


def verify(evidence):
    evidence = Path(evidence)
    previous = json.loads(evidence.read_text(encoding="utf-8"))
    manifest_path = DIRECTORY / "build-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["source_sha256"] == _sha256(DIRECTORY / "Program.cs")
    for name, expected in manifest["files"].items():
        assert _sha256(DIRECTORY / "bin" / name) == expected
    control_points, control_faces, control = read_mesh(previous["control"]["source_path"])
    expected_points = np.array([
        [624500.0000123456, 3481500.00004321, 410.123456789],
        [624501.0000123456, 3481500.00004321, 411.123456789],
        [624500.0000123456, 3481501.00004321, 409.123456789],
    ])
    assert np.array_equal(control_points, expected_points)
    assert np.array_equal(control_faces, np.array([[2, 0, 1]]))
    points, faces, metadata = read_mesh(previous["metadata"]["source_path"])
    raw_source = Path(previous["gcd_source_path"])
    raw_points = np.array([json.loads(line)["xyz"] for line in
                           raw_source.read_text(encoding="utf-8").splitlines() if line.strip()])
    distance, _ = cKDTree(raw_points).query(points)
    maximum = float(np.max(distance))
    assert maximum < 1e-8

    # Python's face-index API preserves integers even though its XYZ accessor
    # has float32 precision, so it supplies an independent face-order check.
    import rhino3dm
    native = rhino3dm.File3dm.Read(metadata["source_path"])
    meshes = [item.Geometry for item in native.Objects
              if isinstance(item.Geometry, rhino3dm.Mesh)]
    mesh = meshes[metadata["mesh_index"]]
    native_faces = np.array([tuple(face)[:3] for face in mesh.Faces], dtype=np.int64)
    assert np.array_equal(faces, native_faces)
    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(), "passed": True,
        "control_exact_double_xyz": True, "control_original_face_indices": True,
        "control": control, "metadata": metadata, "build_manifest": manifest,
        "reader_py_sha256": _sha256(DIRECTORY / "reader.py"),
        "verifier_sha256": _sha256(Path(__file__)),
        "gcd_source_path": str(raw_source.resolve()),
        "gcd_source_sha256": _sha256(raw_source),
        "gcd_source_point_count": len(raw_points), "mesh_vertex_count": len(points),
        "max_nearest_raw_source_xyz_distance_m": maximum,
        "all_vertices_match_raw_source_within_1e_8": True,
        "all_original_face_indices_and_order_equal": True,
    }
    assert manifest == json.loads(manifest_path.read_text(encoding="utf-8"))
    evidence.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"passed": True, "vertex_count": len(points), "face_count": len(faces),
            "max_xyz_error_m": maximum, "reader_sha256": metadata["reader_sha256"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path,
                        default=ROOT / "outputs/independent_earthwork_20261014/reader_precision_acceptance.json")
    print(json.dumps(verify(parser.parse_args().evidence)))
