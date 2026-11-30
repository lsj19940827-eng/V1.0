// 将已完整核对的源顶点另存为用户可直接操作的 Rhino 点云，不抽稀或改动高程。
using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Text;
using Rhino;
using Rhino.Geometry;
using Rhino.DocObjects;
using Rhino.FileIO;
using Newtonsoft.Json.Linq;
using QxEarthwork.Rhino8;

public static class TerrainPointCloudFiles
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
        using(var core=new Rhino.Runtime.InProcess.RhinoCore(new[]{"/nosplash","/notemplate"},Rhino.Runtime.InProcess.WindowStyle.NoWindow))
        using(var source=File3dm.Read(args[2]))
        using(var target=new File3dm())
        {
            var item=source.Objects.FirstOrDefault(obj=>obj!=null && obj.Geometry is Mesh);
            if(item==null)throw new IOException("核对后的源模型不含地形网格");
            var mesh=(Mesh)item.Geometry;
            using(var cloud=new PointCloud())
            {
                var points=new Point3d[mesh.Vertices.Count];
                for(int index=0;index<points.Length;index++)points[index]=mesh.Vertices.Point3dAt(index);
                cloud.AddRange(points);
                target.Settings.ModelUnitSystem=UnitSystem.Meters;
                target.Settings.ModelAbsoluteTolerance=0.00001;
                target.AllLayers.Add(new Layer{Name=args[4],Color=System.Drawing.Color.FromArgb(40,110,180)});
                int layer=target.AllLayers.First(layerItem=>layerItem.Name==args[4]).Index;
                var attributes=new ObjectAttributes{Name=args[4],LayerIndex=layer};
                attributes.SetUserString("source_verified_mesh_sha256",CalculationEngine.HashFile(args[2]));
                attributes.SetUserString("point_selection","All verified original source vertices; no decimation");
                attributes.SetUserString("height_policy","GCD max at same XY; GCD priority over contours");
                target.Objects.AddPointCloud(cloud,attributes);
                target.Notes.Notes="完整测量点云，可直接选中后运行 MeshPatch。未抽稀，已按用户批准的 GCD 高程规则处理。";
                string log;
                if(!target.WriteWithLog(args[3],new File3dmWriteOptions{Version=8},out log))throw new IOException("点云文件写出失败："+log);
                using(var reopened=File3dm.Read(args[3]))
                {
                    var made=reopened.Objects.FirstOrDefault(obj=>obj!=null && obj.Geometry is PointCloud);
                    var readCloud=made==null ? null : made.Geometry as PointCloud;
                    if(readCloud==null || readCloud.Count!=points.Length)throw new IOException("点云独立回读数量不一致");
                    for(int index=0;index<points.Length;index++)
                        if(readCloud[index].Location!=points[index])throw new IOException("点云回读坐标不一致");
                }
                var report=new JObject(new JProperty("passed",true),new JProperty("point_count",points.Length),
                    new JProperty("source_mesh",Path.GetFullPath(args[2])),new JProperty("source_mesh_sha256",CalculationEngine.HashFile(args[2])),
                    new JProperty("point_cloud_path",Path.GetFullPath(args[3])),new JProperty("point_cloud_sha256",CalculationEngine.HashFile(args[3])),
                    new JProperty("full_xyz_exact_readback",true),new JProperty("automatic_decimation",false));
                CalculationEngine.WriteJson(args[3]+".audit.json",report);
                Console.WriteLine(report.ToString(Newtonsoft.Json.Formatting.None));return 0;
            }
        }
    }
}
