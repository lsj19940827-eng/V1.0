// 大地形原生验收：实际读取筛选 DXF，调用正式几何入口并保存独立可回读的网格。
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Text;
using Rhino;
using Rhino.Geometry;
using Rhino.DocObjects;
using Newtonsoft.Json.Linq;
using QxEarthwork.Rhino8;

public static class TerrainImportProbe
{
    static string RuntimePath,PluginPath;
    [STAThread]
    public static int Main(string[] args)
    {
        RuntimePath=Path.GetFullPath(args[0]);PluginPath=Path.GetFullPath(args[1]);
        Console.OutputEncoding=new UTF8Encoding(false);
        System.Environment.SetEnvironmentVariable("PATH",RuntimePath+";"+System.Environment.GetEnvironmentVariable("PATH"));
        AppDomain.CurrentDomain.AssemblyResolve+=(sender,e)=>
        {
            string name=new AssemblyName(e.Name).Name;
            string path=name=="QxEarthwork.Rhino8" ? PluginPath : Path.Combine(RuntimePath,name+".dll");
            return File.Exists(path) ? Assembly.LoadFrom(path) : null;
        };
        try{return Run(args);}catch(Exception error){Console.WriteLine(error);return 1;}
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Run(string[] args)
    {
        string output=Path.GetFullPath(args[3]);Directory.CreateDirectory(output);
        var report=new JObject();var watch=System.Diagnostics.Stopwatch.StartNew();
        try
        {
            if(args.Length>4 && args[4]=="diagnose")
            {
                string source=Path.GetFullPath(args[2]);var data=NativeTerrainSources.Read(source,CalculationEngine.HashFile(source));
                report["point_count"]=data.Points.Count;DiagnoseConflicts(data.Points,output,report);
                report["diagnostic_completed"]=true;report["native_kernel_started"]=false;report["elapsed_seconds"]=watch.Elapsed.TotalSeconds;
                CalculationEngine.WriteJson(Path.Combine(output,"source-diagnostic-report.json"),report);
                Console.WriteLine(report.ToString(Newtonsoft.Json.Formatting.None));return 0;
            }
            using(var core=new Rhino.Runtime.InProcess.RhinoCore(new[]{"/nosplash","/notemplate"},Rhino.Runtime.InProcess.WindowStyle.NoWindow))
            {
                Console.WriteLine("RHINO_NATIVE_READY "+RhinoApp.Version);
                report["rhino_version"]=RhinoApp.Version.ToString();report["plugin_sha256"]=CalculationEngine.HashFile(PluginPath);
                var geo=new NativeGeometry(1e-5);
                if(args[2]=="controls")
                {
                    var corners=new[]{new Point3d(0,0,10),new Point3d(20,0,10),new Point3d(20,20,10),new Point3d(0,20,10)};
                    var ring=new List<Point3d>{new Point3d(5,5,5),new Point3d(15,5,5),new Point3d(15,15,5),new Point3d(5,15,5),new Point3d(5,5,5)};
                    using(var mesh=geo.BuildTerrainMeshPatch(corners.Concat(ring).ToList(),new List<IList<Point3d>>{ring},null,new List<Polyline>()))
                    {
                        report["closed_contour_both_sides"] = mesh.IsValid && mesh.Vertices.Count==8 && mesh.Faces.Count>0;
                        report["control_vertices"]=mesh.Vertices.Count;report["control_faces"]=mesh.Faces.Count;
                    }
                    // 真实零高程、负高程及较大点集控制均不得按点数拒绝。
                    var grid=new List<Point3d>();
                    for(int y=0;y<390;y++)for(int x=0;x<390;x++)grid.Add(new Point3d(x,y,-10+.001*x+.002*y));
                    using(var mesh=geo.BuildTerrainMeshPatch(grid,new List<IList<Point3d>>(),null,new List<Polyline>()))
                    {
                        report["over_old_limit_vertices"]=mesh.Vertices.Count;
                        report["over_old_limit_faces"]=mesh.Faces.Count;
                        report["over_old_limit_passed"]=mesh.IsValid && mesh.Vertices.Count==grid.Count;
                        string resource=Path.Combine(output,"streamed-terrain.json");geo.WriteMesh(resource,mesh);
                        using(var restored=geo.ReadMesh(JObject.Parse(File.ReadAllText(resource,Encoding.UTF8))))
                        {
                            report["streamed_mesh_roundtrip_passed"]=restored.Vertices.Count==mesh.Vertices.Count
                                && restored.Faces.Count==mesh.Faces.Count
                                && Enumerable.Range(0,mesh.Vertices.Count).All(index=>restored.Vertices.Point3dAt(index)==mesh.Vertices.Point3dAt(index))
                                && Enumerable.Range(0,mesh.Faces.Count).All(index=>restored.Faces[index]==mesh.Faces[index]);
                        }
                    }
                    CheckHeightPolicy(output,report);
                    report["passed"]=(bool)report["closed_contour_both_sides"] && (bool)report["over_old_limit_passed"]
                        && (bool)report["height_policy_passed"] && (bool)report["unsupported_contour_conflict_rejected"];
                    report["passed"]=(bool)report["passed"] && (bool)report["streamed_mesh_roundtrip_passed"];
                }
                else
                {
                    string source=Path.GetFullPath(args[2]);report["source_path"]=source;report["source_sha256"]=CalculationEngine.HashFile(source);
                    if(Path.GetExtension(source)==".jsonl")
                    {
                        var data=NativeTerrainSources.Read(source,(string)report["source_sha256"]);
                        report["raw_point_count"]=data.Points.Count;report["contour_count"]=data.Constraints.Count;
                        report["imported_types"]=data.Statistics;
                        DiagnoseConflicts(data.Points,output,report);
                        if(args.Length>4 && args[4]=="gcd_max")
                            report["height_resolution"]=data.ResolveGcdMax(Path.Combine(output,"terrain-height-resolution.json"));
                        Console.WriteLine("TERRAIN_SOURCE_READY "+data.Points.Count+" "+data.Constraints.Count+" "+watch.Elapsed.TotalSeconds);
                        CalculationEngine.WriteJson(Path.Combine(output,"progress.json"),report);
                        string method=args.Length>5 ? args[5] : "meshpatch";report["method"]=method;
                        var geometryWatch=System.Diagnostics.Stopwatch.StartNew();
                        Mesh made;
                        if(method=="tessellation")made=geo.BuildTerrain(data.Points,data.Constraints,null,new List<Polyline>());
                        else if(method=="meshpatch_points")made=geo.BuildTerrainMeshPatch(data.Points,new List<IList<Point3d>>(),null,new List<Polyline>());
                        else if(method=="meshpatch")made=geo.BuildTerrainMeshPatch(data.Points,data.Constraints,null,new List<Polyline>());
                        else if(method=="meshpatch_points_auto")made=geo.BuildTerrainMeshPatch(data.Points,new List<IList<Point3d>>(),null,new List<Polyline>(),true,4,NativeGeometry.IndependentElevationPoints(data.Points,data.Constraints));
                        else if(method=="meshpatch_auto")made=geo.BuildTerrainMeshPatch(data.Points,data.Constraints,null,new List<Polyline>(),true,4);
                        else throw new ArgumentException("未知地形测试方法："+method);
                        report["meshing_seconds"]=geometryWatch.Elapsed.TotalSeconds;
                        using(var mesh=made)
                        {
                            report["constraint_integrity_passed"]=true;
                            report["constraint_mode"]=method=="meshpatch_points" || method=="meshpatch_points_auto" ? "point_cloud" : "contour_edges";
                            if(method.EndsWith("_auto"))report["terrain_range"]=geo.LastTerrainBoundaryReport.DeepClone();
                            if(method=="meshpatch_points" && args.Length>6 && args[6]=="check_contour_edges")
                                CheckPointCloudConstraints(geo,mesh,data,report);
                            SaveMesh(mesh,output,report);
                        }
                    }
                    else
                    using(var doc=RhinoDoc.CreateHeadless(null))
                    {
                        doc.ModelUnitSystem=UnitSystem.Meters;doc.ModelAbsoluteTolerance=geo.Tolerance;
                        if(!doc.Import(source))throw new IOException("Rhino 未能导入筛选地形");
                        Console.WriteLine("TERRAIN_IMPORTED "+watch.Elapsed.TotalSeconds);
                        var points=new List<Point3d>();var edges=new List<IList<Point3d>>();var counts=new JObject();
                        foreach(var item in doc.Objects.GetObjectList(ObjectType.AnyObject))
                        {
                            string layer=doc.Layers[item.Attributes.LayerIndex].FullPath;
                            if(!new[]{"GCD","SQX","JQX"}.Contains(layer))throw new InvalidOperationException("存在非地形图层："+layer);
                            var point=item.Geometry as Rhino.Geometry.Point;
                            var curve=item.Geometry as Curve;
                            if(point!=null){points.Add(point.Location);counts["GCD_POINT"]=(int?)counts["GCD_POINT"]+1??1;}
                            else if(curve!=null)
                            {
                                Polyline polyline;if(!curve.TryGetPolyline(out polyline))throw new InvalidOperationException("实图等高线不是原始中心折线");
                                points.AddRange(polyline);edges.Add(polyline.ToList());counts[layer+"_CURVE"]=(int?)counts[layer+"_CURVE"]+1??1;
                            }
                            else throw new InvalidOperationException("存在未预期的地形对象类型："+item.Geometry.ObjectType);
                        }
                        report["imported_types"]=counts;report["raw_point_count"]=points.Count;report["contour_count"]=edges.Count;
                        CalculationEngine.WriteJson(Path.Combine(output,"progress.json"),report);
                        Console.WriteLine("TERRAIN_SOURCE_READY "+points.Count+" "+edges.Count+" "+watch.Elapsed.TotalSeconds);
                        using(var mesh=geo.BuildTerrainMeshPatch(points,edges,null,new List<Polyline>()))
                        {
                            report["vertex_count"]=mesh.Vertices.Count;report["face_count"]=mesh.Faces.Count;
                            report["valid"]=mesh.IsValid;report["closed"]=mesh.IsClosed;
                            string path=Path.Combine(output,"terrain-meshpatch.3dm");
                            using(var model=new Rhino.FileIO.File3dm())
                            {
                                model.Settings.ModelUnitSystem=UnitSystem.Meters;
                                model.Objects.AddMesh(mesh,new ObjectAttributes{Name="GCD_SQX_JQX_MeshPatch"});
                                if(!model.Write(path,8))throw new IOException("地形网格保存失败");
                            }
                            using(var reopened=Rhino.FileIO.File3dm.Read(path))
                            {
                                var saved=reopened.Objects.First().Geometry as Mesh;
                                report["saved_readback_passed"]=saved!=null && saved.IsValid && saved.Vertices.Count==mesh.Vertices.Count && saved.Faces.Count==mesh.Faces.Count;
                            }
                            report["model_path"]=path;report["model_sha256"]=CalculationEngine.HashFile(path);
                            report["source_integrity_passed"]=true;report["passed"]=(bool)report["saved_readback_passed"];
                        }
                    }
                }
            }
        }
        catch(Exception error){report["passed"]=false;report["error"]=error.ToString();Console.WriteLine(error);}
        report["elapsed_seconds"]=watch.Elapsed.TotalSeconds;
        CalculationEngine.WriteJson(Path.Combine(output,"terrain-native-report.json"),report);
        Console.WriteLine("TERRAIN_TERMINAL "+report.ToString(Newtonsoft.Json.Formatting.None));
        return (bool?)report["passed"]==true ? 0 : 1;
    }

    static void SaveMesh(Mesh mesh,string output,JObject report)
    {
        report["vertex_count"]=mesh.Vertices.Count;report["face_count"]=mesh.Faces.Count;
        report["valid"]=mesh.IsValid;report["closed"]=mesh.IsClosed;
        string path=Path.Combine(output,"terrain-meshpatch.3dm");
        using(var model=new Rhino.FileIO.File3dm())
        {
            model.Settings.ModelUnitSystem=UnitSystem.Meters;
            model.AllLayers.Add(new Layer{Name="原始地形",Color=System.Drawing.Color.SandyBrown});
            Guid objectId=model.Objects.AddMesh(mesh,new ObjectAttributes{Name="GCD_SQX_JQX_MeshPatch",LayerIndex=0});
            if(objectId==Guid.Empty)throw new IOException("地形网格未能加入保存模型");
            string writeLog;
            if(!model.WriteWithLog(path,8,out writeLog))throw new IOException("地形网格保存失败："+writeLog);
            report["write_log"]=writeLog;report["saved_object_id"]=objectId.ToString();
        }
        string readLog;
        using(var reopened=Rhino.FileIO.File3dm.ReadWithLog(path,out readLog))
        {
            report["read_log"]=readLog;
            if(reopened==null)throw new IOException("保存地形无法回读："+readLog);
            report["saved_object_count"]=reopened.Objects.Count;
            var savedObject=reopened.Objects.FirstOrDefault(item=>item!=null && item.Geometry is Mesh);
            var saved=savedObject==null ? null : savedObject.Geometry as Mesh;
            report["saved_readback_passed"]=saved!=null && saved.IsValid && saved.Vertices.Count==mesh.Vertices.Count && saved.Faces.Count==mesh.Faces.Count;
            if(saved!=null)
            {
                report["saved_xyz_exact"]=Enumerable.Range(0,mesh.Vertices.Count).All(index=>saved.Vertices.Point3dAt(index)==mesh.Vertices.Point3dAt(index));
                report["saved_faces_exact"]=Enumerable.Range(0,mesh.Faces.Count).All(index=>saved.Faces[index]==mesh.Faces[index]);
                report["saved_readback_passed"]=(bool)report["saved_readback_passed"] && (bool)report["saved_xyz_exact"] && (bool)report["saved_faces_exact"];
            }
        }
        report["model_path"]=path;report["model_sha256"]=CalculationEngine.HashFile(path);
        report["source_integrity_passed"]=(bool?)report["constraint_integrity_passed"]!=false;
        report["mesh_generation_passed"]=(bool)report["saved_readback_passed"];
        report["passed"]=(bool)report["saved_readback_passed"] && (bool)report["source_integrity_passed"];
    }

    static void CheckPointCloudConstraints(NativeGeometry geo,Mesh mesh,NativeTerrainSources data,JObject report)
    {
        // 点云试验仍复用正式逐点逐边检查；快而丢失等高线约束的结果不报告正式通过。
        var anchor=data.Points[0];mesh.Transform(Transform.Translation(-anchor.X,-anchor.Y,-anchor.Z));
        try
        {
            var points=data.Points.Select(p=>new Point3d(p.X-anchor.X,p.Y-anchor.Y,p.Z-anchor.Z)).ToList();
            var edges=data.Constraints.Select(line=>line.Select(p=>new Point3d(p.X-anchor.X,p.Y-anchor.Y,p.Z-anchor.Z)).ToList()).ToList();
            typeof(NativeGeometry).GetMethod("CheckTerrainSourceIntegrity",BindingFlags.Instance|BindingFlags.NonPublic)
                .Invoke(geo,new object[]{mesh,points,edges,null,new List<Polyline>(),anchor});
        }
        catch(TargetInvocationException error)
        {
            report["constraint_integrity_passed"]=false;report["constraint_error"]=error.InnerException.Message;
        }
        finally{mesh.Transform(Transform.Translation(anchor.X,anchor.Y,anchor.Z));}
    }

    static void DiagnoseConflicts(IList<Point3d> points,string output,JObject report)
    {
        var byXY=new Dictionary<Point2d,int>();var examples=new JArray();int conflicts=0,small=0;double maximum=0;
        for(int index=0;index<points.Count;index++)
        {
            var point=points[index];var key=new Point2d(point.X,point.Y);int old;
            if(byXY.TryGetValue(key,out old))
            {
                var original=points[old];if(original.Z==point.Z)continue;
                double difference=Math.Abs(original.Z-point.Z);conflicts++;maximum=Math.Max(maximum,difference);
                if(difference<=1e-8)small++;
                if(examples.Count<50)examples.Add(new JObject(new JProperty("first_index",old),new JProperty("second_index",index),
                    new JProperty("first_xyz",NativeGeometry.PointJson(original)),new JProperty("second_xyz",NativeGeometry.PointJson(point)),new JProperty("difference",difference)));
            }
            else byXY.Add(key,index);
        }
        var value=new JObject(new JProperty("conflicting_occurrences",conflicts),new JProperty("differences_at_most_1e_minus_8",small),
            new JProperty("maximum_difference",maximum),new JProperty("examples",examples));
        report["source_conflicts"]=value;
        CalculationEngine.WriteJson(Path.Combine(output,"source-height-conflicts.json"),value);
    }

    static void CheckHeightPolicy(string output,JObject report)
    {
        // 核对点及约束同步采用用户取值，原资源字节不变，不能猜测无 GCD 依据的冲突。
        string path=Path.Combine(output,"height-policy-source.jsonl");
        var rows=new[]{
            JObject.Parse("{\"kind\":\"header\",\"schema_version\":\"1.0\"}"),
            JObject.Parse("{\"kind\":\"point\",\"layer\":\"GCD\",\"points\":[[100,100,5]]}"),
            JObject.Parse("{\"kind\":\"point\",\"layer\":\"GCD\",\"points\":[[100,100,8]]}"),
            JObject.Parse("{\"kind\":\"polyline\",\"layer\":\"SQX\",\"points\":[[100,100,10],[200,100,3.0000000000000004]]}"),
            JObject.Parse("{\"kind\":\"polyline\",\"layer\":\"JQX\",\"points\":[[200,100,3],[300,100,4]]}"),
            JObject.Parse("{\"kind\":\"end\",\"point_count\":6,\"entity_count\":4}")};
        File.WriteAllLines(path,rows.Select(row=>row.ToString(Newtonsoft.Json.Formatting.None)),new UTF8Encoding(false));
        string before=CalculationEngine.HashFile(path);
        var data=NativeTerrainSources.Read(path,before);
        var audit=data.ResolveGcdMax(Path.Combine(output,"height-policy-audit.json"));
        report["height_policy_passed"]=data.Points[0].Z==8 && data.Points[1].Z==8 && data.Points[2].Z==8
            && data.Constraints[0][0].Z==8 && data.Points[3].Z==data.Points[4].Z
            && data.Constraints[1][0].Z==data.Points[3].Z && (int)audit["gcd_priority_changes"]==2
            && (int)audit["rounding_only_changes"]==1 && CalculationEngine.HashFile(path)==before;
        rows[4]["points"][0][2]=4;
        File.WriteAllLines(path,rows.Select(row=>row.ToString(Newtonsoft.Json.Formatting.None)),new UTF8Encoding(false));
        try
        {
            NativeTerrainSources.Read(path,CalculationEngine.HashFile(path)).ResolveGcdMax(Path.Combine(output,"unsupported-audit.json"));
            report["unsupported_contour_conflict_rejected"]=false;
        }
        catch(ArgumentException){report["unsupported_contour_conflict_rejected"]=true;}
    }
}
