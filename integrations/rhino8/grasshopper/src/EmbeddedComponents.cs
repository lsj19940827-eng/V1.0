// 隐藏 GH 文档承载组件复用；普通用户始终通过两个中文界面操作。
using System;
using System.IO;
using System.Collections.Generic;
using Grasshopper.Kernel;
using Grasshopper.Kernel.Parameters;
using Grasshopper.Kernel.Types;
using Rhino;
using Newtonsoft.Json.Linq;

namespace QxEarthwork.Grasshopper
{
    public static class EmbeddedWorkbench
    {
        sealed class Session : IDisposable
        {
            public GH_Document Document;
            public ConnectionComponent Connection;
            public string Discovery,DiscoveryHash;
            public void Dispose()
            {
                if(Connection!=null){if(Connection.Client!=null)Connection.Client.Dispose();Document.RemoveObject(Connection,false);}
                Document.Dispose();
            }
        }
        static readonly Dictionary<uint,Session> Sessions=new Dictionary<uint,Session>();
        static EmbeddedWorkbench(){RhinoDoc.CloseDocument+=delegate(object sender,DocumentEventArgs e){Disconnect(e.Document.RuntimeSerialNumber);};}

        public static void Connect(string discovery,RhinoDoc target)
        {
            if(target==null)throw new ArgumentException("请打开 Rhino 模型");
            discovery=Path.GetFullPath(discovery);
            string identity=QxEarthwork.Rhino8.CalculationEngine.HashFile(discovery);
            uint serial=target.RuntimeSerialNumber;
            Session existing;
            if(Sessions.TryGetValue(serial,out existing) && existing.Discovery==discovery && existing.DiscoveryHash==identity && existing.Connection.Client!=null && !existing.Connection.Client.IsStopped)return;
            Disconnect(serial);
            var session=new Session{Document=new GH_Document(),Discovery=discovery,DiscoveryHash=identity};
            try
            {
                session.Connection=new ConnectionComponent{TargetDocument=target};
                session.Connection.CreateAttributes();session.Document.AddObject(session.Connection,false);
                ((Param_String)session.Connection.Params.Input[0]).PersistentData.Append(new GH_String(discovery));
                ((Param_Boolean)session.Connection.Params.Input[1]).PersistentData.Append(new GH_Boolean(true));
                // 后台文档不加入画布，正式模型由桥接按发布状态显示。
                GH_Document.EnableSolutions=true;session.Document.Enabled=true;session.Document.NewSolution(false);
                if(session.Connection.Client==null)throw new InvalidOperationException(String.Join("；",session.Connection.RuntimeMessages(GH_RuntimeMessageLevel.Error)));
                Sessions[serial]=session;
            }
            catch {session.Dispose();throw;}
        }
        public static string Status(uint serial)
        {
            Session session;
            if(!Sessions.TryGetValue(serial,out session) || session.Connection.Client==null)
                return new JObject(new JProperty("connected",false),new JProperty("message","请先在主程序启动 Rhino 连接，然后连接当前工程")).ToString();
            return session.Connection.Client.LatestStatus.ToString();
        }
        public static void Action(uint serial,string action,string data)
        {
            Session session;
            if(!Sessions.TryGetValue(serial,out session) || session.Connection.Client==null)throw new InvalidOperationException("请先连接当前工程");
            session.Connection.Client.RequestAction(action,String.IsNullOrWhiteSpace(data)?new JObject():JObject.Parse(data));
        }
        public static void Disconnect(uint serial)
        {
            Session session;if(!Sessions.TryGetValue(serial,out session))return;
            Sessions.Remove(serial);session.Dispose();
        }
    }
}
