// 自动有效域、明确平面裁剪及孔洞的真实 Rhino 内核验收；每一结果保存后回读。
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

public static class TerrainRangeProbe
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
            string name=new AssemblyName(e.Name).Name;string path=name=="QxEarthwork.Rhino8" ? PluginPath : Path.Combine(RuntimePath,name+".dll");
            return File.Exists(path) ? Assembly.LoadFrom(path) : null;
        };
        try{return Run(Path.GetFullPath(args[2]));}catch(Exception error){Console.WriteLine(error);return 1;}
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Run(string output)
    {
        Directory.CreateDirectory(output);var report=new JObject();bool passed=true;
        report["plugin_sha256"]=CalculationEngine.HashFile(PluginPath);
        using(var core=new Rhino.Runtime.InProcess.RhinoCore(new[]{"/nosplash","/notemplate"},Rhino.Runtime.InProcess.WindowStyle.NoWindow))
        {
            report["rhino_version"]=RhinoApp.Version.ToString();var geo=new NativeGeometry(1e-5);
            var controls=new JObject();report["controls"]=controls;
            Action<string,Func<JObject>> run=(name,test)=>
            {
                try{var result=test();controls[name]=result;passed=passed && (bool)result["passed"];Console.WriteLine(name+" "+result.ToString(Newtonsoft.Json.Formatting.None));}
                catch(Exception error){passed=false;controls[name]=new JObject(new JProperty("passed",false),new JProperty("error",error.ToString()));Console.WriteLine(error);}
            };
            run("concave_automatic",()=>
            {
                var points=new List<Point3d>();for(int y=0;y<=20;y++)for(int x=0;x<=20;x++)if(x<=5 || x>=15 || y<=5)points.Add(Elevation(x,y));
                using(var mesh=geo.BuildTerrainMeshPatch(points,new List<IList<Point3d>>(),null,null,true,4))
                {
                    var result=Saved(mesh,output,"concave-automatic",points);result["range"]=geo.LastTerrainBoundaryReport.DeepClone();
                    result["outside_empty"]=!geo.TerrainHeight(mesh,10,15).HasValue;
                    result["inside_covered"]=geo.TerrainHeight(mesh,3,15).HasValue && geo.TerrainHeight(mesh,10,3).HasValue;
                    result["passed"]=(bool)result["saved_readback"] && (bool)result["outside_empty"] && (bool)result["inside_covered"] && (bool)result["retained_source_xyz_exact"];return result;
                }
            });
            run("mixed_density",()=>
            {
                var points=new List<Point3d>();for(int y=0;y<=20;y++)for(int x=0;x<=20;x++)points.Add(Elevation(x,y));
                for(int y=0;y<=20;y+=5)for(int x=25;x<=60;x+=5)points.Add(Elevation(x,y));
                using(var mesh=geo.BuildTerrainMeshPatch(points,new List<IList<Point3d>>(),null,null,true,4))
                {
                    var result=Saved(mesh,output,"mixed-density",points);result["range"]=geo.LastTerrainBoundaryReport.DeepClone();
                    result["dense_covered"]=geo.TerrainHeight(mesh,10.5,10.5).HasValue;result["sparse_covered"]=geo.TerrainHeight(mesh,52.5,12.5).HasValue;
                    result["density_transition_covered"]=geo.TerrainHeight(mesh,22.5,12.5).HasValue;
                    result["passed"]=(bool)result["saved_readback"] && (bool)result["dense_covered"] && (bool)result["sparse_covered"] && (bool)result["density_transition_covered"] && (int)geo.LastTerrainBoundaryReport["removed_face_count"]==0;return result;
                }
            });
            run("dense_contour_strip",()=>
            {
                var points=new List<Point3d>();var edges=new List<IList<Point3d>>();foreach(int y in new[]{0,20}){var line=new List<Point3d>();for(int x=0;x<=30;x++)line.Add(Elevation(x,y));points.AddRange(line);edges.Add(line);}
                using(var mesh=geo.BuildTerrainMeshPatch(points,edges,null,null,true,4))
                {
                    var result=Saved(mesh,output,"dense-contour-strip",points);result["range"]=geo.LastTerrainBoundaryReport.DeepClone();result["between_contours_covered"]=geo.TerrainHeight(mesh,15.5,10).HasValue;
                    result["passed"]=(bool)result["saved_readback"] && (bool)result["between_contours_covered"] && (int)geo.LastTerrainBoundaryReport["removed_face_count"]==0;return result;
                }
            });
            run("isolated_planar_point",()=>
            {
                var points=new List<Point3d>();for(int y=0;y<=20;y++)for(int x=0;x<=20;x++)points.Add(Elevation(x,y));points.Add(Elevation(1000,1000));
                using(var mesh=geo.BuildTerrainMeshPatch(points,new List<IList<Point3d>>(),null,null,true,4))
                {
                    var result=Saved(mesh,output,"isolated-planar-point",points);result["range"]=geo.LastTerrainBoundaryReport.DeepClone();result["outside_empty"]=!geo.TerrainHeight(mesh,500,500).HasValue;
                    result["passed"]=(bool)result["saved_readback"] && (bool)result["outside_empty"] && mesh.GetBoundingBox(true).Max.X<=20;return result;
                }
            });
            run("xy_boundary_and_hole",()=>
            {
                var points=new List<Point3d>();for(int y=0;y<=20;y++)for(int x=0;x<=20;x++)points.Add(Elevation(x,y));
                var outer=Rectangle(2.5,2.5,17.5,17.5);var hole=Rectangle(6.3,6.3,10.7,10.7);
                using(var mesh=geo.BuildTerrainMeshPatch(points,new List<IList<Point3d>>(),outer,new List<Polyline>{hole},true,4))
                {
                    var result=Saved(mesh,output,"xy-boundary-and-hole",points,outer,new List<Polyline>{hole});result["range"]=geo.LastTerrainBoundaryReport.DeepClone();
                    double area=ProjectedArea(mesh);result["xy_area"]=area;result["expected_area"]=225-4.4*4.4;
                    result["hole_empty"]=!geo.TerrainHeight(mesh,8,8).HasValue;result["outside_empty"]=!geo.TerrainHeight(mesh,1,1).HasValue;
                    result["interpolated_z_exact"]=Enumerable.Range(0,mesh.Vertices.Count).All(n=>{var p=mesh.Vertices.Point3dAt(n);return Math.Abs(p.Z-Elevation(p.X,p.Y).Z)<1e-7;});
                    result["passed"]=(bool)result["saved_readback"] && (bool)result["hole_empty"] && (bool)result["outside_empty"] && (bool)result["interpolated_z_exact"] && Math.Abs(area-(225-4.4*4.4))<1e-6;return result;
                }
            });
            run("exact_concave_boundary",()=>
            {
                var points=new List<Point3d>();for(int y=0;y<=20;y++)for(int x=0;x<=20;x++)points.Add(Elevation(x,y));
                var outer=new Polyline(new[]{new Point3d(2.5,2.5,0),new Point3d(17.5,2.5,0),new Point3d(17.5,17.5,0),new Point3d(12.5,17.5,0),new Point3d(12.5,7.5,0),new Point3d(7.5,7.5,0),new Point3d(7.5,17.5,0),new Point3d(2.5,17.5,0),new Point3d(2.5,2.5,0)});
                using(var mesh=geo.BuildTerrainMeshPatch(points,new List<IList<Point3d>>(),outer,null,true,4))
                {
                    var result=Saved(mesh,output,"exact-concave-boundary",points,outer);result["range"]=geo.LastTerrainBoundaryReport.DeepClone();result["xy_area"]=ProjectedArea(mesh);
                    result["notch_empty"]=!geo.TerrainHeight(mesh,10,15).HasValue;
                    result["passed"]=(bool)result["saved_readback"] && (bool)result["notch_empty"] && Math.Abs(ProjectedArea(mesh)-175)<1e-6;return result;
                }
            });
            run("small_hole_in_coarse_triangle",()=>
            {
                var points=new List<Point3d>{Elevation(0,0),Elevation(20,0),Elevation(20,20),Elevation(0,20)};
                using(var mesh=geo.BuildTerrainMeshPatch(points,new List<IList<Point3d>>(),Rectangle(0,0,20,20),new List<Polyline>{Rectangle(7.3,8.4,7.7,8.8)},true,4))
                {
                    var result=Saved(mesh,output,"small-hole-in-coarse-triangle",points,Rectangle(0,0,20,20),new List<Polyline>{Rectangle(7.3,8.4,7.7,8.8)});result["range"]=geo.LastTerrainBoundaryReport.DeepClone();result["xy_area"]=ProjectedArea(mesh);
                    result["hole_empty"]=!geo.TerrainHeight(mesh,7.5,8.6).HasValue;
                    result["passed"]=(bool)result["saved_readback"] && (bool)result["hole_empty"] && Math.Abs(ProjectedArea(mesh)-399.84)<1e-6;return result;
                }
            });
            run("large_world_coordinates",()=>
            {
                const double originX=34567890,originY=5678901;var points=new List<Point3d>();for(int y=0;y<=10;y++)for(int x=0;x<=10;x++)points.Add(new Point3d(originX+x,originY+y,100+.2*x+.1*y));
                using(var mesh=geo.BuildTerrainMeshPatch(points,new List<IList<Point3d>>(),Rectangle(originX+.25,originY+.25,originX+9.75,originY+9.75),null,true,4))
                {
                    var result=Saved(mesh,output,"large-world-coordinates",points,Rectangle(originX+.25,originY+.25,originX+9.75,originY+9.75));result["range"]=geo.LastTerrainBoundaryReport.DeepClone();result["xy_area"]=ProjectedArea(mesh);
                    result["source_and_interpolated_z"]=Enumerable.Range(0,mesh.Vertices.Count).All(n=>{var p=mesh.Vertices.Point3dAt(n);return Math.Abs(p.Z-(100+.2*(p.X-originX)+.1*(p.Y-originY)))<1e-7;});
                    result["passed"]=(bool)result["saved_readback"] && (bool)result["retained_source_xyz_exact"] && (bool)result["source_and_interpolated_z"] && Math.Abs(ProjectedArea(mesh)-90.25)<1e-6;return result;
                }
            });
            run("irregular_measured_source_xyz",()=>
            {
                const double originX=624500.123456789,originY=3481500.987654321;var points=new List<Point3d>();
                for(int y=0;y<=20;y++)for(int x=0;x<=20;x++)points.Add(new Point3d(originX+x+.07*Math.Sin(x+y*.7),originY+y+.06*Math.Cos(y+x*.3),421.23456789+.2*x+.1*y+.12*Math.Sin(x*y)));
                var outer=Rectangle(originX+2.5,originY+2.5,originX+17.5,originY+17.5);
                using(var mesh=geo.BuildTerrainMeshPatch(points,new List<IList<Point3d>>(),outer,null,true,4))
                {
                    var result=Saved(mesh,output,"irregular-measured-source-xyz",points,outer);result["range"]=geo.LastTerrainBoundaryReport.DeepClone();
                    result["passed"]=(bool)result["saved_readback"] && (bool)result["all_required_source_xyz_exact_and_face_referenced"];return result;
                }
            });
        }
        report["passed"]=passed;CalculationEngine.WriteJson(Path.Combine(output,"terrain-range-report.json"),report);return passed ? 0 : 1;
    }

    static Point3d Elevation(double x,double y){return new Point3d(x,y,100+.2*x+.1*y);}
    static Polyline Rectangle(double minX,double minY,double maxX,double maxY)
    {return new Polyline(new[]{new Point3d(minX,minY,0),new Point3d(maxX,minY,0),new Point3d(maxX,maxY,0),new Point3d(minX,maxY,0),new Point3d(minX,minY,0)});}
    static double ProjectedArea(Mesh mesh)
    {double area=0;foreach(var f in mesh.Faces){var a=mesh.Vertices.Point3dAt(f.A);var b=mesh.Vertices.Point3dAt(f.B);var c=mesh.Vertices.Point3dAt(f.C);area+=Math.Abs((b.X-a.X)*(c.Y-a.Y)-(b.Y-a.Y)*(c.X-a.X))/2;}return area;}
    static JObject Saved(Mesh mesh,string output,string name,IList<Point3d> sources,Polyline boundary=null,IList<Polyline> holes=null)
    {
        var result=new JObject();string path=Path.Combine(output,name+".3dm");
        using(var model=new Rhino.FileIO.File3dm()){model.Settings.ModelUnitSystem=UnitSystem.Meters;model.AllLayers.Add(new Layer{Name="验收地形"});model.Objects.AddMesh(mesh,new ObjectAttributes{Name=name,LayerIndex=0});if(!model.Write(path,8))throw new IOException("地形保存失败");}
        string readLog;using(var reopened=Rhino.FileIO.File3dm.ReadWithLog(path,out readLog))
        {
            if(reopened==null)throw new IOException("地形保存文件无法回读："+readLog);var savedObject=reopened.Objects.FirstOrDefault(item=>item!=null && item.Geometry is Mesh);var saved=savedObject==null ? null : savedObject.Geometry as Mesh;result["saved_readback"]=saved!=null && saved.IsValid && saved.Vertices.Count==mesh.Vertices.Count && saved.Faces.Count==mesh.Faces.Count
                && Enumerable.Range(0,mesh.Vertices.Count).All(n=>saved.Vertices.Point3dAt(n)==mesh.Vertices.Point3dAt(n)) && Enumerable.Range(0,mesh.Faces.Count).All(n=>saved.Faces[n]==mesh.Faces[n]);
        }
        var sourceXY=sources.ToDictionary(p=>new Point2d(p.X,p.Y),p=>p);result["retained_source_xyz_exact"]=Enumerable.Range(0,mesh.Vertices.Count).All(n=>{var p=mesh.Vertices.Point3dAt(n);Point3d original;return !sourceXY.TryGetValue(new Point2d(p.X,p.Y),out original) || p==original;});
        if(boundary!=null)
        {
            var anchor=sources[0];var curves=new[]{boundary}.Concat(holes??new List<Polyline>()).Select(loop=>new PolylineCurve(loop.Select(p=>new Point3d(p.X-anchor.X,p.Y-anchor.Y,0)))).ToArray();
            try
            {
                var referenced=new HashSet<Point3d>();foreach(var face in mesh.Faces){referenced.Add(mesh.Vertices.Point3dAt(face.A));referenced.Add(mesh.Vertices.Point3dAt(face.B));referenced.Add(mesh.Vertices.Point3dAt(face.C));}
                var required=sources.Where(p=>{var xy=new Point3d(p.X-anchor.X,p.Y-anchor.Y,0);return curves[0].Contains(xy,Plane.WorldXY,1e-8)!=PointContainment.Outside && !curves.Skip(1).Any(curve=>curve.Contains(xy,Plane.WorldXY,1e-8)==PointContainment.Inside);}).ToList();
                int missing=required.Count(p=>!referenced.Contains(p));result["required_source_count"]=required.Count;result["missing_or_changed_required_sources"]=missing;
                result["all_required_source_xyz_exact_and_face_referenced"]=missing==0;if(missing>0)throw new InvalidOperationException("验收回查有效域内源 XYZ 遗漏或改变："+missing);
            }
            finally{foreach(var curve in curves)curve.Dispose();}
        }
        result["model_path"]=path;result["model_sha256"]=CalculationEngine.HashFile(path);result["vertex_count"]=mesh.Vertices.Count;result["face_count"]=mesh.Faces.Count;return result;
    }
}
