// 仅从冻结空间曲线构造完整管外包并导出网格；不调用任何生产布尔或算量代码。
using System;using System.IO;using System.Linq;using System.Reflection;using System.Runtime.CompilerServices;using System.Text;using System.Globalization;
using Rhino.Geometry;using Newtonsoft.Json;using Newtonsoft.Json.Linq;
public static class ExtractPipe
{
    static string SystemPath;
    [STAThread] public static int Main(string[] args)
    {
        Console.OutputEncoding=new UTF8Encoding(false);SystemPath=args[0];
        Environment.SetEnvironmentVariable("PATH",SystemPath+";"+Environment.GetEnvironmentVariable("PATH"));
        AppDomain.CurrentDomain.AssemblyResolve+=delegate(object s,ResolveEventArgs e){string p=Path.Combine(SystemPath,new AssemblyName(e.Name).Name+".dll");return File.Exists(p)?Assembly.LoadFrom(p):null;};
        try{return Run(args);}catch(Exception e){Console.Error.WriteLine(e);return 1;}
    }
    [MethodImpl(MethodImplOptions.NoInlining)] static int Run(string[] args)
    {
        Directory.CreateDirectory(args[2]);
        var snapshot=JObject.Parse(File.ReadAllText(args[1],Encoding.UTF8));var asset=snapshot["assets"][0];var alignment=asset["alignment"];
        using(var core=new Rhino.Runtime.InProcess.RhinoCore(new[]{"/nosplash","/notemplate"},Rhino.Runtime.InProcess.WindowStyle.NoWindow))
        using(var file=Rhino.FileIO.File3dm.Read((string)alignment["native_curve_path"]))
        using(var curve=((Curve)file.Objects.FindId(Guid.Parse((string)alignment["native_curve_id"])).Geometry).DuplicateCurve())
        {
            if(args.Length>3 && args[3]=="settings")
            {
                var p=new MeshingParameters();Console.WriteLine("default MinTolerance="+p.MinimumTolerance+" RefineGrid="+p.RefineGrid+" MinEdge="+p.MinimumEdgeLength+" GridAspect="+p.GridAspectRatio);return 0;
            }
            double shift=(double?)(asset["geometry_elevation_transform"]==null?null:asset["geometry_elevation_transform"]["shift_m"])??0;
            curve.Transform(Transform.Translation(0,0,shift));double radius=(double)asset["outer_diameter"]/2;
            var pipes=Brep.CreatePipe(curve,radius,false,PipeCapMode.Flat,true,0.001,0.01);
            if(pipes==null || pipes.Length!=1 || !pipes[0].IsValid || !pipes[0].IsSolid)throw new Exception("完整原生管外包不是唯一有效闭合体");
            using(var pipe=pipes[0])
            {
                double exact;using(var mass=VolumeMassProperties.Compute(pipe,true,false,false,false,1e-10,1e-10))exact=Math.Abs(mass.Volume);
                using(var full=new Rhino.FileIO.File3dm()){full.Settings.ModelUnitSystem=Rhino.UnitSystem.Meters;full.Objects.AddBrep(pipe,new Rhino.DocObjects.ObjectAttributes{Name="完整P实体_独立参考_未作布尔"});full.Write(Path.Combine(args[2],"complete-pipe.3dm"),8);}
                foreach(double tolerance in new[]{0.0001,0.000025})
                {
                    var settings=new MeshingParameters{Tolerance=tolerance,RelativeTolerance=0,MinimumEdgeLength=0.000001,MaximumEdgeLength=0.25,SimplePlanes=true,DoublePrecision=true,JaggedSeams=false,ClosedObjectPostProcess=true};
                    var pieces=Mesh.CreateFromBrep(pipe,settings);
                    using(var mesh=new Mesh())
                    {
                        mesh.Vertices.UseDoublePrecisionVertices=true;foreach(var piece in pieces){mesh.Append(piece);piece.Dispose();}
                        mesh.Vertices.CombineIdentical(true,true);mesh.Faces.CullDegenerateFaces();mesh.Weld(Math.PI);mesh.UnifyNormals();mesh.Normals.ComputeNormals();mesh.Compact();
                        if(!mesh.IsClosed)mesh.HealNakedEdges(0.000001);
                        bool oriented,boundary;bool manifold=mesh.IsManifold(true,out oriented,out boundary);
                        if(!mesh.IsValid || !mesh.IsClosed || !manifold || !oriented || boundary)throw new Exception("参考P网格不满足严格闭合检查");
                        if(mesh.SolidOrientation()<0)mesh.Flip(true,true,true);mesh.Faces.ConvertQuadsToTriangles();
                        string output=Path.Combine(args[2],"pipe-"+tolerance.ToString("0.######",CultureInfo.InvariantCulture)+".json");
                        using(var stream=new StreamWriter(output,false,new UTF8Encoding(false)))using(var writer=new JsonTextWriter(stream))
                        {
                            writer.WriteStartObject();writer.WritePropertyName("mesh_tolerance");writer.WriteValue(tolerance);
                            writer.WritePropertyName("native_curve_length");writer.WriteValue(curve.GetLength());writer.WritePropertyName("radius");writer.WriteValue(radius);
                            writer.WritePropertyName("analytic_pipe_volume");writer.WriteValue(Math.PI*radius*radius*curve.GetLength());
                            writer.WritePropertyName("native_complete_pipe_volume");writer.WriteValue(exact);
                            writer.WritePropertyName("vertices");writer.WriteStartArray();for(int n=0;n<mesh.Vertices.Count;n++){var p=mesh.Vertices.Point3dAt(n);writer.WriteStartArray();writer.WriteValue(p.X);writer.WriteValue(p.Y);writer.WriteValue(p.Z);writer.WriteEndArray();}writer.WriteEndArray();
                            writer.WritePropertyName("faces");writer.WriteStartArray();foreach(var face in mesh.Faces){writer.WriteStartArray();writer.WriteValue(face.A);writer.WriteValue(face.B);writer.WriteValue(face.C);writer.WriteEndArray();}writer.WriteEndArray();writer.WriteEndObject();
                        }
                        Console.WriteLine(output+" vertices="+mesh.Vertices.Count+" triangles="+mesh.Faces.Count+" exact="+exact.ToString("R",CultureInfo.InvariantCulture));
                    }
                }
            }
        }
        return 0;
    }
}
