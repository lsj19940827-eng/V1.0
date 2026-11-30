"""独立半空间相交复核直线、等断面真实地形样段；不调用 Rhino 算量实现。"""
from __future__ import annotations
import argparse
from itertools import combinations
import json
import math
from pathlib import Path
import time
import numpy as np
from scipy.spatial import ConvexHull, QhullError
from shapely.geometry import Polygon


def convex_volume(normals,limits):
    normals=np.asarray(normals,float);limits=np.asarray(limits,float)
    scale=np.linalg.norm(normals,axis=1);normals=normals/scale[:,None];limits=limits/scale
    triples=np.array(list(combinations(range(len(normals)),3)))
    matrix=normals[triples];rhs=limits[triples]
    selected=np.abs(np.linalg.det(matrix))>1e-11
    if not selected.any():return 0.0
    points=np.linalg.solve(matrix[selected],rhs[selected,:,None])[:,:,0]
    points=points[np.all(points@normals.T<=limits+1e-8,axis=1)]
    points=np.unique(np.round(points,9),axis=0)
    if len(points)<4:return 0.0
    try:return ConvexHull(points).volume
    except QhullError:return 0.0


def prism(ring,first,last,anchor):
    normal=np.array(first['tangent'][:2]);side=np.array(first['lateral'][:2]);origin=np.array(first['origin'][:2])-anchor[:2]
    end=np.array(last['origin'][:2])-anchor[:2]
    normals=[[normal[0],normal[1],0],[-normal[0],-normal[1],0]]
    limits=[normal@end,-normal@origin]
    for a,b in zip(ring,ring[1:]):
        dx,dz=b[0]-a[0],b[1]-a[1]
        normals.append([dz*side[0],dz*side[1],-dx])
        limits.append(dz*(a[0]+side@origin)-dx*(a[1]-anchor[2]))
    return normals,limits


def terrain_intersection(vertices,faces,base,planes,limits):
    total=0.0
    for triangle in vertices[faces]:
        # 所有顶点在同一外半空间时整片排除，否则以真实三角片的平面封顶。
        floor=triangle.copy();floor[:,2]=base
        bounds=np.vstack((triangle,floor))
        if np.any(np.all(bounds@np.asarray(planes).T>np.asarray(limits)+1e-8,axis=0)):continue
        a,b=triangle[1,:2]-triangle[0,:2],triangle[2,:2]-triangle[0,:2]
        if a[0]*b[1]-a[1]*b[0]<0:triangle=triangle[[0,2,1]]
        surface=np.linalg.solve(np.column_stack((triangle[:,:2],np.ones(3))),triangle[:,2])
        normals=list(planes)+[[-surface[0],-surface[1],1],[0,0,-1]]
        right=list(limits)+[surface[2],-base]
        for a,b in zip(triangle,np.roll(triangle,-1,axis=0)):
            dx,dy=b[0]-a[0],b[1]-a[1]
            normals.append([dy,-dx,0]);right.append(dy*a[0]-dx*a[1])
        total+=convex_volume(normals,right)
    return total


def verify(snapshot_path,mesh_path,output):
    start=time.perf_counter()
    data=json.loads(Path(snapshot_path).read_text(encoding='utf-8'))
    mesh=json.loads(Path(mesh_path).read_text(encoding='utf-8'))
    vertices=np.array(mesh['vertices'],float);faces=np.array(mesh.get('faces',mesh.get('triangles')),int)
    anchor=np.mean(vertices,axis=0);vertices-=anchor;base=data['settings']['base_z']-anchor[2]
    records=[]
    for asset in data['assets']:
        first,last=asset['geometry_sections'][0],asset['geometry_sections'][-1]
        assert all(np.allclose(s['tangent'],first['tangent']) and abs(s['origin'][2]-first['origin'][2])<1e-8 for s in asset['geometry_sections'])
        length=np.linalg.norm(np.array(last['origin'][:2])-first['origin'][:2])
        def inside(role):
            return sum(terrain_intersection(vertices,faces,base,*prism(ring,first,last,anchor)) for ring in first.get(role,[]))
        cut=inside('excavation');material=inside('measured');air=inside('open_air')
        if asset['section_type']=='circular_culvert':
            # 本复核条件要求圆管完整埋在原地面内；用包围矩形与地形相交体积独立证明。
            radius=asset['outer_diameter']/2;z=first['origin'][2]
            box=[[-radius,z-radius],[radius,z-radius],[radius,z+radius],[-radius,z+radius],[-radius,z-radius]]
            buried=terrain_intersection(vertices,faces,base,*prism(box,first,last,anchor))
            assert abs(buried-4*radius*radius*length)<0.001,'管外包未完全埋入，不能使用全圆面积扣除'
            permanent=math.pi*radius**2*length
        else:permanent=inside('permanent')
        backfill=cut-material-permanent-air
        embankment=0.0
        if first['target']:
            target=sum(Polygon(r).area*length for r in first['target'])
            target_ground=inside('target')
            p_total=sum(Polygon(r).area*length for r in first['permanent'])
            m_total=sum(Polygon(r).area*length for r in first['measured'])
            embankment=target-target_ground-(p_total-permanent)-(m_total-material)
        record={'asset_id':asset['asset_id'],'cut_volume':cut,'backfill_volume':backfill,
                'embankment_volume':embankment,'fill_volume':backfill+embankment}
        records.append(record);print(json.dumps(record,ensure_ascii=False),flush=True)
    result={'method':'independent_triangle_prisms_halfspace_intersection_and_analytic_circle',
            'test_only':True,'rows':records,'elapsed_seconds':time.perf_counter()-start,
            'totals':{k:sum(r[k] for r in records) for k in ('cut_volume','backfill_volume','embankment_volume','fill_volume')}}
    Path(output).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('snapshot');parser.add_argument('mesh');parser.add_argument('output')
    args=parser.parse_args();verify(args.snapshot,args.mesh,args.output)
