"""测量地形前处理的坐标、中心线和原图保护核对。"""

import hashlib
import json
import sys

import ezdxf
import pytest

from 土石方计算.io.terrain_preprocessor import prepare_terrain_source, _run
from app_渠系计算前端.task_runner import CancellationToken, TaskCancelled


def test_gcd_true_wcs_and_zero_negative_elevations_ignore_text_and_block_geometry(tmp_path):
    doc = ezdxf.new("R2013")
    doc.units = 6
    block = doc.blocks.new("GC200")
    block.add_text("451.3", dxfattribs={"insert": (99, 99, 0)})
    block.add_line((0, 0, 0), (8, 0, 0))
    model = doc.modelspace()
    for z in (451.3060, 0, -8.25):
        model.add_blockref("GC200", (623402.9280, 3480524.2670, z),
                           dxfattribs={"layer": "GCD", "rotation": 37, "xscale": 2})
    tilted = model.add_blockref("GC200", (12, 20, 5),
                               dxfattribs={"layer": "gcd", "extrusion": (0, 1, 1)})
    expected_tilted = (-12, -15 / 2 ** .5, 25 / 2 ** .5)
    model.add_point((1, 1, 999), dxfattribs={"layer": "GCD"})
    model.add_text("999", dxfattribs={"layer": "GCD"})
    model.add_blockref("GC200", (1, 1, 888), dxfattribs={"layer": "ROAD"})
    model.add_line((0, 0, 0), (10, 10, 0), dxfattribs={"layer": "FRAME"})
    path = tmp_path / "测量原图.dxf"
    doc.saveas(path)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    value = prepare_terrain_source(path, tmp_path / "outputs")
    output = ezdxf.readfile(value["source_path"])
    points = list(output.modelspace().query("POINT"))
    assert len(points) == 4
    assert [point.dxf.location.z for point in points[:3]] == [451.3060, 0, -8.25]
    assert points[3].dxf.location.isclose(expected_tilted)
    assert len(output.modelspace()) == 4
    assert value["report"]["ignored_entities"] == 4
    assert value["report"]["gcd_coordinates_verified"]
    native = [json.loads(line) for line in open(value["report"]["native_sources_path"], encoding="utf-8")]
    assert native[-1] == {"kind": "end", "point_count": 4, "entity_count": 4}
    assert native[1]["points"][0] == [623402.9280, 3480524.2670, 451.3060]
    assert value["report"]["source_sha256"] == before == hashlib.sha256(path.read_bytes()).hexdigest()


def test_constant_variable_widths_clear_preserving_bulge_elevation_and_closure(tmp_path):
    doc = ezdxf.new("R2013")
    model = doc.modelspace()
    curved = model.add_lwpolyline([(0, 0, 2, 3, .5), (10, 0, 4, 5, 0), (10, 10, 0, 0, 0)],
                                 format="xyseb", close=True,
                                 dxfattribs={"layer": "SQX", "elevation": 123.456, "lineweight": 50})
    fixed = model.add_lwpolyline([(0, 20), (10, 20)],
                                dxfattribs={"layer": "JQX", "const_width": 9, "elevation": -5})
    old = model.add_polyline2d([(1, 1), (2, 2)], dxfattribs={"layer": "SQX", "elevation": (0, 0, 12)})
    old.dxf.default_start_width, old.dxf.default_end_width = 5, 8
    old.vertices[0].dxf.start_width, old.vertices[0].dxf.end_width = 3, 7
    model.add_text("not a contour", dxfattribs={"layer": "SQX"})
    model.add_line((0, 0, 0), (50, 50, 0), dxfattribs={"layer": "ROAD"})
    path = tmp_path / "宽等高线.dxf"
    doc.saveas(path)
    value = prepare_terrain_source(path, tmp_path / "outputs")
    output = ezdxf.readfile(value["source_path"])
    lw = list(output.modelspace().query("LWPOLYLINE"))
    assert list(lw[0].get_points("xyb")) == list(curved.get_points("xyb"))
    assert lw[0].closed and lw[0].dxf.elevation == curved.dxf.elevation
    assert lw[1].dxf.elevation == fixed.dxf.elevation
    for entity in lw:
        assert entity.dxf.const_width == 0
        assert all(start == end == 0 for _x, _y, start, end, _b in entity.get_points("xyseb"))
        assert entity.dxf.lineweight == 0
    made_old = list(output.modelspace().query("POLYLINE"))[0]
    assert made_old.dxf.elevation == old.dxf.elevation
    assert made_old.dxf.default_start_width == made_old.dxf.default_end_width == 0
    assert all(vertex.dxf.start_width == vertex.dxf.end_width == 0 for vertex in made_old.vertices)
    assert value["report"]["width_cleared_contours"] == 3
    assert value["report"]["widths_zero_verified"]
    assert value["report"]["curves_requiring_native_sampling"] == 1
    assert not value["report"]["native_sources_compatible"]
    assert len(output.modelspace()) == 3
    # 自行前处理副本再次导入也须保留全部中心线。
    repeated = prepare_terrain_source(value["source_path"], tmp_path / "outputs")
    assert repeated["report"]["contour_count"] == 3


def test_no_matching_layers_and_cancel_leave_no_partial_outputs(tmp_path):
    doc = ezdxf.new()
    doc.modelspace().add_text("451.3", dxfattribs={"layer": "GCD"})
    path = tmp_path / "只有文字.dxf"
    doc.saveas(path)
    root = tmp_path / "outputs"
    with pytest.raises(ValueError, match="未找到 GCD"):
        prepare_terrain_source(path, root)
    assert not list(root.iterdir())
    token = CancellationToken(1)
    token.cancel()
    with pytest.raises(TaskCancelled):
        prepare_terrain_source(path, root, cancel_token=token)
    assert not list(root.iterdir())


def test_owned_process_is_stopped_on_cancellation(tmp_path):
    import threading
    token = CancellationToken(1)
    timer = threading.Timer(.2, token.cancel)
    timer.start()
    try:
        with pytest.raises(TaskCancelled):
            _run([sys.executable, "-c", "import time; time.sleep(30)"], cwd=tmp_path,
                 env=None, log=tmp_path / "process.log", token=token, timeout=40)
    finally:
        timer.cancel()


def test_gcd_survey_circles_and_same_layer_contours_keep_real_xyz_and_provenance(tmp_path):
    doc = ezdxf.new("R2013")
    doc.units = 6
    model = doc.modelspace()
    original = []
    for x, z in ((0, 50.1234), (10, 0), (20, -3.2)):
        circle = model.add_circle((x, 10, z), .15, dxfattribs={"layer": "GCD"})
        # 文字几何高程故意不同；标注仅证明测点图式，不向圆心赋高程。
        model.add_text(f"{z:.1f}", dxfattribs={"layer": "GCD", "insert": (x+1, 9, z+7)})
        original.append((circle.dxf.handle, (x, 10, z)))
    contour = model.add_lwpolyline([(0, 0), (10, 0), (20, 0)],
                                   dxfattribs={"layer": "GCD", "elevation": 40, "const_width": .4})
    model.add_circle((15, 15, 999), 2, dxfattribs={"layer": "GCD"})
    model.add_circle((0, 0, 999), .15, dxfattribs={"layer": "ROAD"})
    path = tmp_path / "同层测点与等高线.dxf"
    doc.saveas(path)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    value = prepare_terrain_source(path, tmp_path / "outputs")
    report = value["report"]
    assert report["gcd_circle_center_count"] == 3
    assert report["source_layout"] == "gcd_circle_markers_with_gcd_contours"
    assert report["gcd_circle_label_evidence"][original[0][0]]["text_geometry_z_difference_m"] == 7
    output = ezdxf.readfile(value["source_path"])
    points = list(output.modelspace().query("POINT"))
    assert [tuple(point.dxf.location) for point in points] == [xyz for _, xyz in original]
    assert [point.get_xdata("QX_TERRAIN_SOURCE")[0].value for point in points] == ["GCD_CIRCLE_CENTER"] * 3
    made = list(output.modelspace().query("LWPOLYLINE"))[0]
    assert made.dxf.layer == "SQX" and made.dxf.elevation == 40 and made.dxf.const_width == 0
    records = [json.loads(line) for line in open(report["raw_native_sources_path"], encoding="utf-8")]
    contour_record = next(row for row in records if row["kind"] == "polyline")
    assert contour_record["source_layer"] == "GCD"
    assert contour_record["source_handle"] == contour.dxf.handle
    assert contour_record["points"] == [[0, 0, 40], [10, 0, 40], [20, 0, 40]]
    repeated = prepare_terrain_source(value["source_path"], tmp_path / "outputs")
    assert repeated["report"]["gcd_insert_count"] == 3
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


@pytest.mark.parametrize("with_labels,count", [(False, 4), (True, 2)])
def test_arbitrary_gcd_circles_do_not_become_survey_points(tmp_path, with_labels, count):
    doc = ezdxf.new("R2013")
    for number in range(count):
        doc.modelspace().add_circle((number * 10, 0, 12), .15, dxfattribs={"layer": "GCD"})
        if with_labels:
            doc.modelspace().add_text("12.0", dxfattribs={"layer": "GCD", "insert": (number * 10+1, -1, 12)})
    path = tmp_path / "未识别圆.dxf"
    doc.saveas(path)
    with pytest.raises(ValueError, match="未找到 GCD"):
        prepare_terrain_source(path, tmp_path / "outputs")
