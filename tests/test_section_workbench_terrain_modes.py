"""A requested survey mode must be rebuilt from measured sources, not relabelled."""
from copy import deepcopy
import hashlib
import json

import ezdxf
import numpy as np
import pytest
from shapely.geometry import Polygon

from 土石方计算.io.independent_terrain import (load_terrain,save_terrain,rebuild_terrain_mode,TerrainImportError)
from 土石方计算.models.terrain import TINModel


def survey(tmp_path, *, conflict=False):
    doc=ezdxf.new("R2013");doc.units=6
    for x,y in [(0,0),(10,0),(10,10),(0,10),(5,5)]:
        doc.modelspace().add_point((x,y,1. if not conflict else (3. if x==y==5 else 1.)),dxfattribs={"layer":"GCD"})
    if conflict:doc.modelspace().add_point((5,5,2.),dxfattribs={"layer":"GCD"})
    doc.modelspace().add_polyline3d([(0,5,1),(4,5,1),(6,5,1),(10,5,1)],dxfattribs={"layer":"SQX"})
    path=tmp_path/"original.dxf";doc.saveas(path)
    return path


OPTIONS={"automatic_boundary":False,"filter_elevation_outliers":False}


def test_cache_load_reuses_actual_mode_and_mesh_even_if_requested_mode_differs(tmp_path):
    source=survey(tmp_path);original=load_terrain(source,terrain_options=OPTIONS)
    cache=tmp_path/"approved.npz";save_terrain(original,cache);sha=hashlib.sha256(cache.read_bytes()).hexdigest()
    loaded=load_terrain(cache,terrain_mode="points")
    assert loaded.import_report["terrain_mode"]=="combined"
    assert loaded.import_report["requested_terrain_mode"]=="points"
    assert loaded.import_report["load_operation"]=="reuse_existing_mesh"
    assert np.array_equal(loaded.points,original.points)
    assert np.array_equal(loaded.triangles,original.triangles)
    assert loaded.constraint_edges==original.constraint_edges
    assert hashlib.sha256(cache.read_bytes()).hexdigest()==sha


def test_explicit_mode_rebuild_prefers_verified_original_then_cache_surveys(tmp_path):
    source=survey(tmp_path);combined=load_terrain(source,terrain_options=OPTIONS)
    before=deepcopy(combined.import_report);xyz=combined.points.copy();faces=combined.triangles.copy()
    points=rebuild_terrain_mode(combined,"points")
    assert points.import_report["terrain_mode"]=="points" and not points.constraint_edges
    assert points.import_report["mode_rebuild"]["basis"]=="verified_original_survey"
    assert points.import_report["mode_rebuild"]["original_source_check"]["status"]=="sha256_matches"
    assert combined.import_report==before
    assert np.array_equal(combined.points,xyz) and np.array_equal(combined.triangles,faces)
    cache=tmp_path/"points.npz";save_terrain(points,cache);sha=hashlib.sha256(cache.read_bytes()).hexdigest()
    source.unlink()
    rebuilt=rebuild_terrain_mode(cache,"combined")
    assert rebuilt.import_report["terrain_mode"]=="combined" and rebuilt.constraint_edges
    assert rebuilt.import_report["mode_rebuild"]["basis"]=="complete_saved_survey_sources"
    assert rebuilt.import_report["mode_rebuild"]["original_source_check"]["status"]=="source_missing"
    assert rebuilt.import_report["mode_rebuild"]["snapshot_checksum_verified"]
    assert rebuilt.source_contours==combined.source_contours
    assert rebuilt.contour_source_identities==combined.contour_source_identities
    assert hashlib.sha256(cache.read_bytes()).hexdigest()==sha
    assert np.array_equal(rebuilt.points,combined.points)
    assert np.array_equal(rebuilt.triangles,combined.triangles)


def test_changed_original_does_not_silently_become_new_approved_survey(tmp_path):
    source=survey(tmp_path);tin=load_terrain(source,terrain_options=OPTIONS)
    cache=tmp_path/"approved.npz";save_terrain(tin,cache)
    doc=ezdxf.readfile(source)
    for p in doc.modelspace().query("POINT"):p.dxf.location=(p.dxf.location.x,p.dxf.location.y,900.)
    doc.saveas(source)
    rebuilt=rebuild_terrain_mode(cache,"points")
    check=rebuilt.import_report["mode_rebuild"]["original_source_check"]
    assert check["status"]=="sha256_changed" and check["actual_sha256"]!=check["expected_sha256"]
    assert set(rebuilt.points[:,2])=={1.}
    assert rebuilt.import_report["original_source"]["source_sha256"]==tin.import_report["source_sha256"]


@pytest.mark.parametrize("mode",["points","combined"])
def test_bare_mesh_and_incomplete_surveys_cannot_claim_requested_mode(tmp_path,mode):
    raw=TINModel(points=np.array([[0.,0.,0.],[10.,0.,0.],[0.,10.,0.]]),triangles=np.array([[0,1,2]]))
    with pytest.raises(TerrainImportError) as missing:rebuild_terrain_mode(raw,mode)
    assert missing.value.import_report["rebuild_error"]=="incomplete_survey_snapshot"
    source=survey(tmp_path);tin=load_terrain(source,terrain_options=OPTIONS);source.unlink()
    tin.measured_points=tin.measured_points[:-1]
    with pytest.raises(TerrainImportError):rebuild_terrain_mode(tin,mode)


def test_raw_snapshot_tamper_is_detected_and_never_averaged(tmp_path):
    source=survey(tmp_path);tin=load_terrain(source,terrain_options=OPTIONS);source.unlink()
    tin.measured_points[0,2]+=100.
    with pytest.raises(TerrainImportError,match="校验不一致"):rebuild_terrain_mode(tin,"points")


def test_rebuild_preserves_duplicate_max_point_priority_raw_source_and_records(tmp_path):
    source=survey(tmp_path,conflict=True);tin=load_terrain(source,terrain_options=OPTIONS)
    cache=tmp_path/"conflict.npz";save_terrain(tin,cache);source.unlink()
    points=rebuild_terrain_mode(cache,"points");rebuilt=rebuild_terrain_mode(points,"combined")
    assert rebuilt.import_report["duplicate_point_policy"]=="max"
    assert rebuilt.import_report["conflict_policy"]=="points_priority"
    assert rebuilt.import_report["duplicate_point_resolutions"][0]["adopted_elevation"]==3.
    assert len(rebuilt.measured_points)==6
    assert any(np.array_equal(v,[5.,5.,3.]) for v in rebuilt.points)
    assert rebuilt.source_contours==tin.source_contours
    assert rebuilt.import_report["conflict_resolutions"][0]["yielded_segment_indices"]==[1]
    assert len(rebuilt.constraint_edges)==2


def test_boundary_and_holes_survive_mode_rebuild_and_save_reopen(tmp_path):
    source=survey(tmp_path)
    options={**OPTIONS,"boundary":[(1,1),(9,1),(9,9),(1,9)],"holes":[[(4,4),(6,4),(6,6),(4,6)]]}
    tin=load_terrain(source,terrain_options=options);cache=tmp_path/"combined_clipped.npz";save_terrain(tin,cache);source.unlink()
    for mode in ("points","combined"):
        rebuilt=rebuild_terrain_mode(cache,mode)
        polygons=[Polygon(face[:,:2]) for face in rebuilt.points[rebuilt.triangles]]
        assert sum(p.area for p in polygons)==pytest.approx(60.)
        assert not any(p.intersection(Polygon(options["holes"][0])).area>1e-10 for p in polygons)
        assert rebuilt.import_report["boundary_report"]["hole_count"]==1
        other=tmp_path/f"{mode}.npz";save_terrain(rebuilt,other);loaded=load_terrain(other)
        assert loaded.import_report["terrain_mode"]==mode
        assert np.array_equal(loaded.points,rebuilt.points) and np.array_equal(loaded.triangles,rebuilt.triangles)
        assert loaded.constraint_edges==rebuilt.constraint_edges


def test_existing_legacy_complete_survey_snapshot_without_new_checksum_can_rebuild(tmp_path):
    source=survey(tmp_path);tin=load_terrain(source,terrain_options=OPTIONS)
    tin.import_report.pop("source_snapshot_sha256");tin.import_report.pop("terrain_options");source.unlink()
    rebuilt=rebuild_terrain_mode(tin,"points")
    assert rebuilt.import_report["terrain_mode"]=="points"
    assert rebuilt.import_report["mode_rebuild"]["snapshot_checksum_verified"] is False
    assert rebuilt.import_report["terrain_options"]["automatic_boundary"] is False


def test_already_loaded_cache_changed_before_rebuild_requires_reload(tmp_path):
    source=survey(tmp_path);tin=load_terrain(source,terrain_options=OPTIONS)
    cache=tmp_path/"approved.npz";save_terrain(tin,cache);loaded=load_terrain(cache);source.unlink()
    # This is a different valid snapshot, rather than a corrupt ZIP fixture.
    other=deepcopy(tin);other.import_report["another_snapshot"]=True;save_terrain(other,cache)
    with pytest.raises(TerrainImportError) as error:rebuild_terrain_mode(loaded,"points")
    assert error.value.import_report["rebuild_error"]=="snapshot_changed_since_load"


def test_cancelled_rebuild_has_no_mutations_or_output_files(tmp_path):
    source=survey(tmp_path);tin=load_terrain(source,terrain_options=OPTIONS)
    before=deepcopy(tin.import_report)
    with pytest.raises(InterruptedError):rebuild_terrain_mode(tin,"points",cancelled=lambda:True)
    assert tin.import_report==before
    assert list(tmp_path.glob("*.npz"))==[]
