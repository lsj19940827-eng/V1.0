// Rhino 原生运行条件探针；所有几何均在专用无界面实例中。
using System;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;

namespace QxEarthwork.Rhino8
{
    public static class NativeProbe
    {
        static string RhinoPath;

        [STAThread]
        public static int Main(string[] args)
        {
            RhinoPath = args.Length > 0 ? args[0] : @"F:\Program Files\Rhino 8\System";
            Environment.SetEnvironmentVariable("PATH", RhinoPath + ";" + Environment.GetEnvironmentVariable("PATH"));
            AppDomain.CurrentDomain.AssemblyResolve += delegate(object sender, ResolveEventArgs e)
            {
                string candidate = Path.Combine(RhinoPath, new AssemblyName(e.Name).Name + ".dll");
                return File.Exists(candidate) ? Assembly.LoadFrom(candidate) : null;
            };
            try { return Run(args); }
            catch (Exception e) { Console.Error.WriteLine(e.ToString()); return 1; }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static int Run(string[] args)
        {
            Console.WriteLine("RHINO_CORE_START");
            using (var core = new Rhino.Runtime.InProcess.RhinoCore(new string[] { "/nosplash", "/notemplate" }, Rhino.Runtime.InProcess.WindowStyle.NoWindow))
            {
                Console.WriteLine("RHINO_CORE_READY " + Rhino.RhinoApp.Version);
                var points = new Rhino.Geometry.Point3d[] {
                    new Rhino.Geometry.Point3d(0,0,0), new Rhino.Geometry.Point3d(10,0,1),
                    new Rhino.Geometry.Point3d(10,10,3), new Rhino.Geometry.Point3d(0,10,2),
                    new Rhino.Geometry.Point3d(5,5,1.5)
                };
                using (var mesh = Rhino.Geometry.Mesh.CreateFromTessellation(points, null, Rhino.Geometry.Plane.WorldXY, false))
                {
                    if (mesh == null || !mesh.IsValid) throw new InvalidOperationException("Native tessellation failed");
                    Console.WriteLine("TESS_OK vertices=" + mesh.Vertices.Count + " faces=" + mesh.Faces.Count);
                    for (int i=0;i<mesh.Vertices.Count;i++) Console.WriteLine("VERTEX " + mesh.Vertices.Point3dAt(i));
                }
                using (var plan = new Rhino.Geometry.LineCurve(new Rhino.Geometry.Point3d(0,0,0),new Rhino.Geometry.Point3d(10,5,0)))
                using (var view = new Rhino.Geometry.LineCurve(new Rhino.Geometry.Point3d(0,0,0),new Rhino.Geometry.Point3d(10,0,3)))
                {
                    var curves = Rhino.Geometry.Curve.CreateCurve2View(plan,view,Rhino.Geometry.Vector3d.ZAxis,Rhino.Geometry.Vector3d.YAxis,1e-6,1e-5);
                    if(curves == null || curves.Length != 1) throw new InvalidOperationException("Native two-view curve failed");
                    Console.WriteLine("CRV2VIEW_OK length=" + curves[0].GetLength());
                    foreach(var c in curves) c.Dispose();
                }
                using (var doc = Rhino.RhinoDoc.CreateHeadless(null))
                {
                    Console.WriteLine("HEADLESS_DOC_OK " + doc.RuntimeSerialNumber);
                    if (args.Length > 1)
                    {
                        bool imported = doc.Import(args[1]);
                        Console.WriteLine("IMPORT_RESULT " + imported + " objects=" + doc.Objects.Count);
                        if (!imported) return 2;
                    }
                }
                Console.WriteLine("NATIVE_PROBE_PASS");
            }
            return 0;
        }
    }
}
