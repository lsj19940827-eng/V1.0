"""Prepare an unmodified GCD/JQX/SQX entity subset for import benchmarks.

Unlike the production terrain cleaner, this diagnostic only erases entities
on other model-space layers. It preserves labels, circles, block references,
polyline widths, original Z coordinates and handles. It reads a temporary
copy of the source and never opens the user's drawing for writing.

Example (project Python environment)::

    python tools/prepare_terrain_layer_subset.py --source survey.dwg \
        --output outputs/subset/survey_three_layers

``--output`` is a new filename prefix. By default it produces only .dwg and
.evidence.json, with mandatory native saved/reopened exact geometry checks.
Existing outputs are rejected. Preparation time is not an import benchmark
result. ``--no-dwg-only`` explicitly requests an additional strict DXF
diagnostic; that output must pass the same native exact preservation check
before the operation can pass. Requested drawings use source version/units.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


NATIVE_SOURCE = r'''
using System;
using System.IO;
using System.Text;
using System.Collections.Generic;
using System.Globalization;
using System.Security.Cryptography;
using System.Web.Script.Serialization;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Autodesk.AutoCAD.Runtime;
[assembly: CommandClass(typeof(QxOriginalLayerSubset))]
public class QxOriginalLayerSubset {
    static readonly CultureInfo Invariant = CultureInfo.InvariantCulture;
    static bool Selected(string name) {
        return String.Equals(name,"GCD",StringComparison.OrdinalIgnoreCase) ||
            String.Equals(name,"JQX",StringComparison.OrdinalIgnoreCase) ||
            String.Equals(name,"SQX",StringComparison.OrdinalIgnoreCase);
    }
    static string Number(double x) { return x.ToString("R", Invariant); }
    static string Value(object value) {
        if(value==null) return "null";
        if(value is double) return Number((double)value);
        if(value is Point3d) { var p=(Point3d)value; return Number(p.X)+","+Number(p.Y)+","+Number(p.Z); }
        if(value is Point2d) { var p=(Point2d)value; return Number(p.X)+","+Number(p.Y); }
        if(value is Vector3d) { var p=(Vector3d)value; return Number(p.X)+","+Number(p.Y)+","+Number(p.Z); }
        if(value is Scale3d) { var p=(Scale3d)value; return Number(p.X)+","+Number(p.Y)+","+Number(p.Z); }
        return Convert.ToString(value, Invariant);
    }
    static void Properties(StringBuilder text, object obj, string prefix, string names) {
        foreach(string name in names.Split(' ')) {
            var p=obj.GetType().GetProperty(name);
            if(p==null || p.GetIndexParameters().Length!=0) continue;
            try { var value=p.GetValue(obj,null); text.Append(prefix+name+"="+Value(value)+"\n"); }
            catch(System.Exception e) { throw new InvalidOperationException("Cannot audit "+obj.GetType().Name+"."+name,e); }
        }
    }
    static string Geometry(Entity e, Transaction tr) {
        var s=new StringBuilder();
        s.Append(e.GetType().FullName+"\n");
        Properties(s,e,"","LineWeight LinetypeScale Thickness Normal Elevation Position Center Radius StartPoint EndPoint StartAngle EndAngle MajorAxis MinorAxis RadiusRatio StartParam EndParam Closed Rotation ScaleFactors TextString Height WidthFactor Oblique HorizontalMode VerticalMode AlignmentPoint IsDefaultAlignment Location Contents TextHeight Width Attachment ExplodeType KnotParameterization Degree IsRational IsPeriodic IsClosed");
        var lw=e as Polyline;
        if(lw!=null) {
            // ConstantWidth throws eInvalidInput for legitimate variable-width
            // polylines. Audit every vertex's actual start/end widths instead.
            s.Append("lw.vertices="+lw.NumberOfVertices+"\n");
            for(int i=0;i<lw.NumberOfVertices;i++)
                s.Append("vertex="+Value(lw.GetPoint3dAt(i))+";bulge="+Number(lw.GetBulgeAt(i))+";startWidth="+Number(lw.GetStartWidthAt(i))+";endWidth="+Number(lw.GetEndWidthAt(i))+"\n");
        }
        var p2=e as Polyline2d;
        if(p2!=null) {
            Properties(s,p2,"p2.","PolyType DefaultStartWidth DefaultEndWidth");
            foreach(ObjectId id in p2) {
                var v=(Vertex2d)tr.GetObject(id,OpenMode.ForRead);
                Properties(s,v,"p2.vertex.","Position Bulge StartWidth EndWidth VertexType TangentUsed Tangent");
            }
        }
        var p3=e as Polyline3d;
        if(p3!=null) {
            Properties(s,p3,"p3.","PolyType");
            foreach(ObjectId id in p3) Properties(s,tr.GetObject(id,OpenMode.ForRead),"p3.vertex.","Position VertexType");
        }
        var spline=e as Spline;
        if(spline!=null) {
            s.Append("control.count="+spline.NumControlPoints+"\n");
            for(int i=0;i<spline.NumControlPoints;i++) s.Append("control="+Value(spline.GetControlPointAt(i))+"\n");
            // Confirmed against the installed SDK metadata: NurbsData exposes
            // GetKnots()/GetWeights(), rather than Spline properties.
            var nurbs=spline.NurbsData;
            foreach(double value in nurbs.GetKnots()) s.Append("knot="+Number(value)+"\n");
            foreach(double value in nurbs.GetWeights()) s.Append("weight="+Number(value)+"\n");
            for(int i=0;i<spline.NumFitPoints;i++) s.Append("fit="+Value(spline.GetFitPointAt(i))+"\n");
        }
        var block=e as BlockReference;
        if(block!=null) {
            // Preserve the original definition name and every attribute value/XYZ.
            var definition=(BlockTableRecord)tr.GetObject(block.BlockTableRecord,OpenMode.ForRead);
            s.Append("block.name="+definition.Name+"\n");
            foreach(ObjectId id in block.AttributeCollection) {
                var a=tr.GetObject(id,OpenMode.ForRead);
                Properties(s,a,"attribute.","Tag TextString Position AlignmentPoint Rotation Height WidthFactor Oblique Normal");
            }
        }
        return s.ToString();
    }
    static string Hash(string text) {
        using(var sha=SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(text))).Replace("-","").ToLowerInvariant();
    }
    class Snapshot {
        public SortedDictionary<string,string> Entities=new SortedDictionary<string,string>(StringComparer.Ordinal);
        public SortedDictionary<string,int> Counts=new SortedDictionary<string,int>(StringComparer.Ordinal);
        public SortedDictionary<string,int> Layers=new SortedDictionary<string,int>(StringComparer.Ordinal);
        public int AllCount;
        public int Units;
        public string Version;
    }
    static Snapshot Inspect(Database db) {
        var result=new Snapshot(); result.Units=(int)db.Insunits; result.Version=db.OriginalFileVersion.ToString();
        using(var tr=db.TransactionManager.StartTransaction()) {
            var table=(BlockTable)tr.GetObject(db.BlockTableId,OpenMode.ForRead);
            var model=(BlockTableRecord)tr.GetObject(table[BlockTableRecord.ModelSpace],OpenMode.ForRead);
            foreach(ObjectId id in model) {
                var entity=tr.GetObject(id,OpenMode.ForRead) as Entity; if(entity==null) continue;
                result.AllCount++; if(!result.Layers.ContainsKey(entity.Layer)) result.Layers[entity.Layer]=0; result.Layers[entity.Layer]++;
                if(!Selected(entity.Layer)) continue;
                string kind=entity.GetRXClass().DxfName;
                string key=entity.Layer+"/"+kind;
                if(!result.Counts.ContainsKey(key)) result.Counts[key]=0; result.Counts[key]++;
                result.Entities.Add(entity.Handle.ToString(), kind+"\n"+entity.Layer+"\n"+Hash(Geometry(entity,tr)));
            }
            tr.Commit();
        }
        return result;
    }
    static string Digest(Snapshot snapshot) {
        var s=new StringBuilder(); foreach(var pair in snapshot.Entities) s.Append(pair.Key+"\n"+pair.Value+"\n"); return Hash(s.ToString());
    }
    static Dictionary<string,object> Describe(Snapshot snapshot) {
        return new Dictionary<string,object> {
            {"modelspace_entity_count",snapshot.AllCount}, {"selected_entity_count",snapshot.Entities.Count},
            {"modelspace_layers",snapshot.Layers}, {"selected_layer_type_counts",snapshot.Counts},
            {"source_insunits",snapshot.Units}, {"native_file_version",snapshot.Version},
            {"handle_type_layer_geometry_sha256",Digest(snapshot)}
        };
    }
    static Dictionary<string,object> Compare(Snapshot original, Snapshot subset) {
        var missing=new List<string>(); var changed=new List<string>(); var extra=new List<string>();
        foreach(var pair in original.Entities) {
            string value; if(!subset.Entities.TryGetValue(pair.Key,out value)) missing.Add(pair.Key);
            else if(value!=pair.Value) changed.Add(pair.Key);
        }
        foreach(var pair in subset.Entities) if(!original.Entities.ContainsKey(pair.Key)) extra.Add(pair.Key);
        bool only=true; foreach(var layer in subset.Layers.Keys) if(!Selected(layer)) only=false;
        var result=Describe(subset);
        result["missing_original_handles"]=missing; result["changed_type_layer_geometry_handles"]=changed; result["extra_handles"]=extra;
        result["only_requested_modelspace_layers"]=only;
        result["passed"]=only && original.Entities.Count>0 && missing.Count==0 && changed.Count==0 && extra.Count==0 && subset.Units==original.Units;
        return result;
    }
    [CommandMethod("QXORIGINALLAYERSUBSET",CommandFlags.Session)] public void Run() {
        var json=new JavaScriptSerializer(); json.MaxJsonLength=Int32.MaxValue;
        var cfg=json.Deserialize<Dictionary<string,string>>(File.ReadAllText(Environment.GetEnvironmentVariable("QX_SUBSET_CONFIG"),Encoding.UTF8));
        var report=new Dictionary<string,object>();
        try {
            Snapshot source; DwgVersion version; bool dwgOnly=cfg.ContainsKey("dwg_only") && cfg["dwg_only"]=="1";
            using(var db=new Database(false,true)) {
                db.ReadDwgFile(cfg["source"],FileOpenMode.OpenForReadAndReadShare,true,""); db.CloseInput(true);
                source=Inspect(db); version=db.OriginalFileVersion;
                report["original"]=Describe(source); report["saved_dwg_version"]=version.ToString();
                report["explicit_requested_outputs"]=dwgOnly ? new string[]{"dwg"} : new string[]{"dwg","dxf"};
                if(!dwgOnly) report["saved_dwg_and_dxf_version"]=version.ToString();
                if(source.Entities.Count==0) throw new InvalidOperationException("No GCD/JQX/SQX model-space entities found.");
                using(var tr=db.TransactionManager.StartTransaction()) {
                    var table=(BlockTable)tr.GetObject(db.BlockTableId,OpenMode.ForRead);
                    var model=(BlockTableRecord)tr.GetObject(table[BlockTableRecord.ModelSpace],OpenMode.ForRead);
                    foreach(ObjectId id in model) {
                        var entity=tr.GetObject(id,OpenMode.ForRead) as Entity;
                        if(entity!=null && !Selected(entity.Layer)) { entity.UpgradeOpen(); entity.Erase(); }
                    }
                    tr.Commit();
                }
                // No purge, cloning, exploding, point conversion, layer rename or width edits.
                db.SaveAs(cfg["dwg"],version);
                if(!dwgOnly) db.DxfOut(cfg["dxf"],16,version);
            }
            using(var db=new Database(false,true)) {
                db.ReadDwgFile(cfg["dwg"],FileOpenMode.OpenForReadAndReadShare,true,""); db.CloseInput(true);
                var check=Compare(source,Inspect(db)); report["dwg_reopen"]=check;
                if(!(bool)check["passed"]) throw new InvalidOperationException("DWG reopen preservation check failed.");
            }
            if(!dwgOnly) {
                using(var db=new Database(false,true)) {
                    db.DxfIn(cfg["dxf"],cfg["dxf_log"]); var check=Compare(source,Inspect(db)); report["dxf_reopen"]=check;
                    if(!(bool)check["passed"]) throw new InvalidOperationException("DXF reopen preservation check failed.");
                }
            }
            report["passed"]=true;
        } catch(System.Exception e) { report["passed"]=false; report["error"]=e.ToString(); }
        File.WriteAllText(cfg["report"],json.Serialize(report),new UTF8Encoding(false));
    }
}
'''


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def prepare(source: Path, output: Path, core_console: Path | None = None, *, dwg_only: bool = True) -> dict:
    """Create requested copies and native saved/reopened preservation evidence."""
    source, output = source.resolve(), output.resolve()
    if source.suffix.lower() != ".dwg" or not source.is_file():
        raise ValueError("--source must be an existing DWG drawing")
    if output.suffix.lower() in {".dwg", ".dxf"}:
        output = output.with_suffix("")
    dwg, dxf = Path(str(output) + ".dwg"), Path(str(output) + ".dxf")
    evidence = Path(str(output) + ".evidence.json")
    targets = (dwg, evidence) if dwg_only else (dwg, dxf, evidence)
    for target in targets:
        if target == source or target.exists():
            raise FileExistsError(f"Refusing to overwrite an existing or source file: {target}")
    preprocessor = importlib.import_module("土石方计算.io.terrain_preprocessor")
    core = Path(core_console) if core_console else preprocessor.find_autocad_core()
    core = core.resolve()
    if not core.is_file():
        raise FileNotFoundError(core)
    csc = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not csc.is_file():
        raise FileNotFoundError(csc)
    before = _hash(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    receipt = {"schema_version": 1, "purpose": "original_entities_three_layer_import_benchmark_input",
               "source": str(source), "source_sha256_before": before,
               "requested_layers": ["GCD", "JQX", "SQX"],
               "explicit_requested_outputs": ["dwg"] if dwg_only else ["dwg", "dxf"],
               "operations": ["copy_source", "erase_other_modelspace_layers", "native_save_and_reopen_audit"],
               "core_console": str(core), "created_utc": datetime.now(timezone.utc).isoformat(),
               "geometry_audit": "per original handle: type, exact layer, XYZ, curve vertices/bulges/widths, "
                                 "spline controls/knots, block insert/attributes, text geometry/content",
               "polyline_width_audit": "every vertex GetStartWidthAt/GetEndWidthAt; ConstantWidth is not read "
                                       "because it is undefined for variable-width polylines (eInvalidInput)",
               "helper_sha256": hashlib.sha256(NATIVE_SOURCE.encode("utf-8")).hexdigest()}
    try:
        with tempfile.TemporaryDirectory(prefix="qx-original-layer-subset-", ignore_cleanup_errors=True) as temp:
            working = Path(temp)
            helper, dll = working / "QxOriginalLayerSubset.cs", working / "QxOriginalLayerSubset.dll"
            helper.write_text(NATIVE_SOURCE, encoding="utf-8")
            compile_log = working / "compile.log"
            status = preprocessor._run(
                [csc, "/nologo", "/target:library", "/platform:x64", f"/out:{dll}",
                 f"/reference:{core.parent / 'acdbmgd.dll'}", f"/reference:{core.parent / 'accoremgd.dll'}",
                 "/reference:System.Web.Extensions.dll", helper],
                cwd=working, env=os.environ.copy(), log=compile_log, token=None, timeout=60)
            if status:
                raise RuntimeError("Native subset helper compilation failed: " + compile_log.read_text(errors="replace")[-5000:])
            copied = working / "source.dwg"
            shutil.copyfile(source, copied)
            if _hash(copied) != before:
                raise RuntimeError("Source changed while the temporary input copy was being made")
            candidates = [core.parent / "Drawing1.dwg", *sorted((core.parent / "Sample").glob("**/*.dwt"))]
            starter = next((path for path in candidates if path.is_file()), copied)
            host = working / "host.dwg"
            shutil.copyfile(starter, host)
            host.chmod(stat.S_IWRITE | stat.S_IREAD)
            config, report = working / "config.json", working / "native-report.json"
            _write_json(config, {"source": str(copied), "dwg": str(dwg), "dxf": str(dxf),
                                 "report": str(report), "dxf_log": str(working / "dxf-in.log"),
                                 "dwg_only": "1" if dwg_only else "0"})
            script = working / "run.scr"
            script.write_text('(setq qx_subset_trustedpaths (getvar "TRUSTEDPATHS"))\n'
                              '(setvar "TRUSTEDPATHS" (strcat qx_subset_trustedpaths ";" (getenv "QX_SUBSET_HELPER_DIR")))\n'
                              '(command "_NETLOAD" (getenv "QX_SUBSET_DLL"))\n'
                              '(setvar "TRUSTEDPATHS" qx_subset_trustedpaths)\nQXORIGINALLAYERSUBSET\n_QUIT\n', encoding="ascii")
            env = os.environ.copy()
            env.update(QX_SUBSET_CONFIG=str(config), QX_SUBSET_DLL=str(dll), QX_SUBSET_HELPER_DIR=str(working))
            profile_key = hashlib.sha256(str(core).encode("utf-8")).hexdigest()[:16]
            profile = Path(tempfile.gettempdir()) / "qx-cad-profiles-v1" / profile_key
            profile.mkdir(parents=True, exist_ok=True)
            receipt["isolated_profile_path"] = str(profile)
            status = preprocessor._run(
                [core, "/i", host, "/s", script, "/l", "en-US", "/isolate", "QxSurvey" + profile_key, profile],
                cwd=working, env=env, log=working / "autocad.log", token=None, timeout=900, completion_file=report)
            if not report.is_file():
                details = (working / "autocad.log").read_text(errors="replace")[-4000:]
                raise RuntimeError(f"Native subset preparation did not finish ({status}): {details}")
            receipt["native"] = json.loads(report.read_text(encoding="utf-8-sig"))
            if status or not receipt["native"].get("passed"):
                raise RuntimeError("Native subset preservation failed: " + receipt["native"].get("error", str(status)))
            requested_outputs = (("dwg", dwg),) if dwg_only else (("dwg", dwg), ("dxf", dxf))
            for name, path in requested_outputs:
                receipt[name] = {"path": str(path), "bytes": path.stat().st_size, "sha256": _hash(path)}
            receipt["passed"] = True
    except BaseException as error:
        receipt["passed"] = False
        receipt["error"] = str(error)
        raise
    finally:
        receipt["source_sha256_after"] = _hash(source)
        receipt["source_bytes"] = source.stat().st_size
        receipt["source_unchanged"] = receipt["source_sha256_after"] == before
        receipt["preparation_seconds_excluded_from_import_benchmark"] = time.perf_counter() - started
        if not receipt["source_unchanged"]:
            receipt["passed"] = False
            receipt["error"] = "Source bytes changed during preparation"
        _write_json(evidence, receipt)
    if not receipt["passed"]:
        raise RuntimeError(receipt["error"])
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", type=Path, required=True, help="Read-only original DWG drawing")
    parser.add_argument("--output", type=Path, required=True, help="New filename prefix; no existing output may be overwritten")
    parser.add_argument("--core-console", type=Path, help="Optional AutoCAD 2020-2024 accoreconsole.exe")
    parser.add_argument("--dwg-only", action=argparse.BooleanOptionalAction, default=True,
                        help="Default: create and verify only DWG; --no-dwg-only also requests a strict native exact DXF diagnostic")
    args = parser.parse_args()
    try:
        receipt = prepare(args.source, args.output, args.core_console, dwg_only=args.dwg_only)
    except Exception as error:
        print(json.dumps({"event": "subset_failed", "error": str(error)}, ensure_ascii=False), flush=True)
        return 1
    print(json.dumps({"event": "subset_prepared", **receipt}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
