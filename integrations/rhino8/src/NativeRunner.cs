// 独立运行器在真实 Rhino 内核中执行快照和最小几何验算。
using System;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Text;
using System.Linq;
using System.Collections.Generic;
using Rhino.Geometry;

namespace QxEarthwork.Rhino8
{
    public static class NativeRunner
    {
        static string RhinoPath;
        [STAThread]
        public static int Main(string[] args)
        {
            Console.OutputEncoding=new UTF8Encoding(false);
            Console.SetError(new StreamWriter(Console.OpenStandardError(),new UTF8Encoding(false)){AutoFlush=true});
            RhinoPath=args.Length>0 ? args[0] : @"F:\Program Files\Rhino 8\System";
            Environment.SetEnvironmentVariable("PATH",RhinoPath+";"+Environment.GetEnvironmentVariable("PATH"));
            AppDomain.CurrentDomain.AssemblyResolve+=delegate(object sender,ResolveEventArgs e) {
                string path=Path.Combine(RhinoPath,new AssemblyName(e.Name).Name+".dll");
                return File.Exists(path) ? Assembly.LoadFrom(path) : null;
            };
            try {return Run(args);} catch(Exception e) {Console.Error.WriteLine(e);return 1;}
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static int Run(string[] args)
        {
            using(var core=new Rhino.Runtime.InProcess.RhinoCore(new string[]{"/nosplash","/notemplate"},Rhino.Runtime.InProcess.WindowStyle.NoWindow))
            {
                Console.WriteLine("RHINO_NATIVE_READY "+Rhino.RhinoApp.Version);
                if(args.Length>=3 && args[1]=="native-curve-case")
                {
                    var points=new[]{new Point3d(0,0,98),new Point3d(25,2,95),new Point3d(50,4,94),new Point3d(75,2,95),new Point3d(100,0,98)};
                    using(var curve=Curve.CreateInterpolatedCurve(points,3,CurveKnotStyle.Chord,Vector3d.XAxis,Vector3d.XAxis))
                    {
                        var binding=NativeAlignment.Bind(curve,args[2],0,5,0.03,"pipe_axis");
                        binding["test_only"]=true;CalculationEngine.WriteJson(Path.Combine(args[2],"curve-binding.json"),binding);
                        Console.WriteLine("NATIVE_CURVE_CASE_READY samples="+binding["native_samples"].Count());
                    }
                    return 0;
                }
                if(args.Length>=4 && args[1]=="bridge")
                {
                    string control=Path.GetFullPath(args[3]);Directory.CreateDirectory(control);
                    var queue=new System.Collections.Concurrent.ConcurrentQueue<Action>();
                    Action<Action> dispatch=action=>queue.Enqueue(action);
                    var doc=Rhino.RhinoDoc.CreateHeadless(null);BridgeClient client=null;string discovery=args[2];
                    try
                    {
                        client=new BridgeClient(discovery,doc,dispatch);Console.WriteLine("BRIDGE_READY");
                        int bridgeSeconds=args.Length>4 ? Int32.Parse(args[4],System.Globalization.CultureInfo.InvariantCulture) : 600;
                        if(bridgeSeconds<1 || bridgeSeconds>86400)throw new ArgumentException("原生验收会话时长须为1至86400秒");
                        var deadline=DateTime.UtcNow.AddSeconds(bridgeSeconds);
                        while(DateTime.UtcNow<deadline)
                        {
                            Action next;while(queue.TryDequeue(out next))next();System.Threading.Thread.Sleep(20);
                            string command=Path.Combine(control,"native-command.json");if(!File.Exists(command))continue;
                            var input=Newtonsoft.Json.Linq.JObject.Parse(File.ReadAllText(command,Encoding.UTF8));File.Delete(command);
                            string kind=(string)input["command"];
                            if(kind=="stop")break;
                            if(kind=="save_reopen")
                            {
                                string path=Path.Combine(control,"reopened.3dm");
                                if(!doc.Write3dmFile(path,new Rhino.FileIO.FileWriteOptions{SuppressAllInput=true,SuppressDialogBoxes=true,WriteUserData=true}))throw new IOException("验收文档保存失败");
                                client.Dispose();doc.Dispose();doc=Rhino.RhinoDoc.OpenHeadless(path);if(doc==null)throw new IOException("验收文档重开失败");
                                client=new BridgeClient(discovery,doc,dispatch);Console.WriteLine("BRIDGE_REOPENED");
                            }
                            else if(kind=="reconnect")
                            {
                                discovery=(string)input["discovery_path"];client.Dispose();
                                client=new BridgeClient(discovery,doc,dispatch);Console.WriteLine("BRIDGE_RECONNECTED");
                            }
                            else if(kind=="inspect")
                            {
                                var report=new Newtonsoft.Json.Linq.JObject();
                                var objects=client.AllObjects();
                                report["objects"]=objects.Length;report["selected"]=objects.Count(o=>o.IsSelected(false)>0);
                                report["section_curves"]=objects.Count(o=>o.Attributes.GetUserString("qx_role")=="section");
                                report["published"]=objects.Count(o=>o.Attributes.GetUserString("qx_status")=="published");
                                report["hidden"]=objects.Count(o=>o.IsHidden);report["document_id"]=client.DocumentId;
                                report["worker_running"]=client.IsCalculationRunning;
                                report["published_objects"]=new Newtonsoft.Json.Linq.JArray(objects.Where(o=>o.Attributes.GetUserString("qx_status")=="published").OrderBy(o=>o.Id).Select(o=>
                                    new Newtonsoft.Json.Linq.JObject(new Newtonsoft.Json.Linq.JProperty("id",o.Id.ToString()),
                                        new Newtonsoft.Json.Linq.JProperty("geometry_crc",o.Geometry.DataCRC(0).ToString()),
                                        new Newtonsoft.Json.Linq.JProperty("role",o.Attributes.GetUserString("qx_role")),
                                        new Newtonsoft.Json.Linq.JProperty("result_id",o.Attributes.GetUserString("qx_result_id")),
                                        new Newtonsoft.Json.Linq.JProperty("input_hash",o.Attributes.GetUserString("qx_input_hash")),
                                        new Newtonsoft.Json.Linq.JProperty("is_hidden",o.IsHidden))));
                                CalculationEngine.WriteJson(Path.Combine(control,"native-inspection.json"),report);
                            }
                            else if(kind=="mutate")
                            {
                                var item=doc.Objects.GetObjectList(Rhino.DocObjects.ObjectType.AnyObject).First(o=>o.Attributes.GetUserString("qx_status")=="published" && o.Attributes.GetUserString("qx_role")=="cut");
                                doc.Objects.Transform(item.Id,Transform.Translation(1,0,0),true);
                            }
                            else throw new ArgumentException("未知验收控制请求");
                        }
                    }
                    finally{if(client!=null)client.Dispose();doc.Dispose();}
                    return 0;
                }
                if(args.Length>=3 && args[1]=="native-features")
                {
                    var geo=new NativeGeometry(0.001);var report=new Newtonsoft.Json.Linq.JObject();
                    using(var grid=Mesh.CreateFromPlane(Plane.WorldXY,new Interval(0,10),new Interval(0,10),20,20))
                    {
                        grid.MergeAllCoplanarFaces(1e-9,1e-9);
                        using(var shape=Brep.CreateFromMesh(grid,true))Console.WriteLine("COPLANAR_PROBE mesh_faces="+grid.Faces.Count+" ngons="+grid.Ngons.Count+" brep_faces="+shape.Faces.Count);
                    }
                    var outer=new Polyline(new[]{new Point3d(0,0,10),new Point3d(10,0,10),new Point3d(10,10,10),new Point3d(0,10,10),new Point3d(0,0,10)});
                    var hole=new Polyline(new[]{new Point3d(4,4,10),new Point3d(6,4,10),new Point3d(6,6,10),new Point3d(4,6,10),new Point3d(4,4,10)});
                    using(var terrain=geo.BuildTerrain(outer.Concat(hole).ToList(),new List<IList<Point3d>>(),outer,new[]{hole}))
                    {
                        if(geo.TerrainHeight(terrain,5,5).HasValue || Math.Abs(geo.TerrainHeight(terrain,2,2).Value-10)>1e-6)throw new InvalidOperationException("原生地形孔洞被补面");
                        var solid=geo.TerrainSolid(terrain,0);geo.CheckIntersections(solid);Check("terrain_hole",geo.Volume(new[]{solid}),960);report["boundary_hole_passed"]=true;
                    }
                    var controlPoints=new[]{new Point3d(0,0,100),new Point3d(5,2,98),new Point3d(10,4,96),new Point3d(15,2,98),new Point3d(20,0,100)};
                    using(var curve=Curve.CreateInterpolatedCurve(controlPoints,3))
                    {
                        var binding=NativeAlignment.Bind(curve,args[2],1000,1,0.001,"pipe_axis");
                        using(var read=NativeAlignment.Read(args[2],(string)binding["native_curve_path"],(string)binding["native_curve_sha256"],(string)binding["native_curve_id"]))
                        {
                            if(!GeometryBase.GeometryEquals(curve,read))throw new InvalidOperationException("空间曲线保存恢复失真");
                            var pipes=Brep.CreatePipe(read,0.2,false,PipeCapMode.Flat,true,0.001,0.01);
                            double volume=0;foreach(var pipe in pipes)using(pipe)volume+=geo.Volume(new[]{geo.MeshBrep(pipe,"下凹弯曲管")});
                            double expected=Math.PI*0.04*curve.GetLength();if(Math.Abs(volume-expected)>0.001)throw new InvalidOperationException("曲管体积不符");
                            report["curved_pipe_volume"]=volume;report["curved_pipe_reference"]=expected;
                        }
                        report["binding"]=binding;report["native_curve_roundtrip_passed"]=true;
                    }
                    CalculationEngine.WriteJson(Path.Combine(args[2],"native-features.json"),report);Console.WriteLine("NATIVE_FEATURES_PASS");return 0;
                }
                if(args.Length>=4 && args[1]=="terrain-json")
                {
                    var raw=Newtonsoft.Json.Linq.JObject.Parse(File.ReadAllText(args[2],Encoding.UTF8));
                    var geo=new NativeGeometry(0.001);var watch=System.Diagnostics.Stopwatch.StartNew();
                    var points=((Newtonsoft.Json.Linq.JArray)raw["points"]).Select(NativeGeometry.Point).ToList();
                    var edges=((Newtonsoft.Json.Linq.JArray)raw["breaklines"]).Select(e=>(IList<Point3d>)((Newtonsoft.Json.Linq.JArray)e).Select(NativeGeometry.Point).ToList()).ToList();
                    double simplify=0,maximumDeviation=0;int originalCount=points.Count;
                    if(args.Length>5 && args[4]=="simplify-native")
                    {
                        simplify=Double.Parse(args[5],System.Globalization.CultureInfo.InvariantCulture);
                        var reduced=new List<IList<Point3d>>();
                        foreach(var edge in edges)
                        {
                            var line=new Polyline(edge);line.ReduceSegments(simplify);
                            using(var curve=new PolylineCurve(line))foreach(var point in edge)
                            {double t;if(!curve.ClosestPoint(point,out t))throw new InvalidOperationException("等高线简化偏差无法验证");maximumDeviation=Math.Max(maximumDeviation,point.DistanceTo(curve.PointAt(t)));}
                            reduced.Add(line.ToList());
                        }
                        if(maximumDeviation>simplify+1e-9)throw new InvalidOperationException("原生等高线简化超出声明容差");
                        edges=reduced;points=edges.SelectMany(e=>e).Distinct().ToList();
                    }
                    if(args.Length>4 && args[4]=="diagnostic-unconstrained")edges.Clear();
                    if(args.Length>4 && args[4]=="diagnostic-single-edge")edges=edges.Take(1).ToList();
                    if(args.Length>4 && args[4]=="diagnostic-segments")edges=edges.SelectMany(e=>Enumerable.Range(0,e.Count-1).Select(n=>(IList<Point3d>)new List<Point3d>{e[n],e[n+1]})).ToList();
                    using(var mesh=geo.BuildTerrain(points,edges,raw["boundary"] is Newtonsoft.Json.Linq.JArray ? new Polyline(((Newtonsoft.Json.Linq.JArray)raw["boundary"]).Select(NativeGeometry.Point)) : null,
                        raw["holes"] is Newtonsoft.Json.Linq.JArray ? ((Newtonsoft.Json.Linq.JArray)raw["holes"]).Select(h=>new Polyline(((Newtonsoft.Json.Linq.JArray)h).Select(NativeGeometry.Point))).ToList() : new List<Polyline>()))
                    {
                        var output=geo.MeshJson(mesh);output["source"]=raw["source"].DeepClone();
                        output["native_version"]=Rhino.RhinoApp.Version.ToString();output["native_seconds"]=watch.Elapsed.TotalSeconds;
                        if(simplify>0)output["native_simplification"]=new Newtonsoft.Json.Linq.JObject(new Newtonsoft.Json.Linq.JProperty("tolerance",simplify),new Newtonsoft.Json.Linq.JProperty("maximum_source_distance",maximumDeviation),new Newtonsoft.Json.Linq.JProperty("original_point_count",originalCount));
                        if(args.Length>4)output["diagnostic_mode"]=args[4];
                        CalculationEngine.WriteJson(args[3],output);
                        Console.WriteLine("TERRAIN_READY vertices="+mesh.Vertices.Count+" faces="+mesh.Faces.Count+" seconds="+watch.Elapsed.TotalSeconds);
                    }
                    return 0;
                }
                if(args.Length>=3 && args[1]=="boolean-debug")
                {
                    using(var file=Rhino.FileIO.File3dm.Read(args[2]))
                    {
                        var sources=file.Objects.Where(o=>o.Attributes.Name=="source").Select(o=>(Brep)o.Geometry).ToArray();
                        var cutters=file.Objects.Where(o=>o.Attributes.Name=="subtract").Select(o=>(Brep)o.Geometry).ToArray();
                        if(args.Length>3)
                        {
                            double angle=Double.Parse(args[3],System.Globalization.CultureInfo.InvariantCulture);
                            foreach(var shape in sources.Concat(cutters))shape.Transform(Transform.Rotation(angle,Vector3d.ZAxis,Point3d.Origin));
                        }
                        Console.WriteLine("INPUT source="+sources.Length+" cutter="+cutters.Length);
                        foreach(var b in sources.Concat(cutters))using(var mass=VolumeMassProperties.Compute(b))Console.WriteLine("SOLID "+b.IsSolid+" VALID "+b.IsValid+" orientation="+b.SolidOrientation+" volume="+mass.Volume+" box "+b.GetBoundingBox(true));
                        foreach(var shape in sources.Concat(cutters))
                        {
                            Console.WriteLine("NON_INTERIOR_EDGES="+shape.Edges.Count(e=>e.Valence!=EdgeAdjacency.Interior));
                            try{var g=new NativeGeometry(0.001);g.CheckIntersections(g.MeshBrep(shape.DuplicateBrep(),"debug"));Console.WriteLine("SELF_CHECK_PASS");}
                            catch(Exception error){Console.WriteLine("SELF_CHECK_FAILED "+error.Message);}
                        }
                        var rawSources=sources.Select(shape=>
                        {
                            var g=new NativeGeometry(0.001);var mesh=g.MeshBrep(shape.DuplicateBrep(),"debug");
                            return Brep.CreateFromMesh(mesh,true);
                        }).ToArray();
                        PrintBreps("raw_mesh_intersection",Brep.CreateBooleanIntersection(rawSources,cutters,0.001));
                        Curve[] cross;Point3d[] hits;bool crossed=Rhino.Geometry.Intersect.Intersection.BrepBrep(sources[0],cutters[0],1e-7,out cross,out hits);
                        Console.WriteLine("BREP_CROSS="+crossed+" curves="+(cross==null ? -1 : cross.Length)+" points="+(hits==null ? -1 : hits.Length));
                        int commonPoints=0;var overlap=BoundingBox.Intersection(sources[0].GetBoundingBox(true),cutters[0].GetBoundingBox(true));
                        for(int x=1;x<10;x++)for(int y=1;y<10;y++)for(int z=1;z<10;z++)
                        {
                            var p=new Point3d(overlap.Min.X+(overlap.Max.X-overlap.Min.X)*x/10,overlap.Min.Y+(overlap.Max.Y-overlap.Min.Y)*y/10,overlap.Min.Z+(overlap.Max.Z-overlap.Min.Z)*z/10);
                            if(sources[0].IsPointInside(p,1e-7,true) && cutters[0].IsPointInside(p,1e-7,true))commonPoints++;
                        }
                        Console.WriteLine("COMMON_INTERIOR_POINTS="+commonPoints);
                        foreach(double tol in new[]{0.001,0.0001,0.00001})
                        {
                            PrintBreps("intersect "+tol,Brep.CreateBooleanIntersection(sources,cutters,tol));
                            PrintBreps("intersect_nonmanifold "+tol,Brep.CreateBooleanIntersection(sources,cutters,tol,false));
                            PrintBreps("direct "+tol,Brep.CreateBooleanDifference(sources,cutters,tol));
                            PrintBreps("boolean_split "+tol,Brep.CreateBooleanSplit(sources,cutters,tol));
                            foreach(var shape in sources.Concat(cutters)){shape.Faces.ShrinkFaces();shape.SetTolerancesBoxesAndFlags();}
                            PrintBreps("shrunk_intersect "+tol,Brep.CreateBooleanIntersection(sources,cutters,tol));
                            var plane=new Plane(cutters[0].GetBoundingBox(true).Center,Vector3d.YAxis);
                            var opposite=new Plane(plane.Origin,-plane.Normal);
                            foreach(var side in new[]{plane,opposite})
                            {
                                var ss=sources.SelectMany(b=>b.Trim(side,tol)??new Brep[0]).Select(b=>b.CapPlanarHoles(tol)).ToArray();
                                var cc=cutters.SelectMany(b=>b.Trim(side,tol)??new Brep[0]).Select(b=>b.CapPlanarHoles(tol)).ToArray();
                                PrintBreps("half source",ss);PrintBreps("half cutters",cc);
                                PrintBreps("half diff",Brep.CreateBooleanDifference(ss,cc,tol));
                            }
                        }
                    }
                    return 0;
                }
                if(args.Length>=4 && args[1]=="calculate")
                {
                    var snapshot=Newtonsoft.Json.Linq.JObject.Parse(File.ReadAllText(args[2],Encoding.UTF8));
                    double tolerance=(double?)(snapshot["settings"]["tolerance_m"]??snapshot["settings"]["tolerance"])??0.001;
                    var engine=new CalculationEngine(tolerance);
                    Directory.CreateDirectory(args[3]);
                    engine.Progress=delegate(string message,double fraction) {
                        string line="PROGRESS "+fraction.ToString("F3",System.Globalization.CultureInfo.InvariantCulture)+" "+message;
                        Console.WriteLine(line);File.AppendAllText(Path.Combine(args[3],"native-progress.log"),DateTime.UtcNow.ToString("o")+" "+line+Environment.NewLine,Encoding.UTF8);
                    };
                    var result=engine.Calculate(snapshot,args.Length>=5 ? args[4] : Path.GetDirectoryName(args[2]),args[3],args.Length>=6 ? args[5] : "native-runner");
                    Console.WriteLine("RESULT "+result.ToString(Newtonsoft.Json.Formatting.None));
                    return (bool)result["validation"]["section_check_passed"] ? 0 : 3;
                }
                var geometry=new NativeGeometry(0.0001);
                using(var a=Rhino.Geometry.Mesh.CreateFromBox(new Rhino.Geometry.BoundingBox(0,0,0,10,10,10),1,1,1))
                using(var b=Rhino.Geometry.Mesh.CreateFromBox(new Rhino.Geometry.BoundingBox(5,0,0,15,10,10),1,1,1))
                {
                    geometry.CheckSolid(a,"测试A");geometry.CheckSolid(b,"测试B");
                    Check("union",geometry.Volume(geometry.Union(new Rhino.Geometry.Mesh[]{a,b})),1500);
                    Check("intersection",geometry.Volume(geometry.Intersect(new[]{a},new[]{b})),500);
                    Check("difference",geometry.Volume(geometry.Difference(new[]{a},new[]{b})),500);
                    Check("empty_difference",geometry.Volume(geometry.Difference(new[]{a},new[]{a})),0);
                }
                Console.WriteLine("NATIVE_SELFTEST_PASS");
                return 0;
            }
        }

        static void Check(string label,double actual,double expected)
        {
            Console.WriteLine(label+" actual="+actual.ToString("G17")+" expected="+expected);
            if(Math.Abs(actual-expected)>0.001) throw new InvalidOperationException(label+"体积错误");
        }

        static void PrintBreps(string name,Brep[] breps)
        {
            Console.WriteLine(name+" count="+(breps==null ? "null" : breps.Length.ToString()));
            if(breps==null)return;
            foreach(var b in breps)
            {
                using(var mass=VolumeMassProperties.Compute(b))
                    Console.WriteLine("  solid="+b.IsSolid+" valid="+b.IsValid+" volume="+(mass==null ? "null" : mass.Volume.ToString("G17"))+" edges="+b.Edges.Count+" faces="+b.Faces.Count);
                if(b.IsSolid)try{var made=new NativeGeometry(0.001).MeshBrep(b,"debug");Console.WriteLine("  mesh valid="+made.IsValid+" closed="+made.IsClosed+" vertices="+made.Vertices.Count);}catch(Exception e){Console.WriteLine("  MESH_ERROR "+e.Message);}
            }
        }
    }
}
