// 在实际 Rhino 和 Grasshopper 内核中生成电池组，并检查解算与文件重开。
using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Drawing;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Collections.Generic;
using Rhino;
using Rhino.Geometry;
using Grasshopper.Kernel;
using Grasshopper.Kernel.Parameters;
using Grasshopper.Kernel.Special;
using Grasshopper.Kernel.Types;
using GH_IO.Serialization;
using Newtonsoft.Json.Linq;
using QxEarthwork.Rhino8;
using QxEarthwork.Grasshopper;

public static class Bootstrap
{
    static string system,gh,binaries;
    [STAThread]
    public static int Main(string[] args)
    {
        Console.OutputEncoding=new UTF8Encoding(false);
        system=args[0];gh=Path.Combine(Path.GetDirectoryName(system),"Plug-ins","Grasshopper");
        binaries=Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
        Environment.SetEnvironmentVariable("PATH",system+";"+gh+";"+Environment.GetEnvironmentVariable("PATH"));
        AppDomain.CurrentDomain.AssemblyResolve+=delegate(object sender,ResolveEventArgs e)
        {
            string name=new AssemblyName(e.Name).Name;
            foreach(string folder in new[]{system,gh,binaries})foreach(string ext in new[]{".dll",".gha"})
            {string path=Path.Combine(folder,name+ext);if(File.Exists(path))return Assembly.LoadFrom(path);}
            return null;
        };
        try{return (int)Assembly.GetExecutingAssembly().GetType("GrasshopperHost").GetMethod("Run").Invoke(null,new object[]{args});}catch(Exception e){Console.Error.WriteLine(e.GetType().FullName+": "+e.Message);if(e.InnerException!=null)Console.Error.WriteLine("INNER "+e.InnerException.GetType().FullName+": "+e.InnerException.Message);return 1;}
    }
}
public static class GrasshopperHost
{
    [MethodImpl(MethodImplOptions.NoInlining)]
    public static int Run(string[] args)
    {
        using(var core=new Rhino.Runtime.InProcess.RhinoCore(new[]{"/nosplash","/notemplate"},Rhino.Runtime.InProcess.WindowStyle.NoWindow))
        {
            Console.WriteLine("RHINO_READY");
            // 使用组件服务器登记固定 GUID，文件重开必须能真正恢复组件及连接线。
            var server=Grasshopper.Instances.ComponentServer;
            Console.WriteLine("GH_SERVER_READY");
            var parse=server.GetType().GetMethod("ParseGHA",BindingFlags.Instance|BindingFlags.NonPublic,null,new[]{typeof(Assembly),typeof(string),typeof(GH_LoadingMechanism)},null);
            if(parse==null)throw new MissingMethodException("Grasshopper 组件登记入口不可用");
            // 已安装组件会被 GH 自动登记；重复登记会弹出冲突对话框并阻塞无窗口验收。
            if(server.FindAssemblyByObject(new ConnectionComponent().ComponentGuid)==null)
                parse.Invoke(server,new object[]{typeof(ConnectionComponent).Assembly,typeof(ConnectionComponent).Assembly.Location,GH_LoadingMechanism.Direct});
            GH_Document.EnableSolutions=true;
            Directory.CreateDirectory(args[2]);
            if(args[1]=="generate"){Generate(args[2],args[3]);return 0;}
            if(args[1]=="test"){Test(args[2],args[3]);return 0;}
            if(args[1]=="bridge"){Bridge(args[2],args[3]);return 0;}
            if(args[1]=="embedded"){Embedded(args[2],args[3]);return 0;}
            throw new ArgumentException("未知 Grasshopper 操作");
        }
    }
    static T Add<T>(GH_Document d,T item,float x,float y) where T:IGH_DocumentObject
    {item.IconDisplayMode=GH_IconDisplayMode.name;item.CreateAttributes();item.Attributes.Pivot=new PointF(x,y);d.AddObject(item,false);return item;}
    static GH_Panel Panel(GH_Document d,string text,float x,float y,int width=235,int height=85)
    {
        var panel=Add(d,new GH_Panel(),x,y);panel.UserText=text;
        panel.Attributes.Bounds=new RectangleF(x,y,width,height);return panel;
    }
    static void Wire(GH_Component from,int output,GH_Component to,int input){to.Params.Input[input].AddSource(from.Params.Output[output]);}
    static void Group(GH_Document d,string name,Color color,params IGH_DocumentObject[] objects)
    {
        var group=Add(d,new GH_Group(),0,0);group.NickName=name;group.Colour=color;
        foreach(var obj in objects)group.AddObject(obj.InstanceGuid);
    }
    static void Save(GH_Document document,string file)
    {
        var archive=new GH_Archive();if(!archive.AppendObject(document,"Definition") || !archive.WriteToFile(file,true,false))throw new IOException("GH 定义保存失败");
    }
    static void Render(GH_Document document,string file)
    {
        using(var canvas=new Grasshopper.GUI.Canvas.GH_Canvas())
        using(var bitmap=new Bitmap(1900,920))
        {
            canvas.Size=bitmap.Size;canvas.Document=document;canvas.Viewport.Zoom=1.0f;canvas.Viewport.Target=new System.Drawing.Point(20,35);
            canvas.CreateControl();canvas.DrawToBitmap(bitmap,new Rectangle(System.Drawing.Point.Empty,bitmap.Size));
            bitmap.Save(file,System.Drawing.Imaging.ImageFormat.Png);canvas.Document=null;
        }
    }
    static void Generate(string output,string repository)
    {
        using(var d=new GH_Document())
        {
            Panel(d,"渠系挖填 | Grasshopper 工作台\n①主程序启动连接 → ②粘贴发现文件并开启 → ③准备参数/计算 → ④查看分色成果。\n地形和轴线均使用米。保存本定义可复用，发现文件路径只用于本机。",40,10,720,88);
            var path=Panel(d,"",40,170);path.NickName="粘贴主程序发现文件路径";
            var toggle=Add(d,new GH_BooleanToggle(),100,290);toggle.Value=false;
            var conn=Add(d,new ConnectionComponent(),365,190);conn.Params.Input[0].AddSource(path);conn.Params.Input[1].AddSource(toggle);
            var status=Panel(d,"",520,255,445,75);status.AddSource(conn.Params.Output[4]);
            Group(d,"01 主程序连接（只开启一处）",Color.LightBlue,path,toggle,conn,status);
            var snapshot=Add(d,new SnapshotComponent(),635,120);Wire(conn,1,snapshot,0);Wire(conn,3,snapshot,1);
            var construction=Add(d,new ConstructionComponent(),965,130);Wire(snapshot,2,construction,0);Wire(conn,3,construction,1);construction.Hidden=true;
            Group(d,"02 冻结施工模型（右键 Preview 查看中间几何）",Color.LightSteelBlue,snapshot,construction);
            var result=Add(d,new ResultComponent(),1240,160);Wire(conn,2,result,0);Wire(conn,3,result,1);Wire(conn,5,result,2);
            var totals=Panel(d,"",1515,140,310,150);totals.AddSource(result.Params.Output[9]);
            var info=Panel(d,"",1515,325,310,110);info.AddSource(result.Params.Output[10]);
            Group(d,"03 已核对成果：灰地形 / 蓝结构 / 红挖方 / 黄回填 / 绿填筑",Color.PaleGreen,result,totals,info);
            var pts=Add(d,new Param_Point(),75,520);pts.NickName="地形高程点";
            var edges=Add(d,new Param_Curve(),75,585);edges.NickName="等高线/约束折线";
            var boundary=Add(d,new Param_Curve(),75,650);boundary.NickName="可选外边界";
            var terrain=Add(d,new TerrainComponent(),360,540);terrain.Params.Input[0].AddSource(pts);terrain.Params.Input[1].AddSource(edges);terrain.Params.Input[2].AddSource(boundary);terrain.Hidden=true;
            var send=Add(d,new SendTerrainComponent(),640,555);Wire(conn,0,send,0);Wire(terrain,0,send,1);
            var button=Add(d,new GH_ButtonObject(),450,690);button.NickName="发送地形";send.Params.Input[2].AddSource(button);
            Group(d,"04 可复用地形组：引用Rhino对象 → 建网预览 → 按钮发送",Color.Wheat,pts,edges,boundary,terrain,send,button);
            var plan=Add(d,new Param_Curve(),880,540);plan.NickName="平面线路";
            var profile=Add(d,new Param_Curve(),880,615);profile.NickName="桩号高程线";
            var axis=Add(d,new AxisComponent(),1110,555);axis.Params.Input[0].AddSource(plan);axis.Params.Input[1].AddSource(profile);
            var sendAxis=Add(d,new SendAxisComponent(),1460,580);Wire(conn,0,sendAxis,0);Wire(axis,0,sendAxis,1);
            var asset=Panel(d,"",1110,755,250,50);asset.NickName="复制主程序建筑物ID";sendAxis.Params.Input[2].AddSource(asset);
            var axisGo=Add(d,new GH_ButtonObject(),1390,785);axisGo.NickName="发送轴线";sendAxis.Params.Input[7].AddSource(axisGo);
            Group(d,"05 可复用空间轴线组：可直接用原生Curve替换轴线输出",Color.Lavender,plan,profile,axis,sendAxis,asset,axisGo);
            Save(d,Path.Combine(output,"渠系挖填_主程序联动.gh"));
            Render(d,Path.Combine(output,"电池组画布.png"));
        }
        using(var d=new GH_Document())
        {
            Panel(d,"离线预览示例（TEST，不产生正式工程量）\n加载随包常规矩形明渠冻结输入。可替换文件复用；正式数量请从主程序计算并校核。",20,10,600,85);
            var path=Panel(d,"samples/rectangular_channel.json",30,160,300,75);
            var root=Panel(d,"samples",30,275,300,55);
            var snapshot=Add(d,new SnapshotComponent(),480,150);snapshot.Params.Input[0].AddSource(path);snapshot.Params.Input[1].AddSource(root);
            var construction=Add(d,new ConstructionComponent(),775,170);Wire(snapshot,2,construction,0);construction.Params.Input[1].AddSource(root);
            var info=Panel(d,"",1040,140,400,145);info.AddSource(construction.Params.Output[5]);
            Group(d,"可复用冻结断面与施工模型",Color.LightSteelBlue,path,root,snapshot,construction,info);
            Save(d,Path.Combine(output,"渠系挖填_离线预览.gh"));
        }
        Directory.CreateDirectory(Path.Combine(output,"samples"));
        File.Copy(Path.Combine(repository,"integrations","rhino8","testcases","rectangular_channel.json"),Path.Combine(output,"samples","rectangular_channel.json"),true);
        Console.WriteLine("GENERATED");
    }
    static void Text(GH_Component c,int input,string value)
    {var p=(Param_String)c.Params.Input[input];p.PersistentData.Clear();p.PersistentData.Append(new GH_String(value));p.ExpireSolution(false);c.ExpireSolution(false);}
    static void Bool(GH_Component c,int input,bool value)
    {var p=(Param_Boolean)c.Params.Input[input];p.PersistentData.Clear();p.PersistentData.Append(new GH_Boolean(value));p.ExpireSolution(false);c.ExpireSolution(false);}
    static void Check(bool condition,string message){if(!condition)throw new InvalidOperationException(message);}
    static void NoErrors(GH_Component c)
    {Check(c.RuntimeMessages(GH_RuntimeMessageLevel.Error).Count==0,c.Name+": "+String.Join(";",c.RuntimeMessages(GH_RuntimeMessageLevel.Error)));}
    static void Test(string output,string repository)
    {
        var checks=new JArray();string cases=Path.Combine(repository,"integrations","rhino8","testcases");
        using(var d=new GH_Document())
        {
            var snapshot=Add(d,new SnapshotComponent(),0,0);Text(snapshot,0,Path.Combine(cases,"rectangular_channel.json"));Text(snapshot,1,cases);
            var construction=Add(d,new ConstructionComponent(),200,0);Wire(snapshot,2,construction,0);Text(construction,1,cases);
            d.Enabled=true;d.NewSolution(false);NoErrors(snapshot);NoErrors(construction);
            Check(snapshot.Params.Output[1].VolatileDataCount==1,"快照地形未输出");
            Check(construction.Params.Output[1].VolatileDataCount>0,"开挖实体未输出");
            checks.Add("真实GH文档解算：快照→施工实体");
            var terrain=Add(d,new TerrainComponent(),0,300);
            var points=(Param_Point)terrain.Params.Input[0];
            foreach(var p in new[]{new Point3d(0,0,100),new Point3d(20,0,100),new Point3d(20,20,100),new Point3d(0,20,100)})points.PersistentData.Append(new GH_Point(p));
            d.NewSolution(false);NoErrors(terrain);Check(terrain.Params.Output[0].VolatileDataCount==1,"地形未输出");checks.Add("原生TIN电池解算");
            var axis=Add(d,new AxisComponent(),200,300);
            ((Param_Curve)axis.Params.Input[0]).PersistentData.Append(new GH_Curve(new LineCurve(new Point3d(0,0,0),new Point3d(20,0,0))));
            ((Param_Curve)axis.Params.Input[1]).PersistentData.Append(new GH_Curve(new PolylineCurve(new[]{new Point3d(0,98,0),new Point3d(20,96,0)})));
            d.NewSolution(false);NoErrors(axis);Check(axis.Params.Output[0].VolatileDataCount==1,"空间轴线未输出");checks.Add("桩号高程轴线电池解算");
            Save(d,Path.Combine(output,"roundtrip.gh"));
            var read=new GH_DocumentIO();Check(read.Open(Path.Combine(output,"roundtrip.gh")),"定义重开失败");
            using(var reopened=read.Document)
            {Check(reopened.Objects.OfType<GH_Component>().Count()==4,"组件GUID恢复不完整");reopened.Enabled=true;reopened.NewSolution(false);foreach(var c in reopened.Objects.OfType<GH_Component>())NoErrors(c);Check(reopened.Objects.OfType<SnapshotComponent>().Single().Params.Output[1].VolatileDataCount==1,"重开没有真正解算");}
            checks.Add("GH保存重开及连接恢复");
            var bad=JObject.Parse(File.ReadAllText(Path.Combine(cases,"rectangular_channel.json")));bad["coordinate_reference"]["units"]="mm";
            string invalid=Path.Combine(output,"invalid-units.json");CalculationEngine.WriteJson(invalid,bad);Text(snapshot,0,invalid);d.NewSolution(false);
            Check(snapshot.RuntimeMessages(GH_RuntimeMessageLevel.Error).Count>0,"错误单位未拒绝");Check(!snapshot.Params.Output[1].VolatileData.AllData(true).Any(x=>x!=null && x.IsValid),"失败仍保留地形输出");checks.Add("非米制拒绝且无旧输出");
        }
        string definitions=Path.Combine(repository,"integrations","rhino8","grasshopper","definitions");
        string portable=Path.Combine(output,"portable");Directory.CreateDirectory(Path.Combine(portable,"samples"));
        File.Copy(Path.Combine(definitions,"渠系挖填_离线预览.gh"),Path.Combine(portable,"preview.gh"),true);
        File.Copy(Path.Combine(definitions,"samples","rectangular_channel.json"),Path.Combine(portable,"samples","rectangular_channel.json"),true);
        var portableRead=new GH_DocumentIO();Check(portableRead.Open(Path.Combine(portable,"preview.gh")),"离线定义重开失败");
        using(var moved=portableRead.Document)
        {
            moved.Enabled=true;moved.NewSolution(false);foreach(var c in moved.Objects.OfType<GH_Component>())NoErrors(c);
            Check(moved.Objects.OfType<ConstructionComponent>().Single().Params.Output[1].VolatileDataCount>0,"搬迁后预览没有解算");
        }
        checks.Add("离线GH定义及相对样例搬迁后实际解算");
        CalculationEngine.WriteJson(Path.Combine(output,"gh-report.json"),new JObject(new JProperty("passed",true),new JProperty("checks",checks),new JProperty("gha_sha256",CalculationEngine.HashFile(typeof(ConnectionComponent).Assembly.Location)),new JProperty("rhino_version",RhinoApp.Version.ToString()),new JProperty("native_desktop_visual_reviewed",false)));
        Console.WriteLine("GH_TEST_PASSED "+checks.Count);
    }
    static void Bridge(string output,string discovery)
    {
        using(var doc=RhinoDoc.Create(null))
        using(var d=new GH_Document())
        using(var canvas=new Grasshopper.GUI.Canvas.GH_Canvas())
        {
            doc.ModelUnitSystem=UnitSystem.Meters;doc.ModelAbsoluteTolerance=0.001;d.Enabled=true;
            Grasshopper.Instances.DocumentServer.AddDocument(d);canvas.Document=d;canvas.CreateControl();
            var conn=Add(d,new ConnectionComponent(),0,0);Text(conn,0,discovery);Bool(conn,1,true);
            var result=Add(d,new ResultComponent(),300,0);Wire(conn,2,result,0);Wire(conn,3,result,1);Wire(conn,5,result,2);
            var send=Add(d,new SendTerrainComponent(),300,300);Wire(conn,0,send,0);
            string terrainPath=Path.Combine(output,"terrain.json");
            if(File.Exists(terrainPath))
            {
                var mesh=new NativeGeometry(0.001).ReadMesh(JObject.Parse(File.ReadAllText(terrainPath)));
                ((Param_Mesh)send.Params.Input[1]).PersistentData.Append(new GH_Mesh(mesh));Bool(send,2,true);
            }
            var axisSend=Add(d,new SendAxisComponent(),600,300);Wire(conn,0,axisSend,0);
            string axisPath=Path.Combine(output,"axis.json");
            if(File.Exists(axisPath))
            {
                var axis=JObject.Parse(File.ReadAllText(axisPath));
                ((Param_Curve)axisSend.Params.Input[1]).PersistentData.Append(new GH_Curve(new PolylineCurve(((JArray)axis["points"]).Select(NativeGeometry.Point))));
                Text(axisSend,2,(string)axis["asset_id"]);Bool(axisSend,7,true);
            }
            d.NewSolution(false);NoErrors(conn);Console.WriteLine("GH_BRIDGE_READY");
            var deadline=DateTime.UtcNow.AddMinutes(5);
            bool closed=false;
            while(DateTime.UtcNow<deadline && !File.Exists(Path.Combine(output,"stop")))
            {
                RhinoApp.Wait();System.Windows.Forms.Application.DoEvents();
                if(!closed && File.Exists(Path.Combine(output,"close-document"))){doc.Dispose();closed=true;}
                // 不强制连接电池重算，实际检验其UI计时器能在任务变化后更新下游。
                var data=new JObject();data["connection_errors"]=new JArray(conn.RuntimeMessages(GH_RuntimeMessageLevel.Error));
                data["result_errors"]=new JArray(result.RuntimeMessages(GH_RuntimeMessageLevel.Error));
                data["terrain_errors"]=new JArray(send.RuntimeMessages(GH_RuntimeMessageLevel.Error));
                data["axis_errors"]=new JArray(axisSend.RuntimeMessages(GH_RuntimeMessageLevel.Error));
                data["status"]=new JArray(conn.Params.Output[4].VolatileData.AllData(true).Select(x=>x.ToString()));
                data["result_path"]=new JArray(conn.Params.Output[2].VolatileData.AllData(true).Select(x=>x.ToString()));
                data["quantities"]=new JArray(Enumerable.Range(5,4).Select(i=>new JArray(result.Params.Output[i].VolatileData.AllData(true).Select(x=>x.ToString()))));
                data["objects"]=closed?0:doc.Objects.Count;data["cut_preview_count"]=result.Params.Output[2].VolatileData.AllData(true).Count(x=>x!=null && x.IsValid);
                data["document_enabled"]=d.Enabled;data["ping_document"]=conn.OnPingDocument()==d;
                var active=typeof(ConnectionComponent).GetField("client",BindingFlags.Instance|BindingFlags.NonPublic).GetValue(conn) as BridgeClient;
                if(active!=null)data["cached_state"]=active.LatestStatus["result_status"];
                try{CalculationEngine.WriteJson(Path.Combine(output,"gh-state.json"),data);}catch(IOException){ }
                System.Threading.Thread.Sleep(200);
            }
            Bool(conn,1,false);d.NewSolution(false);d.RemoveObject(conn,false);
            canvas.Document=null;Grasshopper.Instances.DocumentServer.RemoveDocument(d);
        }
    }
    static void Embedded(string output,string discovery)
    {
        using(var doc=RhinoDoc.Create(null))
        {
            doc.ModelUnitSystem=UnitSystem.Meters;doc.ModelAbsoluteTolerance=0.001;
            int opened=Grasshopper.Instances.DocumentServer.DocumentCount;
            EmbeddedWorkbench.Connect(discovery,doc);
            Console.WriteLine("EMBEDDED_READY");
            var deadline=DateTime.UtcNow.AddMinutes(5);
            var seen=new HashSet<string>();bool closed=false;
            while(DateTime.UtcNow<deadline && !File.Exists(Path.Combine(output,"stop")))
            {
                RhinoApp.Wait();System.Windows.Forms.Application.DoEvents();
                foreach(string file in Directory.GetFiles(output,"action-*.json"))
                {
                    if(seen.Contains(file))continue;seen.Add(file);
                    var action=JObject.Parse(File.ReadAllText(file));
                    EmbeddedWorkbench.Action(doc.RuntimeSerialNumber,(string)action["action"],action["data"].ToString());
                }
                string reconnect=Path.Combine(output,"reconnect");
                if(File.Exists(reconnect) && seen.Add(reconnect))EmbeddedWorkbench.Connect(discovery,doc);
                if(!closed && File.Exists(Path.Combine(output,"close-document"))){doc.Dispose();closed=true;}
                var data=JObject.Parse(EmbeddedWorkbench.Status(doc.RuntimeSerialNumber));
                data["visible_gh_documents"]=Grasshopper.Instances.DocumentServer.DocumentCount-opened;
                data["objects"]=closed?0:doc.Objects.Count;
                try{CalculationEngine.WriteJson(Path.Combine(output,"embedded-state.json"),data);}catch(IOException){}
                System.Threading.Thread.Sleep(100);
            }
            EmbeddedWorkbench.Disconnect(doc.RuntimeSerialNumber);
        }
    }
}
