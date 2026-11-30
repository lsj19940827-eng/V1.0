// 生成桌面联动验收的固定输入，不接管或操作用户的 Rhino 文档。
using System;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using Rhino;
using Rhino.Geometry;
using Rhino.FileIO;
using Rhino.DocObjects;

public static class DesktopFixture
{
    static string system;
    [STAThread]
    public static int Main(string[] args)
    {
        system=args[0];
        System.Environment.SetEnvironmentVariable("PATH",system+";"+System.Environment.GetEnvironmentVariable("PATH"));
        AppDomain.CurrentDomain.AssemblyResolve+=delegate(object sender,ResolveEventArgs e) {
            string path=Path.Combine(system,new AssemblyName(e.Name).Name+".dll");
            return File.Exists(path)?Assembly.LoadFrom(path):null;
        };
        return Run(args[1]);
    }
    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Run(string output)
    {
        using(var core=new Rhino.Runtime.InProcess.RhinoCore(new[]{"/nosplash","/notemplate"},Rhino.Runtime.InProcess.WindowStyle.NoWindow))
        using(var file=new File3dm())
        {
            file.Settings.ModelUnitSystem=UnitSystem.Meters;
            file.Settings.ModelAbsoluteTolerance=0.001;
            var mesh=new Mesh();
            mesh.Vertices.Add(-5,-60,100);mesh.Vertices.Add(25,-60,100);
            mesh.Vertices.Add(25,60,100);mesh.Vertices.Add(-5,60,100);
            mesh.Faces.AddFace(0,1,2);mesh.Faces.AddFace(0,2,3);
            mesh.Normals.ComputeNormals();
            file.AllLayers.Add(new Layer{Name="TEST 天然地形",Color=System.Drawing.Color.SaddleBrown});
            file.AllLayers.Add(new Layer{Name="TEST 明渠空间轴线",Color=System.Drawing.Color.Blue});
            int terrainLayer=0,axisLayer=1;
            file.Objects.AddMesh(mesh,new ObjectAttributes{Name="TEST 地形100米",LayerIndex=terrainLayer});
            file.Objects.AddCurve(new LineCurve(new Point3d(0,0,99.2),new Point3d(20,0,99.2)),
                new ObjectAttributes{Name="TEST 明渠20米",LayerIndex=axisLayer});
            if(!file.Write(output,8))throw new IOException("桌面测试输入保存失败");
            Console.WriteLine(output);return 0;
        }
    }
}
