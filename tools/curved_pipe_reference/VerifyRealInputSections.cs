// 直接核验冻结真实案例的原始施工断面，不执行土石方三维布尔成品计算。
using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Reflection;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.CompilerServices;
using Rhino.Geometry;
using Newtonsoft.Json.Linq;
using QxEarthwork.Rhino8;

public static class VerifyRealInputSections
{
    static string SystemPath;

    // 按调用时的测量表示、原生几何 CRC 和显示代理 CRC 绑定所有角色，禁止仅凭输入文件名复用参考量。
    public static JObject InputSignature(NativeGeometry geometry,Dictionary<string,List<Mesh>> groups,JArray pair)
    {
        var roles=new JObject();
        foreach(var group in groups)
        {
            var shapes=new JArray();
            foreach(var mesh in group.Value)
            using(var shape=geometry.MeasurementGeometry(mesh))
            {
                var bounds=shape.GetBoundingBox(true);
                shapes.Add(new JObject(new JProperty("measurement_type",shape.GetType().FullName),
                    new JProperty("measurement_crc",shape.DataCRC(0).ToString("X8")),new JProperty("proxy_crc",mesh.DataCRC(0).ToString("X8")),
                    new JProperty("bounds",new JArray(bounds.Min.X,bounds.Min.Y,bounds.Min.Z,bounds.Max.X,bounds.Max.Y,bounds.Max.Z))));
            }
            roles[group.Key]=shapes;
        }
        var direction=NativeGeometry.Point(pair[1]["origin"])-NativeGeometry.Point(pair[0]["origin"]);direction.Z=0;
        if(!direction.Unitize())direction=Vector3d.XAxis;
        return new JObject(new JProperty("roles",roles),new JProperty("sections",pair.DeepClone()),
            new JProperty("axis_origin",pair[0]["origin"].DeepClone()),new JProperty("axis_direction",new JArray(direction.X,direction.Y,direction.Z)));
    }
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
        var watch=Stopwatch.StartNew();int requested=Int32.Parse(args[3]);
        using(var core=new Rhino.Runtime.InProcess.RhinoCore(new[]{"/nosplash","/notemplate"},Rhino.Runtime.InProcess.WindowStyle.NoWindow))
        {
            var snapshot=JObject.Parse(File.ReadAllText(args[1],Encoding.UTF8));
            var engine=new CalculationEngine((double)snapshot["settings"]["linear_tolerance"]);var geometry=engine.Geometry;
            var terrain=geometry.ReadMesh(JObject.Parse(File.ReadAllText(Path.Combine(args[2],(string)snapshot["terrain"]["mesh_path"]),Encoding.UTF8)));
            var bounds=terrain.GetBoundingBox(true);var anchor=new Point3d(bounds.Center.X,bounds.Center.Y,bounds.Min.Z);
            var local=Transform.Translation(-anchor.X,-anchor.Y,-anchor.Z);terrain.Transform(local);
            var groups=new Dictionary<string,List<Mesh>>();
            foreach(string key in new[]{"domain","original","excavation","material","permanent","target","restore"})groups[key]=new List<Mesh>();
            var spans=new List<Mesh>();JArray selected=null;string assetId=null;int current=0;
            foreach(JObject asset in (JArray)snapshot["assets"])
            {
                if(asset["enabled"]!=null && !(bool)asset["enabled"])continue;
                var sections=(JArray)asset["geometry_sections"];
                foreach(JObject section in sections)
                {
                    var point=NativeGeometry.Point(section["origin"]);point.Transform(local);section["origin"]=NativeGeometry.PointJson(point);
                    foreach(string role in new[]{"domain","excavation","target","permanent","measured","open_air"})
                        foreach(JArray ring in (JArray)(section[role]??new JArray()))foreach(JArray p in ring)p[1]=(double)p[1]-anchor.Z;
                }
                foreach(JArray rail in (JArray)(asset["pipe_axes"]??new JArray()))for(int n=0;n<rail.Count;n++)
                {var point=NativeGeometry.Point(rail[n]);point.Transform(local);rail[n]=NativeGeometry.PointJson(point);}
                var domain=geometry.LoftRegions(sections,"domain");
                groups["excavation"].AddRange(geometry.LoftRegions(sections,"excavation"));
                groups["material"].AddRange(geometry.LoftRegions(sections,"measured"));
                string permanent=(string)(asset["permanent_mode"]??asset["construction"]["permanent_mode"]);
                groups["permanent"].AddRange(permanent=="native_pipe" ? geometry.PipeSolids(asset,args[2],local) : geometry.LoftRegions(sections,"permanent"));
                if(sections[0]["open_air"]!=null)groups["permanent"].AddRange(geometry.LoftRegions(sections,"open_air"));
                string mode=(string)(asset["target_mode"]??asset["construction"]["target_mode"]);
                if(mode=="union_terrain" || mode=="restore_terrain")groups["restore"].AddRange(domain);
                if(mode=="union_terrain" || mode=="finished_profile")groups["target"].AddRange(geometry.LoftRegions(sections,"target"));
                for(int n=0;n<sections.Count-1;n++)
                {
                    var pair=new JArray(sections[n].DeepClone(),sections[n+1].DeepClone());var cell=geometry.LoftRegions(pair,"domain");spans.AddRange(cell);
                    if(current++==requested){selected=pair;assetId=(string)asset["asset_id"];groups["domain"].AddRange(cell);}
                }
            }
            if(selected==null)throw new ArgumentException("分段索引越界");
            groups["original"]=geometry.ClipTerrainSolids(terrain,spans,(double)snapshot["settings"]["base_z"]-anchor.Z);
            var brepMethod=typeof(NativeGeometry).GetMethod("BrepFor",BindingFlags.Instance|BindingFlags.NonPublic);
            foreach(var mesh in groups.Values.SelectMany(group=>group))using(var native=(Brep)brepMethod.Invoke(geometry,new object[]{mesh})){}
            var signature=InputSignature(geometry,groups,selected);
            if(args.Length>5 && args[5]=="--signatures-only")
            {
                var signatureReport=new JObject(new JProperty("test_only",true),new JProperty("cell_index",requested),new JProperty("asset_id",assetId),
                    new JProperty("snapshot_sha256",CalculationEngine.HashFile(args[1])),new JProperty("probe_sha256",CalculationEngine.HashFile(typeof(VerifyRealInputSections).Assembly.Location)),
                    new JProperty("input_geometry_signature",signature),new JProperty("seconds",watch.Elapsed.TotalSeconds));
                CalculationEngine.WriteJson(args[4],signatureReport);return 0;
            }
            var method=typeof(CalculationEngine).GetMethod("SourceReferenceVolumes",BindingFlags.Instance|BindingFlags.NonPublic);
            var quantity=(Dictionary<string,double>)method.Invoke(engine,new object[]{groups["domain"],selected,groups["original"],groups["excavation"],groups["material"],groups["permanent"],groups["target"],groups["restore"]});
            var result=new JObject(new JProperty("test_only",true),new JProperty("passed",true),new JProperty("cell_index",requested),new JProperty("asset_id",assetId),
                new JProperty("method","production_input_sections_without_earthwork_boolean"),new JProperty("snapshot_sha256",CalculationEngine.HashFile(args[1])),
                new JProperty("probe_sha256",CalculationEngine.HashFile(typeof(VerifyRealInputSections).Assembly.Location)),new JProperty("seconds",watch.Elapsed.TotalSeconds),
                new JProperty("input_geometry_signature",signature),
                new JProperty("volumes",new JObject(quantity.Select(pair=>new JProperty(pair.Key,pair.Value)))));
            CalculationEngine.WriteJson(args[4],result);Console.WriteLine(result.ToString());return 0;
        }
    }
}
