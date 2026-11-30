// Rhino 命令入口；工程来源选择和曲线构造都在可见文档中执行。
using System;
using System.Runtime.InteropServices;
using Rhino;
using Rhino.Commands;
using Rhino.DocObjects;
using Rhino.Geometry;
using Rhino.Input;
using Rhino.Input.Custom;
using Rhino.PlugIns;
using Newtonsoft.Json.Linq;

namespace QxEarthwork.Rhino8
{
    [Guid("C139AA29-8E5F-42DB-AEE5-8337CBECF37C")]
    public sealed class EarthworkPlugin : PlugIn
    {
        public static EarthworkPlugin Instance;
        public BridgeClient Client;
        public EarthworkPlugin() {Instance=this;}
        protected override LoadReturnCode OnLoad(ref string errorMessage) {return LoadReturnCode.Success;}
        protected override void OnShutdown() {if(Client!=null) Client.Dispose();}
        public static BridgeClient Connected()
        {if(Instance==null || Instance.Client==null) throw new InvalidOperationException("请先运行 QxConnect 连接渠系软件");return Instance.Client;}
    }

    public sealed class ConnectCommand : Command
    {
        public override string EnglishName {get {return "QxConnect";}}
        protected override Result RunCommand(RhinoDoc doc,RunMode mode)
        {
            string path=String.Empty;
            if(RhinoGet.GetString("主程序显示的发现文件路径",false,ref path)!=Result.Success) return Result.Cancel;
            try
            {
                if(EarthworkPlugin.Instance.Client!=null) EarthworkPlugin.Instance.Client.Dispose();
                EarthworkPlugin.Instance.Client=new BridgeClient(path,doc);
                RhinoApp.WriteLine("渠系联动已连接，文档 "+EarthworkPlugin.Instance.Client.DocumentId);return Result.Success;
            }
            catch(Exception e) {RhinoApp.WriteLine(e.Message);return Result.Failure;}
        }
    }

    public sealed class UnitsToMetersCommand : Command
    {
        public override string EnglishName {get {return "QxUnitsToMeters";}}
        protected override Result RunCommand(RhinoDoc doc,RunMode mode)
        {
            try
            {
                var client=EarthworkPlugin.Instance.Client;
                if(client!=null && client.Document==doc && client.IsCalculationRunning)
                    throw new InvalidOperationException("请先取消或完成当前挖填计算，再换算文档单位");
                var record=NativeUnits.ConvertDocumentToMeters(doc);
                if((bool)record["converted"] && client!=null && client.Document==doc)
                {
                    client.Dispose();EarthworkPlugin.Instance.Client=null;
                }
                doc.Views.Redraw();
                RhinoApp.WriteLine((bool)record["converted"]
                    ? "已按文档声明单位将几何和精度换算为米；请运行 QxConnect 连接并重新选择地形。原文件仅在自行保存后更新。"
                    : "当前文档已经采用米制，几何保持不变。");
                return Result.Success;
            }
            catch(Exception e){RhinoApp.WriteLine(e.Message);return Result.Failure;}
        }
    }

    public sealed class TerrainCommand : Command
    {
        public override string EnglishName {get {return "QxTerrain";}}
        protected override Result RunCommand(RhinoDoc doc,RunMode mode)
        {try {EarthworkPlugin.Connected().SelectTerrain(new JObject());return Result.Success;}catch(Exception e){RhinoApp.WriteLine(e.Message);return Result.Failure;}}
    }

    public sealed class StageCommand : Command
    {
        public override string EnglishName {get {return "QxShowStage";}}
        protected override Result RunCommand(RhinoDoc doc,RunMode mode)
        {
            string role="all";if(RhinoGet.GetString("阶段 all/terrain/structure/cut/backfill/embankment",false,ref role)!=Result.Success)return Result.Cancel;
            try {EarthworkPlugin.Connected().ShowStage(role);return Result.Success;}catch(Exception e){RhinoApp.WriteLine(e.Message);return Result.Failure;}
        }
    }

    public sealed class SectionCommand : Command
    {
        public override string EnglishName {get {return "QxSection";}}
        protected override Result RunCommand(RhinoDoc doc,RunMode mode)
        {
            double station=0;if(RhinoGet.GetNumber("真实剖切桩号（米）",false,ref station)!=Result.Success)return Result.Cancel;
            try {var data=new JObject();data["station"]=station;EarthworkPlugin.Connected().Section(data);return Result.Success;}catch(Exception e){RhinoApp.WriteLine(e.Message);return Result.Failure;}
        }
    }

    public sealed class SelectCommand : Command
    {
        public override string EnglishName {get {return "QxSelect";}}
        protected override Result RunCommand(RhinoDoc doc,RunMode mode)
        {
            string id=String.Empty;if(RhinoGet.GetString("建筑物稳定ID",false,ref id)!=Result.Success)return Result.Cancel;
            try {var data=new JObject();data["asset_id"]=id;EarthworkPlugin.Connected().Select(data);return Result.Success;}catch(Exception e){RhinoApp.WriteLine(e.Message);return Result.Failure;}
        }
    }

    public sealed class AxisTwoViewCommand : Command
    {
        public override string EnglishName {get {return "QxAxis2View";}}
        protected override Result RunCommand(RhinoDoc doc,RunMode mode)
        {
            ObjRef plan,profile;
            if(RhinoGet.GetOneObject("选择 XY 平面投影曲线",false,ObjectType.Curve,out plan)!=Result.Success)return Result.Cancel;
            if(RhinoGet.GetOneObject("选择 XZ 正投影曲线（横坐标为世界X，不是累计桩号）",false,ObjectType.Curve,out profile)!=Result.Success)return Result.Cancel;
            var curves=Curve.CreateCurve2View(plan.Curve(),profile.Curve(),Vector3d.ZAxis,Vector3d.YAxis,doc.ModelAbsoluteTolerance,doc.ModelAngleToleranceRadians);
            if(curves==null || curves.Length==0){RhinoApp.WriteLine("两条正投影视图不能构成空间线");return Result.Failure;}
            foreach(var curve in curves) using(curve) doc.Objects.AddCurve(curve,new ObjectAttributes{Name="双视图原生空间轴线"});
            doc.Views.Redraw();return Result.Success;
        }
    }

    public sealed class AxisStationCommand : Command
    {
        public override string EnglishName {get {return "QxAxisStation";}}
        protected override Result RunCommand(RhinoDoc doc,RunMode mode)
        {
            ObjRef plan,profile;
            if(RhinoGet.GetOneObject("选择 XY 平面线路",false,ObjectType.Curve,out plan)!=Result.Success)return Result.Cancel;
            if(RhinoGet.GetOneObject("选择桩号-高程纵断多段线（X=桩号,Y=高程）",false,ObjectType.Curve,out profile)!=Result.Success)return Result.Cancel;
            Polyline polyline;if(!profile.Curve().TryGetPolyline(out polyline)){RhinoApp.WriteLine("纵断须为保留坡折点的多段线");return Result.Failure;}
            double start=polyline[0].X,step=5;
            if(RhinoGet.GetNumber("平面线路起始桩号",false,ref start)!=Result.Success)return Result.Cancel;
            if(RhinoGet.GetNumber("轴线最大采样间距",false,ref step)!=Result.Success)return Result.Cancel;
            try
            {
                var rows=new JArray();foreach(var point in polyline)rows.Add(new JArray(point.X,point.Y));
                var native=new NativeGeometry(doc.ModelAbsoluteTolerance);
                using(var axis=native.AxisFromStations(plan.Curve(),rows,start,step))doc.Objects.AddCurve(axis,new ObjectAttributes{Name="桩号高程原生空间轴线"});
                doc.Views.Redraw();return Result.Success;
            }
            catch(Exception e){RhinoApp.WriteLine(e.Message);return Result.Failure;}
        }
    }
}
