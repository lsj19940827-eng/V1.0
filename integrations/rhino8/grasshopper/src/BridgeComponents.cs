// 电池组仅负责显式输入和预览，正式计算与发布继续经过主程序的冻结任务。
using System;
using System.IO;
using System.Collections.Generic;
using Grasshopper.Kernel;
using Grasshopper.Kernel.Types;
using Rhino;
using Rhino.Geometry;
using Newtonsoft.Json.Linq;
using QxEarthwork.Rhino8;

[assembly: GH_Loading(GH_LoadingDemand.ForceDirect)]

namespace QxEarthwork.Grasshopper
{
    public sealed class AssemblyInfo : GH_AssemblyInfo
    {
        public override string Name {get{return "渠系挖填";}}
        public override string Description {get{return "Rhino 8 与渠系计算程序联动的可复用电池组";}}
        public override Guid Id {get{return new Guid("9b0a94aa-1d57-40c4-94ee-25b5011a068a");}}
        public override string AuthorName {get{return "渠系计算";}}
        public override string AuthorContact {get{return "";}}
    }

    public sealed class ConnectionComponent : GH_Component
    {
        static readonly Dictionary<string,ConnectionComponent> Owners=new Dictionary<string,ConnectionComponent>(StringComparer.OrdinalIgnoreCase);
        BridgeClient client;
        string discovery;
        string lastState;
        System.Windows.Forms.Timer refresh;
        // 封装工作台固定绑定调用文档，切换 Rhino 标签不迁移工程会话。
        public RhinoDoc TargetDocument;
        public BridgeClient Client {get{return client;}}
        public ConnectionComponent():base("连接主程序","连接","读取主程序的本机会话；计算、取消与发布由主程序控制。每个工程只连接一个电池。","渠系挖填","01 联动"){}
        public override Guid ComponentGuid {get{return new Guid("6206064a-45e6-4240-b384-dbe97a912204");}}
        protected override void RegisterInputParams(GH_InputParamManager p)
        {
            p.AddTextParameter("发现文件","F","主程序启动连接后显示的 connection.json 路径",GH_ParamAccess.item,"");
            p.AddBooleanParameter("连接","On","开启连接；关闭后释放会话并停止本电池的计算任务",GH_ParamAccess.item,false);
        }
        protected override void RegisterOutputParams(GH_OutputParamManager p)
        {
            p.AddGenericParameter("会话","S","供地形及轴线发送电池使用",GH_ParamAccess.item);
            p.AddTextParameter("快照文件","I","最近一次计算的冻结快照；不代表当前未计算的编辑参数",GH_ParamAccess.item);
            p.AddTextParameter("有效成果","R","仅在主程序确认当前成果 READY 时输出路径",GH_ParamAccess.item);
            p.AddTextParameter("资源根目录","D","当前工程的资源目录",GH_ParamAccess.item);
            p.AddTextParameter("状态","Info","当前连接、任务和成果状态",GH_ParamAccess.item);
            p.AddTextParameter("输入身份","H","当前有效成果对应的冻结输入摘要",GH_ParamAccess.item);
        }
        protected override void SolveInstance(IGH_DataAccess da)
        {
            string path="";bool enabled=false;da.GetData(0,ref path);da.GetData(1,ref enabled);
            if(!enabled){Disconnect();Message="未连接";da.SetData(4,"关闭连接。先在主程序启动 Rhino 连接，再设置发现文件与 On。");return;}
            try
            {
                var target=TargetDocument??RhinoDoc.ActiveDoc;
                if(target==null)throw new InvalidOperationException("请先打开 Rhino 模型文档");
                path=Path.GetFullPath(path);
                if(client!=null && (discovery!=path || client.Document!=target || client.IsStopped))Disconnect();
                if(client==null)
                {
                    ConnectionComponent owner;
                    if(Owners.TryGetValue(path,out owner) && owner!=this)throw new InvalidOperationException("此工程已有连接电池，请复用它的会话输出");
                    var library=global::Grasshopper.Instances.ComponentServer.FindAssemblyByObject(ComponentGuid);
                    string location=typeof(ConnectionComponent).Assembly.Location;
                    if(String.IsNullOrEmpty(location) && library!=null)location=library.Location;
                    if(String.IsNullOrEmpty(location))throw new IOException("无法定位电池组安装目录，请使用完整安装包");
                    client=new BridgeClient(path,target,null,Path.GetDirectoryName(location));client.ObserveStatus=true;discovery=path;Owners[path]=this;
                }
                da.SetData(0,new GH_ObjectWrapper(client));da.SetData(3,client.ResourceRoot);
                var status=client.LatestStatus;
                lastState=StateKey(status);
                string job=(string)status["job_id"];
                if(!String.IsNullOrEmpty(job))
                {
                    string snapshot=CalculationEngine.SafeResource(client.ResourceRoot,Path.Combine("jobs",job,"snapshot.json"));
                    if(File.Exists(snapshot))da.SetData(1,snapshot);
                }
                string state=(string)status["result_status"]??"连接中";
                bool connected=(bool?)status["connected"]??false;
                var result=status["result"] as JObject;
                if(connected && state=="READY" && result!=null)
                {
                    string file=Path.Combine(client.ResourceRoot,"state","published_result.json");
                    if(File.Exists(file))
                    {
                        var saved=JObject.Parse(File.ReadAllText(file));
                        if((string)saved["result_id"]==(string)result["result_id"])
                        {da.SetData(2,file);da.SetData(5,(string)result["input_hash"]);}
                    }
                }
                Message=connected ? state : "连接中";
                da.SetData(4,"连接："+connected+"；任务："+(string)status["job_state"]+"；成果："+state+"；"+(string)status["message"]);
                // 隐藏工作台直接读取缓存，不让无画布文档的过期解算反复重建连接。
                if(TargetDocument==null)ScheduleRefresh();
            }
            catch(Exception error){Disconnect();AddRuntimeMessage(GH_RuntimeMessageLevel.Error,error.Message);Message="连接失败";}
        }
        void ScheduleRefresh()
        {
            if(refresh!=null)return;
            // GH计划会被其他解算取消，独立UI计时器确保操作滑块后仍会继续刷新。
            refresh=new System.Windows.Forms.Timer();refresh.Interval=1000;
            refresh.Tick+=delegate {
                var document=OnPingDocument();if(client==null || document==null || !document.Enabled)return;
                if(!client.IsStopped && (TargetDocument!=null || client.Document==RhinoDoc.ActiveDoc) && StateKey(client.LatestStatus)==lastState)return;
                if(document.SolutionState==GH_ProcessStep.Process)return;
                ExpireSolution(true);
            };
            refresh.Start();
        }
        static string StateKey(JObject status)
        {return String.Join("|",new[]{(string)status["connected"],(string)status["job_id"],(string)status["job_state"],(string)status["result_status"],(string)status.SelectToken("result.result_id")});}
        void Disconnect()
        {
            if(refresh!=null){refresh.Stop();refresh.Dispose();refresh=null;}
            if(client!=null){client.Dispose();client=null;}
            if(discovery!=null){Owners.Remove(discovery);discovery=null;}
        }
        public override void RemovedFromDocument(GH_Document document){Disconnect();base.RemovedFromDocument(document);}
        public override void DocumentContextChanged(GH_Document document,GH_DocumentContext context)
        {
            if(context==GH_DocumentContext.Close || context==GH_DocumentContext.Unloaded || context==GH_DocumentContext.Lock)Disconnect();
            base.DocumentContextChanged(document,context);
        }
        internal static BridgeClient Session(IGH_DataAccess da)
        {
            GH_ObjectWrapper wrapper=null;
            if(!da.GetData(0,ref wrapper) || wrapper==null)throw new ArgumentException("请连接会话输出");
            var session=wrapper.Value as BridgeClient;
            if(session==null || session.IsStopped)throw new ArgumentException("会话已关闭，请重新连接");
            return session;
        }
    }

    public sealed class SendTerrainComponent : GH_Component
    {
        bool pressed;
        public SendTerrainComponent():base("发送地形","地形联动","把预览地形送入主程序；每次按下按钮只发送一次，不因重算重复改变地形版本。","渠系挖填","01 联动"){}
        public override Guid ComponentGuid {get{return new Guid("6206064a-45e6-4240-b384-dbe97a912205");}}
        protected override void RegisterInputParams(GH_InputParamManager p)
        {p.AddGenericParameter("会话","S","连接电池的会话",GH_ParamAccess.item);p.AddMeshParameter("地形","M","米制地形TIN",GH_ParamAccess.item);p.AddBooleanParameter("发送","Go","连接 Button，按下后发送",GH_ParamAccess.item,false);}
        protected override void RegisterOutputParams(GH_OutputParamManager p){p.AddTextParameter("状态","Info","发送状态",GH_ParamAccess.item);}
        protected override void SolveInstance(IGH_DataAccess da)
        {
            bool go=false;da.GetData(2,ref go);bool rising=go && !pressed;pressed=go;
            if(!rising){da.SetData(0,"待发送；使用 Button 确认更新地形");return;}
            try{var session=ConnectionComponent.Session(da);Mesh mesh=null;if(!da.GetData(1,ref mesh))return;session.SubmitTerrain(mesh);da.SetData(0,"地形已送入主程序；请检查参数后计算更新");}
            catch(Exception error){AddRuntimeMessage(GH_RuntimeMessageLevel.Error,error.Message);}
        }
    }

    public sealed class SendAxisComponent : GH_Component
    {
        bool pressed;
        public SendAxisComponent():base("发送空间轴线","轴线联动","保存完整原生曲线并绑定建筑物；不把高程水位当作设计底高程。","渠系挖填","01 联动"){}
        public override Guid ComponentGuid {get{return new Guid("6206064a-45e6-4240-b384-dbe97a912206");}}
        protected override void RegisterInputParams(GH_InputParamManager p)
        {
            p.AddGenericParameter("会话","S","连接电池的会话",GH_ParamAccess.item);
            p.AddCurveParameter("轴线","C","米制真实空间轴线",GH_ParamAccess.item);
            p.AddTextParameter("建筑物ID","ID","主程序建筑物稳定ID",GH_ParamAccess.item);
            p.AddNumberParameter("起点桩号","K","平面里程起点",GH_ParamAccess.item,0);
            p.AddTextParameter("高程含义","Z","pipe_axis / inner_invert",GH_ParamAccess.item,"inner_invert");
            p.AddNumberParameter("采样间距","D","施工断面最大间距（米）",GH_ParamAccess.item,5);
            p.AddNumberParameter("弦高容差","T","采样弦高容差（米）",GH_ParamAccess.item,0.01);
            p.AddBooleanParameter("发送","Go","连接 Button，按下后绑定轴线",GH_ParamAccess.item,false);
        }
        protected override void RegisterOutputParams(GH_OutputParamManager p){p.AddTextParameter("状态","Info","绑定状态",GH_ParamAccess.item);}
        protected override void SolveInstance(IGH_DataAccess da)
        {
            bool go=false;da.GetData(7,ref go);bool rising=go && !pressed;pressed=go;
            if(!rising){da.SetData(0,"待发送；使用 Button 确认绑定轴线");return;}
            try
            {
                var session=ConnectionComponent.Session(da);Curve curve=null;string id="",reference="inner_invert";double start=0,step=5,tol=0.01;
                if(!da.GetData(1,ref curve) || !da.GetData(2,ref id))return;
                da.GetData(3,ref start);da.GetData(4,ref reference);da.GetData(5,ref step);da.GetData(6,ref tol);
                if(reference!="pipe_axis" && reference!="inner_invert")throw new ArgumentException("高程含义必须明确为 pipe_axis 或 inner_invert");
                session.SubmitAxis(curve,new JObject(new JProperty("asset_id",id),new JProperty("station_start",start),new JProperty("sample_spacing",step),new JProperty("chord_tolerance",tol),new JProperty("elevation_reference",reference),new JProperty("grasshopper",true)));
                da.SetData(0,"绑定请求已发送；请在主程序确认建筑物参数更新后计算");
            }
            catch(Exception error){AddRuntimeMessage(GH_RuntimeMessageLevel.Error,error.Message);}
        }
    }
}
