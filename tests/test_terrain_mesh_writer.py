"""Real saved-file precision and atomicity controls for .NET float64 append."""
from pathlib import Path
import hashlib
import os
import subprocess
import numpy as np
import pytest
from tools.terrain_mesh_reader.reader import HELPER, read_mesh
from tools.terrain_mesh_reader.writer import append_meshes

pytestmark = pytest.mark.skipif(os.name != 'nt' or not HELPER.is_file(), reason='Bundled Windows OpenNURBS helper required')


def fixture_source(tmp_path):
    source = tmp_path/'original.3dm'
    subprocess.run([str(HELPER), '--write-precision-control', str(source)], check=True)
    vertices = np.array([[624500.0000123456,3481500.00004321,410.123456789],
                         [624503.0000123456,3481500.00004321,410.123456789],
                         [624500.0000123456,3481504.00004321,410.123456789],
                         [624500.0000123456,3481500.00004321,415.123456789]],dtype=np.float64)
    faces = np.array([[0,2,1],[0,1,3],[0,3,2],[1,2,3]],dtype=np.int64)
    return source, vertices, faces


def test_exact_double_mesh_append_preserves_full_original_and_all_attributes(tmp_path):
    import rhino3dm
    source,vertices,faces=fixture_source(tmp_path)
    source_hash=hashlib.sha256(source.read_bytes()).hexdigest()
    before_points,before_faces,_=read_mesh(source)
    metadata=append_meshes(source,tmp_path/'saved.3dm',[
        {'vertices':vertices,'faces':faces,'name':'精确挖方','layer':'TEST · 挖方','color':(210,65,45,255),
         'user_strings':{'qx_role':'excavation','qx_input_hash':'writer_control','qx_test_only':'True','qx_volume_m3':'10'}},
        {'vertices':vertices+np.array([20,0,0]),'faces':faces,'name':'精确回填','layer':'TEST · 挖方',
         'user_strings':{'qx_role':'backfill','qx_input_hash':'writer_control','qx_test_only':'True','qx_volume_m3':'10'}}],
        document_strings={'input_hash':'writer_control','excavation_volume':'10','backfill_volume':'10','test_only':'True'})
    assert metadata['passed'] and metadata['original_mesh_count']==1
    assert metadata['source_sha256']==source_hash==hashlib.sha256(source.read_bytes()).hexdigest()
    assert metadata['original_object_ids_preserved']
    for index,expected in enumerate([before_points,vertices,vertices+np.array([20,0,0])]):
        points,saved_faces,info=read_mesh(tmp_path/'saved.3dm',mesh_index=index)
        assert np.array_equal(points,expected)
        assert np.array_equal(saved_faces,before_faces if index==0 else faces)
        assert info['double_precision_vertices']
    model=rhino3dm.File3dm.Read(str(tmp_path/'saved.3dm'))
    meshes=[o for o in model.Objects if isinstance(o.Geometry,rhino3dm.Mesh)]
    assert meshes[1].Geometry.IsClosed and meshes[2].Geometry.IsClosed
    assert meshes[1].Attributes.GetUserString('qx_input_hash')=='writer_control'
    assert meshes[1].Attributes.GetUserString('qx_volume_m3')=='10'
    assert model.Strings['test_only']=='True'


def test_open_mesh_fails_without_changing_source_or_existing_target(tmp_path):
    source,vertices,faces=fixture_source(tmp_path)
    target=tmp_path/'existing.3dm';target.write_bytes(b'preserve existing output')
    source_hash=hashlib.sha256(source.read_bytes()).hexdigest()
    with pytest.raises(ValueError,match='mesh is open'):
        append_meshes(source,target,[{'vertices':vertices,'faces':faces[:-1]}])
    assert target.read_bytes()==b'preserve existing output'
    assert hashlib.sha256(source.read_bytes()).hexdigest()==source_hash
    assert not list(tmp_path.glob('*-append-*.3dm'))


def test_invalid_indices_and_source_overwrite_are_rejected(tmp_path):
    source,vertices,faces=fixture_source(tmp_path)
    with pytest.raises(ValueError,match='must not overwrite'):
        append_meshes(source,source,[{'vertices':vertices,'faces':faces}])
    wrong=faces.copy();wrong[0,0]=len(vertices)
    with pytest.raises(ValueError,match='valid integer triangle'):
        append_meshes(source,tmp_path/'bad.3dm',[{'vertices':vertices,'faces':wrong}])
    assert not (tmp_path/'bad.3dm').exists()


def test_new_metre_document_and_cancel_preserve_existing_output(tmp_path):
    _source,vertices,faces=fixture_source(tmp_path)
    target=tmp_path/'new.3dm'
    metadata=append_meshes(None,target,[{'vertices':vertices,'faces':faces}])
    assert metadata['original_object_count']==0 and metadata['original_mesh_count']==0
    points,triangles,_=read_mesh(target)
    assert np.array_equal(points,vertices) and np.array_equal(triangles,faces)
    previous=target.read_bytes()
    with pytest.raises(RuntimeError,match='cancelled'):
        append_meshes(None,target,[{'vertices':vertices,'faces':faces}],cancelled=lambda:True)
    assert target.read_bytes()==previous


@pytest.mark.parametrize('defect', ['unoriented', 'four_halfedge_shared_edge'])
def test_closed_but_invalid_index_topology_is_rejected_without_replacing_target(tmp_path, defect):
    source, vertices, faces = fixture_source(tmp_path)
    if defect == 'unoriented':
        faces = faces.copy()
        faces[0] = faces[0, ::-1]
    else:
        vertices = np.array([[0.,0.,0.], [1.,0.,0.], [0.,1.,0.], [0.,0.,1.],
                             [0.,-1.,0.], [0.,0.,-1.]])
        other = np.array([0, 1, 4, 5])[faces]
        faces = np.concatenate([faces, other])
    target = tmp_path/'keep.3dm'
    target.write_bytes(b'keep existing model')
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match='closed oriented index manifold'):
        append_meshes(source, target, [{'vertices': vertices, 'faces': faces}])
    assert target.read_bytes() == b'keep existing model'
    assert hashlib.sha256(source.read_bytes()).hexdigest() == source_hash
