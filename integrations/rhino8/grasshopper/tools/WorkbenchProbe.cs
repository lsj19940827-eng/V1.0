// 独立离屏核验：不显示 Rhino 或工作台窗口，不读取真实工程连接索引。
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using System.Text;
using System.Windows.Forms;
using Newtonsoft.Json.Linq;
using Rhino;
using QxEarthwork.Rhino8;

public static class WorkbenchProbeBootstrap
{
    [STAThread]
    public static int Main(string[] args)
    {
        Console.OutputEncoding=new UTF8Encoding(false);
        if(args.Length!=3){Console.Error.WriteLine("参数：Rhino系统目录 构建目录 输出目录");return 2;}
        string system=Path.GetFullPath(args[0]);
        string binaries=Path.GetFullPath(args[1]);
        string grasshopper=Path.Combine(Path.GetDirectoryName(system),"Plug-ins","Grasshopper");
        string ironPython=Path.Combine(Path.GetDirectoryName(system),"Plug-ins","IronPython");
        Environment.SetEnvironmentVariable("PATH",system+";"+grasshopper+";"+Environment.GetEnvironmentVariable("PATH"));
        AppDomain.CurrentDomain.AssemblyResolve+=delegate(object sender,ResolveEventArgs error)
        {
            string name=new AssemblyName(error.Name).Name;
            foreach(string folder in new[]{system,grasshopper,ironPython,binaries})
                foreach(string extension in new[]{".dll",".rhp",".gha"})
                {
                    string path=Path.Combine(folder,name+extension);
                    if(File.Exists(path))return Assembly.LoadFrom(path);
                }
            return null;
        };
        try
        {
            return (int)Assembly.GetExecutingAssembly().GetType("WorkbenchProbe").GetMethod("Run")
                .Invoke(null,new object[]{args});
        }
        catch(Exception error)
        {
            while(error is TargetInvocationException && error.InnerException!=null)error=error.InnerException;
            Console.Error.WriteLine(error.GetType().FullName+": "+error.Message);return 1;
        }
    }
}

public static class WorkbenchProbe
{
    [MethodImpl(MethodImplOptions.NoInlining)]
    public static int Run(string[] args)
    {
        string output=Path.GetFullPath(args[2]);Directory.CreateDirectory(output);
        var report=new JObject(new JProperty("schema_version","1.0"),new JProperty("probe","offscreen_winforms"),
            new JProperty("desktop_ui_reviewed",false),new JProperty("window_shown",false),
            new JProperty("connect_invoked",false),new JProperty("synthetic_display_data",true),
            new JProperty("plugin_assembly",typeof(WorkbenchPanel).Assembly.Location));
        bool passed=false;
        try
        {
            using(var core=new Rhino.Runtime.InProcess.RhinoCore(new[]{"/nosplash","/notemplate"},Rhino.Runtime.InProcess.WindowStyle.NoWindow))
            using(var document=RhinoDoc.CreateHeadless(null))
            using(var panel=new WorkbenchPanel(document.RuntimeSerialNumber))
            {
                report["rhino_version"]=RhinoApp.Version.ToString();
                report["document_serial"]=document.RuntimeSerialNumber;
                report["python_startup"]=ProbePythonStartup(args[0],output,document);
                Guid rhpIdentity;
                var rhpLoaded=Rhino.PlugIns.PlugIn.LoadPlugIn(typeof(WorkbenchPanel).Assembly.Location,out rhpIdentity);
                report["plugin_load_result"]=rhpLoaded.ToString();report["plugin_id"]=rhpIdentity.ToString();
                var commands=new JObject();
                foreach(string command in new[]{"LoadPlugin","PlugInManager","RunPythonScript","Line","Open","QxEarthwork","QxEarthworkConnect"})
                {
                    Guid identity=Rhino.Commands.Command.LookupCommandId(command,true);
                    commands[command]=new JObject(new JProperty("available",identity!=Guid.Empty),new JProperty("id",identity.ToString()));
                }
                report["launcher_commands"]=commands;
                report["command_registry_count"]=Rhino.Commands.Command.GetCommandNames(true,true).Length;
                report["plugin_sha256"]=FileHash(typeof(WorkbenchPanel).Assembly.Location);
                report["initial_visible"]=panel.Visible;
                Invoke(panel,"EnsureEngine");
                Type engine=(Type)Field(panel,"loadedType");
                report["engine_loaded"]=engine!=null;
                report["engine_type"]=engine.FullName;
                report["engine_assembly"]=engine.Assembly.Location;
                report["gha_sha256"]=FileHash(engine.Assembly.Location);
                var cached=JObject.Parse((string)engine.GetMethod("Status").Invoke(null,new object[]{document.RuntimeSerialNumber}));
                report["unconnected_status"]=cached;
                Invoke(panel,"RefreshStatus");

                // 固定显示数据只用于检查控件，不发起计算，也不注入会话或几何。
                var assets=JArray.Parse("[{\"asset_id\":\"probe-a1\",\"name\":\"示例明渠一段\",\"kind\":\"rectangular_channel\",\"station_start\":12.5,\"elevation_reference\":\"inner_invert\"},{\"asset_id\":\"probe-a2\",\"name\":\"示例倒虹吸二段\",\"kind\":\"circular_siphon\",\"station_start\":100,\"elevation_reference\":\"pipe_axis\"}]");
                var rows=JArray.Parse("[{\"asset_id\":\"probe-a1\",\"name\":\"示例明渠一段\",\"station_start\":12.5,\"station_end\":17.5,\"cut_volume\":12.125,\"backfill_volume\":4.25,\"embankment_volume\":1.5,\"fill_volume\":5.75},{\"asset_id\":\"probe-a2\",\"name\":\"示例倒虹吸二段\",\"station_start\":100,\"station_end\":105,\"cut_volume\":9.875,\"backfill_volume\":3.5,\"embankment_volume\":2,\"fill_volume\":5.5}]");
                Invoke(panel,"UpdateAssets",assets);Invoke(panel,"UpdateQuantities",rows);
                ((Label)Field(panel,"resultLabel")).Text="离屏样例数据（用于界面核验，不代表工程计算成果）　体积单位：m³";
                var assetPicker=(ComboBox)Field(panel,"assetPicker");
                var grid=(DataGridView)Field(panel,"quantities");
                report["asset_count"]=assetPicker.Items.Count;report["quantity_row_count"]=grid.Rows.Count;
                var assetLabels=new JArray();foreach(var item in assetPicker.Items)assetLabels.Add(item.ToString());
                report["asset_labels"]=assetLabels;
                var renderedRows=new JArray();
                foreach(DataGridViewRow row in grid.Rows)
                {
                    var cells=new JArray();foreach(DataGridViewCell cell in row.Cells)cells.Add(Convert.ToString(cell.Value));
                    renderedRows.Add(cells);
                }
                report["display_rows"]=renderedRows;
                var buttons=new JArray();var labels=new JArray();var violations=new JArray();
                foreach(var control in Descendants(panel))
                {
                    if(control is Button)buttons.Add(control.Text);
                    if(control is Label)labels.Add(control.Text);
                    if((control is Button || control is Label) &&
                        (control.Text.IndexOf("Grasshopper",StringComparison.OrdinalIgnoreCase)>=0 || control.Text.Contains("路径") ||
                         control.Text.IndexOf("ID",StringComparison.OrdinalIgnoreCase)>=0))violations.Add(control.Text);
                }
                report["button_labels"]=buttons;report["label_texts"]=labels;report["ordinary_label_violations"]=violations;
                var renders=new JArray();
                Render(panel,output,"workbench-default.png",new Size(940,660),renders);
                Render(panel,output,"workbench-minimum.png",new Size(780,520),renders);
                report["renders"]=renders;
                report["asset_selected_index"]=assetPicker.SelectedIndex;report["asset_selected_text"]=assetPicker.Text;
                var stages=(ComboBox)Field(panel,"stagePicker");
                report["stage_selected_index"]=stages.SelectedIndex;report["stage_selected_text"]=stages.Text;
                report["station_value"]=((NumericUpDown)Field(panel,"stationInput")).Value;
                report["final_visible"]=panel.Visible;
                report["timer_started"]=((Timer)Field(panel,"refreshTimer")).Enabled;
                passed=engine!=null && assetPicker.Items.Count==2 && grid.Rows.Count==2 && violations.Count==0 &&
                    ((bool?)cached["connected"]??true)==false && !panel.Visible && !((Timer)Field(panel,"refreshTimer")).Enabled &&
                    (rhpLoaded==Rhino.PlugIns.LoadPlugInResult.Success || rhpLoaded==Rhino.PlugIns.LoadPlugInResult.SuccessAlreadyLoaded) &&
                    (bool)commands["QxEarthwork"]["available"] && (bool)commands["QxEarthworkConnect"]["available"];
            }
            report["passed"]=passed;
        }
        catch(Exception error)
        {
            while(error is TargetInvocationException && error.InnerException!=null)error=error.InnerException;
            report["passed"]=false;report["error_type"]=error.GetType().FullName;report["error"]=error.Message;
        }
        File.WriteAllText(Path.Combine(output,"workbench-report.json"),report.ToString(),new UTF8Encoding(false));
        Console.WriteLine(report.ToString());return passed ? 0 : 1;
    }

    static object Field(WorkbenchPanel panel,string name)
    {return typeof(WorkbenchPanel).GetField(name,BindingFlags.Instance|BindingFlags.NonPublic).GetValue(panel);}

    static void Invoke(WorkbenchPanel panel,string name,params object[] arguments)
    {typeof(WorkbenchPanel).GetMethod(name,BindingFlags.Instance|BindingFlags.NonPublic).Invoke(panel,arguments);}

    static string FileHash(string path)
    {
        using(var algorithm=SHA256.Create())using(var stream=File.OpenRead(path))
            return BitConverter.ToString(algorithm.ComputeHash(stream)).Replace("-","").ToLowerInvariant();
    }

    static JObject ProbePythonStartup(string system,string output,RhinoDoc document)
    {
        var result=new JObject(new JProperty("window_shown",false),new JProperty("workbench_command_executed",false));
        try
        {
            string ironPython=Path.Combine(Path.GetDirectoryName(system),"Plug-ins","IronPython","RhinoDLR_Python.rhp");
            result["ironpython_plugin"]=ironPython;
            if(!File.Exists(ironPython))throw new FileNotFoundException("没有找到已安装的 IronPython 插件",ironPython);
            Guid pluginIdentity;
            result["ironpython_load_result"]=Rhino.PlugIns.PlugIn.LoadPlugIn(ironPython,out pluginIdentity).ToString();
            result["run_python_command_id"]=Rhino.Commands.Command.LookupCommandId("RunPythonScript",true).ToString();
            string marker=Path.Combine(output,"startup-marker-"+Guid.NewGuid().ToString("N")+".txt");
            string script=Path.Combine(output,"startup-bootstrap-probe.py");
            string text="# -*- coding: utf-8 -*-\nimport Rhino\nimport System\nimport clr\n"+
                "plugin_id = clr.Reference[System.Guid]()\n"+
                "loaded = Rhino.PlugIns.PlugIn.LoadPlugIn(u"+Newtonsoft.Json.JsonConvert.ToString(typeof(WorkbenchPanel).Assembly.Location)+", plugin_id)\n"+
                "if loaded not in (Rhino.PlugIns.LoadPlugInResult.Success, Rhino.PlugIns.LoadPlugInResult.SuccessAlreadyLoaded):\n"+
                "    raise RuntimeError('Rhino workbench plugin could not load: ' + str(loaded))\n"+
                "command_id = Rhino.Commands.Command.LookupCommandId('QxEarthworkConnect', True)\n"+
                "System.IO.File.WriteAllText(u"+Newtonsoft.Json.JsonConvert.ToString(marker)+", str(loaded) + '\\n' + str(command_id))\n";
            File.WriteAllText(script,text,new UTF8Encoding(false));
            RhinoDoc.ActiveDoc=document;
            result["script_path"]=script;result["marker_path"]=marker;
            string macro="_-RunPythonScript ("+script+")";
            result["macro"]=macro;
            result["macro_returned"]=RhinoApp.RunScript(macro,false);
            result["marker_created_by_macro"]=File.Exists(marker);
            if(!File.Exists(marker))
            {
                // 无窗口命令调度不可用时，单独验证相同脚本文本的 IronPython API 语法。
                var python=Rhino.Runtime.PythonScript.Create();
                result["python_api_available"]=python!=null;
                if(python!=null)result["python_api_execute_returned"]=python.ExecuteScript(text);
            }
            result["marker_exists"]=File.Exists(marker);
            if(File.Exists(marker))result["marker_text"]=File.ReadAllText(marker);
            result["workbench_command_registered"]=Rhino.Commands.Command.LookupCommandId("QxEarthworkConnect",true)!=Guid.Empty;
            result["syntax_and_load_passed"]=File.Exists(marker) && (bool)result["workbench_command_registered"];
        }
        catch(Exception error)
        {
            while(error is TargetInvocationException && error.InnerException!=null)error=error.InnerException;
            result["syntax_and_load_passed"]=false;result["error_type"]=error.GetType().FullName;result["error"]=error.Message;
        }
        return result;
    }

    static IEnumerable<Control> Descendants(Control parent)
    {
        foreach(Control child in parent.Controls)
        {
            yield return child;foreach(var descendant in Descendants(child))yield return descendant;
        }
    }

    static void Render(WorkbenchPanel panel,string output,string filename,Size size,JArray renders)
    {
        panel.Size=size;panel.CreateControl();
        // 创建隐藏句柄以便原生表格控件绘制，但始终不调用 Show 或 Application.Run。
        IntPtr unused=panel.Handle;
        foreach(var child in Descendants(panel)){child.CreateControl();unused=child.Handle;}
        panel.PerformLayout();
        foreach(var child in Descendants(panel))child.PerformLayout();
        using(var image=new Bitmap(panel.Width,panel.Height))
        {
            panel.DrawToBitmap(image,new Rectangle(Point.Empty,image.Size));
            image.Save(Path.Combine(output,filename),ImageFormat.Png);
        }
        var grid=(DataGridView)Field(panel,"quantities");
        renders.Add(new JObject(new JProperty("filename",filename),new JProperty("width",panel.Width),new JProperty("height",panel.Height),
            new JProperty("grid_width",grid.Width),new JProperty("grid_height",grid.Height),new JProperty("visible",panel.Visible)));
    }
}
