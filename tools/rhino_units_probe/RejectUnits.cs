// 调用已构建程序集的真实计算入口，仅检验单位拒绝与分支顺序，不启动 RhinoCore。
using System;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.Serialization;
using System.Security.Cryptography;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

public static class RejectUnits
{
    static string RhinoPath;

    public static int Main(string[] args)
    {
        Console.OutputEncoding=new UTF8Encoding(false);
        if(args.Length!=3)throw new ArgumentException("参数：RhinoSystem 已构建程序集 报告路径");
        RhinoPath=Path.GetFullPath(args[0]);
        AppDomain.CurrentDomain.AssemblyResolve+=delegate(object sender,ResolveEventArgs eventArgs)
        {
            string path=Path.Combine(RhinoPath,new AssemblyName(eventArgs.Name).Name+".dll");
            return File.Exists(path) ? Assembly.LoadFrom(path) : null;
        };
        return Run(args);
    }

    static string HashFile(string path)
    {
        using(var input=File.OpenRead(path))using(var hash=SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(input)).Replace("-","").ToLowerInvariant();
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Run(string[] args)
    {
        string assemblyPath=Path.GetFullPath(args[1]);
        string reportPath=Path.GetFullPath(args[2]);
        var assembly=Assembly.LoadFrom(assemblyPath);
        var engineType=assembly.GetType("QxEarthwork.Rhino8.CalculationEngine",true);
        var calculate=engineType.GetMethod("Calculate");
        var progress=engineType.GetField("Progress");
        var records=new JArray();bool passed=true;
        // 缺失父字段、父字段类型、单位缺失、单位类型和非米值逐项覆盖。
        string[] names={"missing_coordinate_reference","null_coordinate_reference","string_coordinate_reference",
            "array_coordinate_reference","number_coordinate_reference","bool_coordinate_reference","missing_units",
            "null_units","bool_units","number_units","array_units","object_units","millimetres","centimetres",
            "feet","uppercase_m","trailing_space","empty_units","metres_dispatch_control"};
        string[] coordinates={null,"null","\"m\"","[]","1","true","{}",
            "{\"units\":null}","{\"units\":true}","{\"units\":1}","{\"units\":[]}","{\"units\":{}}",
            "{\"units\":\"mm\"}","{\"units\":\"cm\"}","{\"units\":\"ft\"}","{\"units\":\"M\"}",
            "{\"units\":\"m \"}","{\"units\":\"\"}","{\"units\":\"m\"}"};
        foreach(bool incremental in new[]{false,true})
        {
            for(int index=0;index<names.Length;index++)
            {
                // 合法米制故意使用未知 schema，在通过单位 guard 后立即终止，避免触及几何运行时。
                var snapshot=new JObject(new JProperty("schema_version","unit-guard-dispatch-control"));
                if(coordinates[index]!=null)snapshot["coordinate_reference"]=JToken.Parse(coordinates[index]);
                if(incremental)snapshot["incremental_plan"]=new JObject(new JProperty("mode","incremental"));
                string before=snapshot.ToString(Formatting.None);int progressCalls=0;
                // 不构造几何对象；校验真实 Calculate 必须在访问 Geometry 或增量资源前拒绝输入。
                var engine=FormatterServices.GetUninitializedObject(engineType);
                progress.SetValue(engine,new Action<string,double>(delegate(string message,double value){progressCalls++;}));
                Exception error=null;
                try {calculate.Invoke(engine,new object[]{snapshot,"unit-probe-unused-resources","unit-probe-unused-results","unit-probe"});}
                catch(TargetInvocationException wrapped){error=wrapped.InnerException;}
                bool positive=index==names.Length-1;
                bool correctError=error is ArgumentException && (positive ? error.Message=="未知快照版本" : error.Message.StartsWith("UNSUPPORTED_UNITS",StringComparison.Ordinal));
                bool unchanged=before==snapshot.ToString(Formatting.None);
                bool orderCorrect=progressCalls==(positive && incremental ? 1 : 0);
                bool itemPassed=correctError && unchanged && orderCorrect;passed&=itemPassed;
                records.Add(new JObject(new JProperty("case",names[index]),new JProperty("branch",incremental ? "incremental" : "full"),
                    new JProperty("expected_units_rejection",!positive),new JProperty("passed",itemPassed),
                    new JProperty("input_unchanged",unchanged),new JProperty("progress_calls",progressCalls),
                    new JProperty("exception_type",error==null ? null : error.GetType().FullName),
                    new JProperty("message",error==null ? null : error.Message)));
            }
        }
        var report=new JObject(new JProperty("test_only",true),new JProperty("desktop_visual_acceptance",false),
            new JProperty("rhino_core_started",false),new JProperty("native_geometry_operations",0),
            new JProperty("scope","compiled_Calculate_entry_units_rejection_before_full_or_incremental_branch; metre_control_stops_at_intentionally_unknown_schema"),
            new JProperty("assembly_path",assemblyPath),new JProperty("assembly_sha256",HashFile(assemblyPath)),
            new JProperty("checks",records),new JProperty("passed",passed));
        Directory.CreateDirectory(Path.GetDirectoryName(reportPath));
        File.WriteAllText(reportPath,report.ToString(Formatting.Indented),new UTF8Encoding(false));
        Console.WriteLine("UNIT_GUARD_ENTRY_CHECKS "+records.Count+" "+(passed ? "PASS" : "FAIL"));
        return passed ? 0 : 1;
    }
}
