"""局部高程筛查、整线处理及资料保护回归。"""

import copy
import hashlib
import json

import numpy as np
import pytest

from 土石方计算.io.terrain_quality import clean_terrain_sources, clean_native_sources_file


def _point(x, y, z):
    return {"kind": "point", "layer": "GCD", "points": [[float(x), float(y), float(z)]], "source_handle": f"{x},{y}"}


def _plane(offset=450, sx=0.5, sy=-0.25):
    return [_point(x, y, offset + sx * x + sy * y) for x in range(-50, 51, 10) for y in range(-50, 51, 10)]


def test_local_points_remove_high_and_low_spikes_preserve_zero_negative_and_steep_slope():
    for offset in (450, 0, -150):
        sources = _plane(offset, sx=3, sy=-2)
        sources += [_point(3, 2, offset + 3 * 3 - 2 * 2 + 300), _point(-3, -2, offset - 3 * 3 + 2 * 2 - 300)]
        before = copy.deepcopy(sources)
        result = clean_terrain_sources(sources)
        assert result["report"]["removed_point_count"] == 2
        assert result["report"]["removed_contour_count"] == 0
        assert result["report"]["accepted_entity_indices"] == list(range(len(sources) - 2))
        assert result["sources"] == sources[:-2]
        assert sources == before


def test_dense_wrong_contour_removed_whole_valid_contours_preserved_with_external_points():
    sources = _plane()
    for y in (-40, -20, 0, 20, 40):
        sources.append({"kind": "polyline", "layer": "SQX", "source_handle": f"good-{y}",
                        "points": [[float(x), float(y), 450 + .5 * x - .25 * y] for x in np.linspace(-40, 40, 400)]})
    wrong = {"kind": "polyline", "layer": "SQX", "source_handle": "zero-line",
             "points": [[float(x), 3.0, 0.0] for x in np.linspace(-35, 35, 688)]}
    sources.append(wrong)
    result = clean_terrain_sources(sources)
    report = result["report"]
    assert report["removed_point_count"] == 0
    assert report["removed_contour_count"] == 1
    assert report["removed_vertex_count"] == 688
    assert report["removed_entities"][0]["source_handle"] == "zero-line"
    assert result["sources"] == sources[:-1]


def test_dense_wrong_line_flattened_into_point_cloud_is_fully_removed_without_output_decimation():
    sources = _plane()
    for y in (-40, -20, 0, 20, 40):
        sources.extend(_point(x, y, 450 + .5 * x - .25 * y) for x in np.linspace(-40, 40, 400))
    preserved_count = len(sources)
    sources.extend(_point(x, 3, 0) for x in np.linspace(-35, 35, 688))
    before = copy.deepcopy(sources)
    result = clean_terrain_sources(sources)
    report = result["report"]
    assert report["removed_point_count"] == 688
    assert report["removed_contour_count"] == 0
    assert report["output_point_count"] == preserved_count
    assert result["sources"] == sources[:preserved_count]
    assert sources == before
    assert report["policy"]["scatter_reference_spacing_m"] == 5.0
    assert report["diagnostic_reference_point_count"] < report["input_point_count"]


def test_small_extent_grid_refines_to_preserve_support_and_remove_flat_ground_spike():
    sources = [_point(x, y, 100) for x in range(9) for y in range(9)]
    sources.append(_point(3.5, 3.5, 10000))
    result = clean_terrain_sources(sources)
    report = result["report"]
    assert report["removed_point_count"] == 1
    assert result["sources"] == sources[:-1]
    assert report["scatter_reference_spacing_m_effective"] < 5
    assert report["scatter_reference_point_count"] >= 64


def test_contour_only_can_detect_a_wrong_source_without_point_cloud():
    sources = []
    for y in range(-50, 51, 10):
        sources.append({"kind": "polyline", "layer": "SQX", "source_handle": str(y),
                        "points": [[float(x), float(y), float(450 + y)] for x in range(-80, 81, 5)]})
    sources.append({"kind": "polyline", "layer": "SQX", "source_handle": "wrong",
                    "points": [[float(x), 3.0, 0.0] for x in range(-40, 41, 2)]})
    result = clean_terrain_sources(sources)
    assert result["report"]["removed_contour_count"] == 1
    assert result["report"]["removed_entities"][0]["source_handle"] == "wrong"


def test_sparse_or_collinear_inputs_kept_and_same_position_not_merged():
    sparse = [_point(0, 0, 0), _point(0, 0, -10), _point(0, 0, 450)]
    assert clean_terrain_sources(sparse)["sources"] == sparse
    collinear = [_point(i, 0, 100 + i) for i in range(100)] + [_point(50, 0, 1000)]
    assert clean_terrain_sources(collinear)["sources"] == collinear


def test_real_ridge_and_abrupt_but_spatially_supported_ground_retained():
    ridge = [_point(x, y, 400 + 3 * abs(x) + .2 * y) for x in range(-50, 51, 5) for y in range(-50, 51, 5)]
    result = clean_terrain_sources(ridge)
    assert result["report"]["removed_point_count"] == 0
    cliff = [_point(x, y, 400 + (70 if x >= 0 else 0)) for x in range(-50, 51, 5) for y in range(-50, 51, 5)]
    result = clean_terrain_sources(cliff)
    assert result["report"]["removed_point_count"] == 0


def test_file_copy_preserves_original_complete_coordinates_metadata_and_valid_end(tmp_path):
    sources = _plane()
    sources.append(_point(3, 2, 1000))
    path = tmp_path / "native.jsonl"
    values = [{"kind": "header", "schema_version": "1.0"}, *sources,
              {"kind": "end", "entity_count": len(sources), "point_count": len(sources)}]
    path.write_text("\n".join(json.dumps(value) for value in values) + "\n", encoding="utf-8")
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    output, report_path = tmp_path / "quality.jsonl", tmp_path / "quality.json"
    report = clean_native_sources_file(path, output, report_path)
    assert report["removed_point_count"] == 1
    assert report["input_sha256"] == before == hashlib.sha256(path.read_bytes()).hexdigest()
    actual = [json.loads(row) for row in output.read_text(encoding="utf-8").splitlines()]
    assert actual[1:-1] == sources[:-1]
    assert actual[-1] == {"kind": "end", "entity_count": len(sources) - 1, "point_count": len(sources) - 1}
    assert json.loads(report_path.read_text(encoding="utf-8")) == report
    with pytest.raises(ValueError, match="不同的文件名"):
        clean_native_sources_file(path, path)


def test_invalid_coordinates_policy_and_bad_counts_do_not_write_a_result(tmp_path):
    with pytest.raises(ValueError, match="非有限"):
        clean_terrain_sources([_point(0, 0, float("nan"))])
    with pytest.raises(ValueError, match="未知"):
        clean_terrain_sources([], policy={"wrong": 1})
    path = tmp_path / "bad.jsonl"
    path.write_text('\n'.join(json.dumps(value) for value in [
        {"kind": "header"}, _point(0, 0, 450), {"kind": "end", "entity_count": 1, "point_count": 99}]), encoding="utf-8")
    output = tmp_path / "clean.jsonl"
    with pytest.raises(ValueError, match="顶点数量"):
        clean_native_sources_file(path, output)
    assert not output.exists()


def test_cancellation_propagates_before_writing(tmp_path):
    class Cancelled:
        def raise_if_cancelled(self):
            raise RuntimeError("cancelled")
    with pytest.raises(RuntimeError, match="cancelled"):
        clean_terrain_sources(_plane(), cancel_token=Cancelled())
