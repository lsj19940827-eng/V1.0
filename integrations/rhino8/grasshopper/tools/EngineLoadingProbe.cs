// 隔离进程核验工作台与 Grasshopper 共用同一份已登记的计算程序集。
using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Text;
using System.Windows.Forms;
using Newtonsoft.Json.Linq;
using Rhino;
using QxEarthwork.Rhino8;

public static class EngineLoadingProbeBootstrap
{
    [STAThread]
    public static int Main(string[] args)
    {
        Console.OutputEncoding=new UTF8Encoding(false);
        if(args.Length!=3 && args.Length!=4){Console.Error.WriteLine("参数：Rhino系统目录 隔离构建目录 输出目录 [guard-only]");return 2;}
        string system=Path.GetFullPath(args[0]);
        string binaries=Path.GetFullPath(args[1]);
        string grasshopper=Path.Combine(Path.GetDirectoryName(system),"Plug-ins","Grasshopper");
        Environment.SetEnvironmentVariable("PATH",system+";"+grasshopper+";"+Environment.GetEnvironmentVariable("PATH"));
        AppDomain.CurrentDomain.AssemblyResolve+=delegate(object sender,ResolveEventArgs error)
        {
            string name=new AssemblyName(error.Name).Name;
            foreach(string folder in new[]{system,grasshopper,binaries})
                foreach(string extension in new[]{".dll",".rhp",".gha"})
                {
                    string path=Path.Combine(folder,name+extension);
                    if(File.Exists(path))return Assembly.LoadFrom(path);
                }
            return null;
        };
        try
        {
            return (int)Assembly.GetExecutingAssembly().GetType("EngineLoadingProbe").GetMethod("Run")
                .Invoke(null,new object[]{args});
        }
        catch(Exception error)
        {
            while(error is TargetInvocationException && error.InnerException!=null)error=error.InnerException;
            Console.Error.WriteLine(error.GetType().FullName+": "+error.Message);return 1;
        }
    }
}

public static class EngineLoadingProbe
{
    [MethodImpl(MethodImplOptions.NoInlining)]
    public static int Run(string[] args)
    {
        if(args.Length==4 && args[3]=="guard-only")return ReentryGuard(args);
        string binaries=Path.GetFullPath(args[1]);
        string output=Path.GetFullPath(args[2]);Directory.CreateDirectory(output);
        string installed=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
            "Grasshopper","Libraries","QxEarthwork","QxEarthwork.Grasshopper.gha");
        string manifest=Path.Combine(binaries,"grasshopper-manifest.json");
        var report=new JObject(new JProperty("schema_version","1.0"),new JProperty("probe","isolated_rhino_engine_loading"),
            new JProperty("desktop_ui_reviewed",false),new JProperty("window_shown",false),
            new JProperty("installed_gha",installed),new JProperty("plugin_assembly",typeof(WorkbenchPanel).Assembly.Location));
        bool passed=false;
        try
        {
            if(!File.Exists(installed))throw new InvalidOperationException("本探针要求先安装标准 Grasshopper 工具包");
            if(!File.Exists(manifest))throw new InvalidOperationException("隔离构建目录缺少版本清单");
            using(var core=new Rhino.Runtime.InProcess.RhinoCore(new[]{"/nosplash","/notemplate"},Rhino.Runtime.InProcess.WindowStyle.NoWindow))
            using(var document=RhinoDoc.CreateHeadless(null))
            using(var panel=new WorkbenchPanel(document.RuntimeSerialNumber))
            {
                report["rhino_version"]=RhinoApp.Version.ToString();
                report["engines_before"]=LoadedEngines();
                Invoke(panel,"EnsureEngine");
                var engine=(Type)typeof(WorkbenchPanel).GetField("loadedType",BindingFlags.Instance|BindingFlags.NonPublic).GetValue(panel);
                report["engine_assembly"]=engine.Assembly.Location;
                var ghAssembly=AppDomain.CurrentDomain.GetAssemblies().Single(item=>item.GetName().Name=="Grasshopper");
                var server=ghAssembly.GetType("Grasshopper.Instances").GetProperty("ComponentServer").GetValue(null,null);
                var library=server.GetType().GetMethod("FindAssembly",new[]{typeof(Guid)})
                    .Invoke(server,new object[]{new Guid("9b0a94aa-1d57-40c4-94ee-25b5011a068a")});
                var registered=(Assembly)library.GetType().GetProperty("Assembly").GetValue(library,null);
                report["registered_assembly"]=registered.Location;
                report["same_registered_instance"]=Object.ReferenceEquals(registered,engine.Assembly);
                report["installed_source_reused"]=String.Equals(Path.GetFullPath(engine.Assembly.Location),installed,StringComparison.OrdinalIgnoreCase);
                Invoke(panel,"EnsureEngine");
                report["engines_after_repeat"]=LoadedEngines();

                // 仅改写探针自己的隔离清单，验证旧会话/旧安装会得到受控错误且不会再载入另一个副本。
                string original=File.ReadAllText(manifest);
                bool mismatchRejected=false;
                try
                {
                    var altered=JObject.Parse(original);altered["gha_sha256"]=new string('0',64);
                    File.WriteAllText(manifest,altered.ToString(),new UTF8Encoding(false));
                    using(var mismatch=new WorkbenchPanel(document.RuntimeSerialNumber))
                    {
                        try{Invoke(mismatch,"EnsureEngine");}
                        catch(Exception error)
                        {
                            while(error is TargetInvocationException && error.InnerException!=null)error=error.InnerException;
                            report["mismatch_error"]=error.Message;
                            mismatchRejected=error is InvalidOperationException && error.Message.Contains("版本不一致");
                        }
                    }
                }
                finally{File.WriteAllText(manifest,original,new UTF8Encoding(false));}
                report["mismatch_rejected"]=mismatchRejected;
                report["engines_after_mismatch"]=LoadedEngines();
                report["idle_title"]=(string)typeof(WorkbenchPanel).GetMethod("StateTitle",BindingFlags.Static|BindingFlags.NonPublic)
                    .Invoke(null,new object[]{"IDLE"});
                Invoke(panel,"PositionOnRhinoScreen");
                var area=Screen.FromHandle(RhinoApp.MainWindowHandle()).WorkingArea;
                report["window_inside_working_area"]=area.Contains(panel.Bounds);
                report["final_visible"]=panel.Visible;
                passed=(bool)report["same_registered_instance"] && (bool)report["installed_source_reused"] &&
                    ((JArray)report["engines_after_mismatch"]).Count==1 && mismatchRejected &&
                    (string)report["idle_title"]=="待准备" && (bool)report["window_inside_working_area"] && !panel.Visible;
            }
        }
        catch(Exception error)
        {
            while(error is TargetInvocationException && error.InnerException!=null)error=error.InnerException;
            report["error_type"]=error.GetType().FullName;report["error"]=error.Message;
        }
        report["passed"]=passed;
        File.WriteAllText(Path.Combine(output,"engine-loading-report.json"),report.ToString(),new UTF8Encoding(false));
        Console.WriteLine(report.ToString());return passed ? 0 : 1;
    }

    static int ReentryGuard(string[] args)
    {
        string output=Path.GetFullPath(args[2]);Directory.CreateDirectory(output);
        var report=new JObject(new JProperty("schema_version","1.0"),new JProperty("probe","workbench_reentry_guard"),
            new JProperty("native_initialization_executed",false),new JProperty("desktop_ui_reviewed",false));
        // 仅检查重入入口；不创建 RhinoCore、不登记插件、不改用户 GH 配置。
        var panel=(WorkbenchPanel)System.Runtime.Serialization.FormatterServices.GetUninitializedObject(typeof(WorkbenchPanel));
        GC.SuppressFinalize(panel);
        var gate=typeof(WorkbenchPanel).GetField("initializingEngine",BindingFlags.Static|BindingFlags.NonPublic);
        bool rejected=false,action=false,refresh=false;
        try
        {
            gate.SetValue(null,true);
            try{Invoke(panel,"EnsureEngine");}
            catch(Exception error)
            {
                while(error is TargetInvocationException && error.InnerException!=null)error=error.InnerException;
                rejected=error is InvalidOperationException && error.Message.Contains("正在初始化");
            }
            Invoke(panel,"RefreshStatus");refresh=true;
            typeof(WorkbenchPanel).GetMethod("Perform",BindingFlags.Instance|BindingFlags.NonPublic)
                .Invoke(panel,new object[]{new Action(delegate {action=true;}),false});
        }
        finally{gate.SetValue(null,false);}
        report["nested_initialization_rejected"]=rejected;report["refresh_skipped"]=refresh;
        report["button_action_skipped"]=!action;report["engine_assemblies_loaded"]=LoadedEngines();
        bool passed=rejected && refresh && !action && LoadedEngines().Count==0;
        report["passed"]=passed;
        File.WriteAllText(Path.Combine(output,"engine-reentry-report.json"),report.ToString(),new UTF8Encoding(false));
        Console.WriteLine(report.ToString());return passed ? 0 : 1;
    }

    static void Invoke(WorkbenchPanel panel,string name)
    {typeof(WorkbenchPanel).GetMethod(name,BindingFlags.Instance|BindingFlags.NonPublic).Invoke(panel,null);}

    static JArray LoadedEngines()
    {
        var result=new JArray();
        foreach(var assembly in AppDomain.CurrentDomain.GetAssemblies())
            if(assembly.GetName().Name=="QxEarthwork.Grasshopper")result.Add(assembly.Location);
        return result;
    }
}
