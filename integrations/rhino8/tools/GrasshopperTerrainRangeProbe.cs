// 公共地形电池的真实 GH_Document 解算验收；不直接调用受保护 SolveInstance。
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
using Grasshopper.Kernel;
using Grasshopper.Kernel.Parameters;
using Grasshopper.Kernel.Types;
using Newtonsoft.Json.Linq;
using QxEarthwork.Rhino8;
using QxEarthwork.Grasshopper;

public static class GrasshopperTerrainRangeProbe
{
    static string Runtime,Candidate,GhDirectory;
    [STAThread]public static int Main(string[] args)
    {
        Runtime=Path.GetFullPath(args[0]);Candidate=Path.GetFullPath(args[1]);GhDirectory=Path.Combine(Path.GetDirectoryName(Runtime),"Plug-ins","Grasshopper");
        Console.OutputEncoding=new UTF8Encoding(false);System.Environment.SetEnvironmentVariable("PATH",Runtime+";"+GhDirectory+";"+System.Environment.GetEnvironmentVariable("PATH"));
        AppDomain.CurrentDomain.AssemblyResolve+=(sender,e)=>
        {
            string name=new AssemblyName(e.Name).Name;
            if(name=="QxEarthwork.Rhino8")return Assembly.LoadFrom(Path.Combine(Candidate,name+".rhp"));
            if(name=="QxEarthwork.Grasshopper")return Assembly.LoadFrom(Path.Combine(Candidate,name+".gha"));
            foreach(string folder in new[]{Runtime,GhDirectory,Candidate}){string path=Path.Combine(folder,name+".dll");if(File.Exists(path))return Assembly.LoadFrom(path);}return null;
        };
        try{return Run(Path.GetFullPath(args[2]));}catch(Exception error){Console.WriteLine(error);return 1;}
    }
    [MethodImpl(MethodImplOptions.NoInlining)]static int Run(string output)
    {
        Directory.CreateDirectory(output);var report=new JObject();bool passed=true;
        using(var core=new Rhino.Runtime.InProcess.RhinoCore(new[]{"/nosplash","/notemplate"},Rhino.Runtime.InProcess.WindowStyle.NoWindow))
        {
            string gha=typeof(TerrainComponent).Assembly.Location;
            if(!String.Equals(Path.GetFullPath(gha),Path.Combine(Candidate,"QxEarthwork.Grasshopper.gha"),StringComparison.OrdinalIgnoreCase))throw new InvalidOperationException("没有加载本次候选 GHA："+gha);
            report["gha_path"]=gha;report["gha_sha256"]=CalculationEngine.HashFile(gha);report["plugin_sha256"]=CalculationEngine.HashFile(Path.Combine(Candidate,"QxEarthwork.Rhino8.rhp"));
            report["rhino_version"]=RhinoApp.Version.ToString();GH_Document.EnableSolutions=true;var checks=new JObject();report["checks"]=checks;
            Action<string,Func<JObject>> run=(name,test)=>{try{var item=test();checks[name]=item;passed=passed && (bool)item["passed"];Console.WriteLine(name+" "+item.ToString(Newtonsoft.Json.Formatting.None));}catch(Exception error){passed=false;checks[name]=new JObject(new JProperty("passed",false),new JProperty("error",error.ToString()));Console.WriteLine(error);}};
            run("public_concave_automatic",()=>
            {
                var points=new List<Point3d>();for(int y=0;y<=20;y++)for(int x=0;x<=20;x++)if(x<=5 || x>=15 || y<=5)points.Add(P(x,y));
                JObject result;using(var mesh=Solve(points,new List<Polyline>(),null,null,out result))
                {
                    result["saved_readback"]=Save(mesh,output,"public-concave-automatic");var geo=new NativeGeometry(.001);
                    result["notch_empty"]=!geo.TerrainHeight(mesh,10,15).HasValue;result["inside_covered"]=geo.TerrainHeight(mesh,3,15).HasValue && geo.TerrainHeight(mesh,10,3).HasValue;
                    result["passed"]=(bool)result["saved_readback"] && (bool)result["notch_empty"] && (bool)result["inside_covered"];return result;
                }
            });
            run("public_small_flat_cloud_spike",()=>
            {
                var points=new List<Point3d>();for(int y=0;y<9;y++)for(int x=0;x<9;x++)points.Add(new Point3d(x,y,x==4 && y==4 ? 10000 : 100));
                JObject result;using(var mesh=Solve(points,new List<Polyline>(),null,null,out result))
                {
                    result["saved_readback"]=Save(mesh,output,"public-small-flat-cloud-spike");result["maximum_z"]=mesh.GetBoundingBox(true).Max.Z;
                    var used=Referenced(mesh);result["removed_bad_point"]=!used.Contains(new Point3d(4,4,10000));result["all_good_sources_retained"]=points.Where(p=>p.Z==100).All(p=>used.Contains(p));
                    result["passed"]=(bool)result["saved_readback"] && (bool)result["removed_bad_point"] && (bool)result["all_good_sources_retained"] && Math.Abs((double)result["maximum_z"]-100)<1e-8;return result;
                }
            });
            run("public_bad_whole_contour",()=>
            {
                var points=new List<Point3d>();for(int y=0;y<=20;y++)for(int x=0;x<=20;x++)points.Add(new Point3d(x,y,100));var bad=new Polyline();for(int n=0;n<=24;n++)bad.Add(new Point3d(4+n*.5,10,10000));
                JObject result;using(var mesh=Solve(points,new List<Polyline>{bad},null,null,out result))
                {
                    result["saved_readback"]=Save(mesh,output,"public-bad-whole-contour");var used=Referenced(mesh);result["all_bad_contour_vertices_removed"]=bad.All(p=>!used.Contains(p));result["all_good_sources_retained"]=points.All(p=>used.Contains(p));
                    result["passed"]=(bool)result["saved_readback"] && (bool)result["all_bad_contour_vertices_removed"] && (bool)result["all_good_sources_retained"];return result;
                }
            });
            run("public_boundary_z_is_ignored",()=>
            {
                var points=new List<Point3d>();for(int y=0;y<=20;y++)for(int x=0;x<=20;x++)points.Add(P(x,y));JObject zero,high;
                using(var first=Solve(points,new List<Polyline>(),Rectangle(2.5,2.5,17.5,17.5,0),new List<Polyline>{Rectangle(6.3,6.3,10.7,10.7,0)},out zero))
                using(var second=Solve(points,new List<Polyline>(),Rectangle(2.5,2.5,17.5,17.5,50000),new List<Polyline>{Rectangle(6.3,6.3,10.7,10.7,50000)},out high))
                {
                    zero["high_boundary_status"]=high["status"];zero["all_xyz_and_faces_identical"]=first.Vertices.Count==second.Vertices.Count && first.Faces.Count==second.Faces.Count && Enumerable.Range(0,first.Vertices.Count).All(n=>first.Vertices.Point3dAt(n)==second.Vertices.Point3dAt(n)) && Enumerable.Range(0,first.Faces.Count).All(n=>first.Faces[n]==second.Faces[n]);
                    zero["saved_readback"]=Save(first,output,"public-boundary-z-zero") && Save(second,output,"public-boundary-z-high");var geo=new NativeGeometry(.001);
                    zero["hole_and_outer_excluded"]=!geo.TerrainHeight(first,8,8).HasValue && !geo.TerrainHeight(first,1,1).HasValue;
                    zero["passed"]=(bool)zero["all_xyz_and_faces_identical"] && (bool)zero["saved_readback"] && (bool)zero["hole_and_outer_excluded"];return zero;
                }
            });
        }
        report["passed"]=passed;CalculationEngine.WriteJson(Path.Combine(output,"gh-public-terrain-report.json"),report);return passed ? 0 : 1;
    }
    static Mesh Solve(IList<Point3d> points,IList<Polyline> constraints,Polyline boundary,IList<Polyline> holes,out JObject report)
    {
        using(var document=new GH_Document())
        {
            var component=new TerrainComponent();component.CreateAttributes();document.AddObject(component,false);document.Enabled=true;
            if(component.Params.Input.Count!=5 || component.Params.Output.Count!=3)throw new InvalidOperationException("公共地形电池接口数量改变");
            foreach(var point in points)((Param_Point)component.Params.Input[0]).PersistentData.Append(new GH_Point(point));
            foreach(var line in constraints)((Param_Curve)component.Params.Input[1]).PersistentData.Append(new GH_Curve(new PolylineCurve(line)));
            if(boundary!=null)((Param_Curve)component.Params.Input[2]).PersistentData.Append(new GH_Curve(new PolylineCurve(boundary)));
            foreach(var hole in holes??new List<Polyline>())((Param_Curve)component.Params.Input[3]).PersistentData.Append(new GH_Curve(new PolylineCurve(hole)));
            component.ExpireSolution(false);document.NewSolution(false);
            var errors=component.RuntimeMessages(GH_RuntimeMessageLevel.Error);if(errors.Count>0)throw new InvalidOperationException("公共地形电池解算失败："+String.Join("；",errors));
            var output=component.Params.Output[0].VolatileData.AllData(true).OfType<GH_Mesh>().ToArray();if(output.Length!=1 || output[0].Value==null || !output[0].Value.IsValid)throw new InvalidOperationException("公共电池没有输出唯一有效网格");
            var mesh=output[0].Value.DuplicateMesh();string json=component.Params.Output[1].VolatileData.AllData(true).OfType<GH_String>().Single().Value;
            var frozen=JObject.Parse(json);if(!JToken.DeepEquals(frozen,new NativeGeometry(.001).MeshJson(mesh)))throw new InvalidOperationException("公共电池JSON与实际Mesh不一致");
            report=new JObject(new JProperty("status",new JArray(component.Params.Output[2].VolatileData.AllData(true).Select(value=>value.ToString()))),new JProperty("vertex_count",mesh.Vertices.Count),new JProperty("face_count",mesh.Faces.Count),new JProperty("json_matches_mesh",true),new JProperty("public_document_solve",true));return mesh;
        }
    }
    static Point3d P(double x,double y){return new Point3d(x,y,100+.2*x+.1*y);}
    static HashSet<Point3d> Referenced(Mesh mesh){var result=new HashSet<Point3d>();foreach(var f in mesh.Faces){result.Add(mesh.Vertices.Point3dAt(f.A));result.Add(mesh.Vertices.Point3dAt(f.B));result.Add(mesh.Vertices.Point3dAt(f.C));}return result;}
    static Polyline Rectangle(double a,double b,double c,double d,double z){return new Polyline(new[]{new Point3d(a,b,z),new Point3d(c,b,z),new Point3d(c,d,z),new Point3d(a,d,z),new Point3d(a,b,z)});}
    static bool Save(Mesh mesh,string output,string name)
    {
        string path=Path.Combine(output,name+".3dm");using(var file=new Rhino.FileIO.File3dm()){file.AllLayers.Add(new Layer{Name="公共地形电池验收"});file.Objects.AddMesh(mesh,new ObjectAttributes{Name=name,LayerIndex=0});if(!file.Write(path,8))throw new IOException("验收地形保存失败");}
        using(var file=Rhino.FileIO.File3dm.Read(path)){if(file==null)return false;var item=file.Objects.FirstOrDefault(value=>value!=null && value.Geometry is Mesh);var saved=item==null ? null : item.Geometry as Mesh;return saved!=null && saved.IsValid && saved.Vertices.Count==mesh.Vertices.Count && saved.Faces.Count==mesh.Faces.Count && Enumerable.Range(0,mesh.Vertices.Count).All(n=>saved.Vertices.Point3dAt(n)==mesh.Vertices.Point3dAt(n)) && Enumerable.Range(0,mesh.Faces.Count).All(n=>saved.Faces[n]==mesh.Faces[n]);}
    }
}
