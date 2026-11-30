// 在真实 Rhino 内核中查询两份已保存地形，区分 GCD 保持和等高线一致性。
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Text;
using Rhino;
using Rhino.Geometry;
using Rhino.Geometry.Intersect;
using Newtonsoft.Json.Linq;
using QxEarthwork.Rhino8;

public static class TerrainCompareProbe
{
    static string RuntimePath,PluginPath;
    [STAThread]
    public static int Main(string[] args)
    {
        RuntimePath=args[0];PluginPath=args[1];Console.OutputEncoding=new UTF8Encoding(false);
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
        var watch=System.Diagnostics.Stopwatch.StartNew();
        using(var core=new Rhino.Runtime.InProcess.RhinoCore(new[]{"/nosplash","/notemplate"},Rhino.Runtime.InProcess.WindowStyle.NoWindow))
        using(var gcdFile=Rhino.FileIO.File3dm.Read(args[2]))
        using(var combinedFile=Rhino.FileIO.File3dm.Read(args[3]))
        {
            if(gcdFile==null || combinedFile==null)throw new IOException("比较地形文件无法读取");
            var gcd=gcdFile.Objects.FirstOrDefault(item=>item.Geometry is Mesh).Geometry as Mesh;
            var combined=combinedFile.Objects.FirstOrDefault(item=>item.Geometry is Mesh).Geometry as Mesh;
            double gcdTop=gcd.GetBoundingBox(true).Max.Z+10000,combinedTop=combined.GetBoundingBox(true).Max.Z+10000;
            var gcdErrors=new List<double>();var combinedErrors=new List<double>();
            var gcdPointErrors=new List<double>();var combinedPointErrors=new List<double>();
            var differences=new List<double>();var examples=new JArray();var missingSamples=new JArray();
            var contourSamples=new JArray();JObject maximumExample=null;double maximumDifference=-1;
            int gcdMissing=0,combinedMissing=0,gcdZero=0,gcdPointMissing=0,combinedPointMissing=0;
            foreach(string line in File.ReadLines(args[4],Encoding.UTF8))
            {
                var item=JObject.Parse(line);var p=NativeGeometry.Point(item["xyz"]);bool isGcd=(string)item["layer"]=="GCD";
                double left=Intersection.MeshRay(gcd,new Ray3d(new Point3d(p.X,p.Y,gcdTop),-Vector3d.ZAxis));
                double right=Intersection.MeshRay(combined,new Ray3d(new Point3d(p.X,p.Y,combinedTop),-Vector3d.ZAxis));
                double? gcdZ=left<0 ? (double?)null : gcdTop-left;
                double? combinedZ=right<0 ? (double?)null : combinedTop-right;
                if(isGcd)
                {
                    if(p.Z==0)gcdZero++;
                    if(gcdZ.HasValue)gcdPointErrors.Add(Math.Abs(gcdZ.Value-p.Z));else gcdPointMissing++;
                    if(combinedZ.HasValue)combinedPointErrors.Add(Math.Abs(combinedZ.Value-p.Z));else combinedPointMissing++;
                }
                else
                {
                    if(gcdZ.HasValue)gcdErrors.Add(Math.Abs(gcdZ.Value-p.Z));else gcdMissing++;
                    if(combinedZ.HasValue)combinedErrors.Add(Math.Abs(combinedZ.Value-p.Z));else combinedMissing++;
                    if(gcdZ.HasValue && combinedZ.HasValue)differences.Add(Math.Abs(gcdZ.Value-combinedZ.Value));
                    var sample=new JObject(new JProperty("source_xyz",item["xyz"]),new JProperty("layer",item["layer"]),
                        new JProperty("gcd_mesh_z",gcdZ),new JProperty("combined_mesh_z",combinedZ),
                        new JProperty("gcd_abs_difference_m",gcdZ.HasValue ? (double?)Math.Abs(gcdZ.Value-p.Z) : null));
                    contourSamples.Add(sample);
                    if(!gcdZ.HasValue || !combinedZ.HasValue)missingSamples.Add(sample.DeepClone());
                    if(gcdZ.HasValue)
                    {
                        double difference=Math.Abs(gcdZ.Value-p.Z);
                        if(difference>1 && examples.Count<30)examples.Add(sample.DeepClone());
                        if(difference>maximumDifference)
                        {
                            maximumDifference=difference;maximumExample=(JObject)sample.DeepClone();
                            var hit=gcd.ClosestMeshPoint(new Point3d(p.X,p.Y,gcdZ.Value),0);
                            if(hit!=null)
                            {
                                var face=gcd.Faces[hit.FaceIndex];
                                maximumExample["gcd_face_index"]=hit.FaceIndex;
                                maximumExample["gcd_face_vertices"]=new JArray(NativeGeometry.PointJson(gcd.Vertices.Point3dAt(face.A)),
                                    NativeGeometry.PointJson(gcd.Vertices.Point3dAt(face.B)),NativeGeometry.PointJson(gcd.Vertices.Point3dAt(face.C)));
                            }
                        }
                    }
                }
            }
            var report=new JObject(new JProperty("rhino_version",RhinoApp.Version.ToString()),
                new JProperty("plugin_sha256",CalculationEngine.HashFile(PluginPath)),new JProperty("gcd_model_sha256",CalculationEngine.HashFile(args[2])),
                new JProperty("combined_model_sha256",CalculationEngine.HashFile(args[3])),new JProperty("samples_sha256",CalculationEngine.HashFile(args[4])),
                new JProperty("gcd_mesh_on_gcd",Stats(gcdPointErrors)),new JProperty("combined_mesh_on_gcd",Stats(combinedPointErrors)),
                new JProperty("gcd_mesh_on_contours",Stats(gcdErrors)),new JProperty("combined_mesh_on_contours",Stats(combinedErrors)),
                // 射线未命中只登记未返回插值，不能直接判断位于有效测量范围之外。
                new JProperty("gcd_contour_samples_without_interpolation",gcdMissing),new JProperty("combined_contour_samples_without_interpolation",combinedMissing),
                new JProperty("gcd_point_samples_without_interpolation",gcdPointMissing),new JProperty("combined_point_samples_without_interpolation",combinedPointMissing),
                new JProperty("between_meshes_on_contours",Stats(differences)),new JProperty("gcd_zero_height_count",gcdZero),new JProperty("examples",examples),
                new JProperty("maximum_difference_sample",maximumExample),new JProperty("missing_interpolation_samples",missingSamples),
                new JProperty("contour_sample_details_path",Path.GetFullPath(args[5])+".samples.json"),
                new JProperty("sample_comparison_basis","Original drawing elevation consistency; not independent surveyed accuracy"),
                new JProperty("elapsed_seconds",watch.Elapsed.TotalSeconds),new JProperty("completed",true));
            CalculationEngine.WriteJson(Path.GetFullPath(args[5])+".samples.json",new JObject(new JProperty("samples",contourSamples)));
            report["contour_sample_details_sha256"]=CalculationEngine.HashFile(Path.GetFullPath(args[5])+".samples.json");
            CalculationEngine.WriteJson(args[5],report);
            Console.WriteLine(report.ToString(Newtonsoft.Json.Formatting.None));return 0;
        }
    }

    static JObject Stats(List<double> values)
    {
        values.Sort();if(values.Count==0)return new JObject(new JProperty("count",0));
        return new JObject(new JProperty("count",values.Count),new JProperty("mean_abs_m",values.Average()),
            new JProperty("rmse_m",Math.Sqrt(values.Sum(value=>value*value)/values.Count)),new JProperty("median_abs_m",values[values.Count/2]),
            new JProperty("p95_abs_m",values[(int)(.95*(values.Count-1))]),new JProperty("max_abs_m",values[values.Count-1]),
            new JProperty("over_1m_count",values.Count(value=>value>1)));
    }
}
