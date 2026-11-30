# -*- coding: utf-8 -*-
"""将 AutoCAD 导出的真实等高线裁为小样段，保留来源及边界插值依据。"""
from pathlib import Path
from collections import Counter
import argparse
import hashlib
import json
import math
import sys

ROOT=Path(__file__).resolve().parents[3]
OUTPUT=ROOT/"integrations/rhino8/test_output/terrain_extract"
BBOX=(624257.633573,3481152.485456,624635.746038,3481839.099013)
SOURCE_HASH="317f7b0889bed9d4104f6367c241982651b316e92522462fbaa1f31b54856aec"


def clip_segment(a,b):
    """按源直线段参数裁剪，边界点高程只能由真实源段线性求得。"""
    low,high=0.0,1.0
    dx,dy=b[0]-a[0],b[1]-a[1]
    for p,q in ((-dx,a[0]-BBOX[0]),(dx,BBOX[2]-a[0]),(-dy,a[1]-BBOX[1]),(dy,BBOX[3]-a[1])):
        if abs(p)<1e-15:
            if q<0:return None
        elif p<0:
            low=max(low,q/p)
        else:
            high=min(high,q/p)
        if low>high:return None
    if high-low<=1e-12:return None
    return ([a[k]+low*(b[k]-a[k]) for k in range(3)],
            [a[k]+high*(b[k]-a[k]) for k in range(3)],low,high)


def main():
    global BBOX
    parser=argparse.ArgumentParser()
    parser.add_argument("--bbox",nargs=4,type=float,default=BBOX)
    parser.add_argument("--stem",default="terrain_source_subset")
    args=parser.parse_args();BBOX=tuple(args.bbox)
    source=next((ROOT/"联动rhino8的测试文件").glob("*.dwg"))
    if hashlib.sha256(source.read_bytes()).hexdigest()!=SOURCE_HASH:
        raise RuntimeError("原图未与提取前摘要一致，禁止继续处理")
    raw=[json.loads(line) for line in (OUTPUT/"raw_entities.jsonl").read_text(encoding="gb18030").splitlines() if line]
    features=[]
    for entity in raw:
        if entity["layer"] not in {"SQX","JQX"}:continue
        if any(abs(b)>1e-12 for b in entity["bulges"]):
            raise RuntimeError("等高线存在圆弧，禁止按直线冒充")
        original=entity["points"]
        if max(p[2] for p in original)-min(p[2] for p in original)>1e-8:
            raise RuntimeError("指定等高线不等高，须单独检查")
        segments=list(zip(original,original[1:]))
        if entity["flags"]&1 and original[-1]!=original[0]:segments.append((original[-1],original[0]))
        runs=[];current=[];provenance=[]
        for index,(a,b) in enumerate(segments):
            clipped=clip_segment(a,b)
            if clipped is None:
                if len(current)>1:runs.append((current,provenance))
                current=[];provenance=[];continue
            p,q,t0,t1=clipped
            first_meta={"source_segment_index":index,"fraction":t0,"source_start":a,"source_end":b}
            last_meta={"source_segment_index":index,"fraction":t1,"source_start":a,"source_end":b}
            if current and math.dist(current[-1],p)>1e-7:
                runs.append((current,provenance));current=[];provenance=[]
            if not current:current=[p];provenance=[first_meta]
            if math.dist(current[-1],q)>1e-8:
                current.append(q);provenance.append(last_meta)
        if len(current)>1:runs.append((current,provenance))
        for run,origin in runs:
            features.append({"source_handle":entity["handle"],"source_layer":entity["layer"],
                "source_type":entity["type"],"source_elevation":original[0][2],
                "points":run,"vertex_provenance":origin})
    unique={}
    for feature in features:
        for point in feature["points"]:
            key=(round(point[0],8),round(point[1],8))
            if key in unique and abs(unique[key][2]-point[2])>1e-7:
                raise RuntimeError("相同平面坐标存在冲突等高线高程")
            unique[key]=point
    points=list(unique.values())
    payload={"schema_version":"terrain_source_v1","test_region_only":True,
        "source":{"path":str(source),"sha256":SOURCE_HASH,"extractor":"AutoCAD2020 accoreconsole entget WCS",
            "layers":["SQX","JQX"],"units":"assumed_m_from_project_coordinates_not_verified_DWG_INSUNITS",
            "integrity_note":"后台退出时原图曾被AutoCAD重写；已由提取前SHA256完全匹配副本恢复，最终核验一致。"},
        "bbox_xy":list(BBOX),"points":points,"breaklines":[f["points"] for f in features],
        "features":features,"boundary":None,"holes":[],
        "clipping_note":"保留框内全部原顶点；仅边界交点按来源直线段参数插值，未抽稀、未改高程、未引入虚构地形。"}
    (OUTPUT/(args.stem+".json")).write_text(json.dumps(payload,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    import ezdxf
    doc=ezdxf.new("R2013");doc.units=6;msp=doc.modelspace()
    for layer in ("SQX","JQX"):
        doc.layers.add(layer)
    for feature in features:
        entity=msp.add_polyline3d(feature["points"],dxfattribs={"layer":feature["source_layer"]})
        if "QX_SOURCE" not in doc.appids:doc.appids.add("QX_SOURCE")
        entity.set_xdata("QX_SOURCE",[(1000,feature["source_handle"]),(1000,SOURCE_HASH)])
    doc.saveas(OUTPUT/(args.stem+".dxf"))
    summary={"source_sha256":SOURCE_HASH,"source_restored_and_verified":True,"raw_entities":len(raw),
        "contour_runs":len(features),"source_contour_handles":len(set(f["source_handle"] for f in features)),
        "unique_points":len(points),"z_min":min(p[2] for p in points),"z_max":max(p[2] for p in points),
        "layers":dict(Counter(f["source_layer"] for f in features)),"bbox_xy":list(BBOX)}
    (OUTPUT/(args.stem+"_manifest.json")).write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(summary,ensure_ascii=False))


if __name__=="__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
