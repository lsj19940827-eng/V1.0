// 在冻结平地曲管用例上直接运行正式施工输入断面算法，不调用三维布尔差集。
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Text;
using Rhino.Geometry;
using Newtonsoft.Json.Linq;
using QxEarthwork.Rhino8;

public static class VerifyInputSections
{
    static string SystemPath;
    [STAThread] public static int Main(string[] args)
    {
        Console.OutputEncoding=new UTF8Encoding(false);SystemPath=args[0];
        Environment.SetEnvironmentVariable("PATH",SystemPath+";"+Environment.GetEnvironmentVariable("PATH"));
        AppDomain.CurrentDomain.AssemblyResolve+=delegate(object sender,ResolveEventArgs request)
        {string path=Path.Combine(SystemPath,new AssemblyName(request.Name).Name+".dll");return File.Exists(path)?Assembly.LoadFrom(path):null;};
        try{return Run(args);}catch(Exception error){Console.Error.WriteLine(error);return 1;}
    }

    [MethodImpl(MethodImplOptions.NoInlining)] static int Run(string[] args)
    {
        var snapshot=JObject.Parse(File.ReadAllText(args[1],Encoding.UTF8));
        var asset=(JObject)snapshot["assets"][0];var sections=(JArray)asset["geometry_sections"];
        double tolerance=(double)snapshot["settings"]["linear_tolerance"];
        using(var core=new Rhino.Runtime.InProcess.RhinoCore(new[]{"/nosplash","/notemplate"},Rhino.Runtime.InProcess.WindowStyle.NoWindow))
        {
            var engine=new CalculationEngine(tolerance);var geometry=engine.Geometry;
            var domain=geometry.LoftRegions(sections,"domain");var excavation=geometry.LoftRegions(sections,"excavation");
            var material=geometry.LoftRegions(sections,"measured");
            var permanent=geometry.PipeSolids(asset,Path.GetDirectoryName(Path.GetFullPath(args[1])),Transform.Identity);
            var terrain=(JArray)snapshot["terrain"]["vertices"];double top=(double)terrain[0][2];
            if(terrain.Any(point=>Math.Abs((double)point[2]-top)>1e-10)
                || excavation.Any(mesh=>mesh.GetBoundingBox(true).Max.Z>top+tolerance)
                || (string)asset["target_mode"]!="restore_terrain")
                throw new InvalidOperationException("专用探针仅适用于全槽处于平地以下且恢复原地形的冻结案例");
            // 本例开挖体完全在原状土中，剖切域内用 E 作为原状土即可得到相同施工集合。
            var method=typeof(CalculationEngine).GetMethod("SourceReferenceVolumes",BindingFlags.Instance|BindingFlags.NonPublic);
            var quantities=new Dictionary<string,double>{{"cut",0},{"backfill",0},{"embankment",0}};
            for(int index=0;index<sections.Count-1;index++)
            {
                var pair=new JArray(sections[index].DeepClone(),sections[index+1].DeepClone());
                var cell=geometry.LoftRegions(pair,"domain");
                var part=(Dictionary<string,double>)method.Invoke(engine,new object[]{cell,pair,excavation,excavation,material,permanent,new List<Mesh>(),domain});
                foreach(string key in quantities.Keys.ToArray())quantities[key]+=part[key];
                Console.WriteLine("CELL "+index+" cut="+part["cut"]+" backfill="+part["backfill"]);
            }
            var reference=JObject.Parse(File.ReadAllText(args[2],Encoding.UTF8));
            double expected=(double)reference["expected_totals"]["backfill_volume"];
            var legacy=JObject.Parse(File.ReadAllText(args[3],Encoding.UTF8));double wrong=(double)legacy["minus_pipe"]["volume"];
            double limit=Math.Max((double)snapshot["settings"]["volume_absolute_tolerance"],
                (double)snapshot["settings"]["section_relative_tolerance"]*Math.Max(wrong,quantities["backfill"]));
            var output=new JObject(new JProperty("test_only",true),new JProperty("method","production_input_sections_without_production_boolean"),
                new JProperty("snapshot_sha256",CalculationEngine.HashFile(args[1])),
                new JProperty("probe_sha256",CalculationEngine.HashFile(typeof(VerifyInputSections).Assembly.Location)),
                new JProperty("source_reference_cut",quantities["cut"]),new JProperty("source_reference_backfill",quantities["backfill"]),
                new JProperty("independent_mesh_reference_backfill",expected),new JProperty("reference_difference",quantities["backfill"]-expected),
                new JProperty("legacy_incorrect_backfill",wrong),new JProperty("legacy_difference",wrong-quantities["backfill"]),
                new JProperty("production_section_allowed_difference",limit),new JProperty("legacy_error_rejected",Math.Abs(wrong-quantities["backfill"])>limit),
                new JProperty("passed",Math.Abs(quantities["backfill"]-expected)<=0.005 && Math.Abs(wrong-quantities["backfill"])>limit));
            CalculationEngine.WriteJson(args[4],output);Console.WriteLine(output.ToString());
            return (bool)output["passed"]?0:1;
        }
    }
}
