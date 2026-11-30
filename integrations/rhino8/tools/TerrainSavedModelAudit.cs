// 回读实际 Rhino 模型并流式核对完整冻结地形 JSON；空模型不能因为保存/重开成功而通过。
using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Text;
using Rhino;
using Rhino.Geometry;
using Rhino.FileIO;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using QxEarthwork.Rhino8;
public static class TerrainSavedModelAudit
{
    static string Runtime,Candidate;
    [STAThread]public static int Main(string[] args)
    {
        Runtime=Path.GetFullPath(args[0]);Candidate=Path.GetFullPath(args[1]);Console.OutputEncoding=new UTF8Encoding(false);
        System.Environment.SetEnvironmentVariable("PATH",Runtime+";"+System.Environment.GetEnvironmentVariable("PATH"));
        AppDomain.CurrentDomain.AssemblyResolve+=(sender,e)=>{string name=new AssemblyName(e.Name).Name;string path=name=="QxEarthwork.Rhino8" ? Path.Combine(Candidate,name+".rhp") : Path.Combine(Runtime,name+".dll");return File.Exists(path) ? Assembly.LoadFrom(path) : null;};
        try{return Run(args);}catch(Exception error){Console.WriteLine(error);return 1;}
    }
    [MethodImpl(MethodImplOptions.NoInlining)]static int Run(string[] args)
    {
        string modelPath=Path.GetFullPath(args[2]),jsonPath=Path.GetFullPath(args[3]),output=Path.GetFullPath(args[4]);Directory.CreateDirectory(output);
        var report=new JObject(new JProperty("model_path",modelPath),new JProperty("mesh_json_path",jsonPath),new JProperty("passed",false));var watch=System.Diagnostics.Stopwatch.StartNew();
        try
        {
            report["plugin_sha256"]=CalculationEngine.HashFile(Path.Combine(Candidate,"QxEarthwork.Rhino8.rhp"));report["model_sha256"]=CalculationEngine.HashFile(modelPath);report["mesh_json_sha256"]=CalculationEngine.HashFile(jsonPath);
            JObject acceptance=null;
            if(args.Length>5)
            {
                string acceptancePath=Path.GetFullPath(args[5]);acceptance=JObject.Parse(File.ReadAllText(acceptancePath,Encoding.UTF8));
                report["acceptance_report_path"]=acceptancePath;report["acceptance_report_sha256"]=CalculationEngine.HashFile(acceptancePath);report["producer_plugin_sha256"]=acceptance["plugin_sha256"];
                if(!String.Equals(modelPath,Path.GetFullPath((string)acceptance["model_path"]),StringComparison.OrdinalIgnoreCase) || !String.Equals(jsonPath,Path.GetFullPath((string)acceptance["terrain"]["mesh_path"]),StringComparison.OrdinalIgnoreCase))throw new InvalidOperationException("审计文件路径与原验收记录不一致");
                if((string)acceptance["model_sha256"]!=(string)report["model_sha256"] || (string)acceptance["terrain"]["mesh_sha256"]!=(string)report["mesh_json_sha256"])throw new InvalidOperationException("实际模型或地形资源 SHA256 与原验收记录不一致");
                report["model_sha256_matches_acceptance"]=true;report["mesh_json_sha256_matches_acceptance"]=true;
            }
            using(var core=new Rhino.Runtime.InProcess.RhinoCore(new[]{"/nosplash","/notemplate"},Rhino.Runtime.InProcess.WindowStyle.NoWindow))
            {
                report["rhino_version"]=RhinoApp.Version.ToString();string readLog;
                using(var file=File3dm.ReadWithLog(modelPath,out readLog))
                {
                    report["read_log"]=readLog;if(file==null)throw new IOException("保存模型无法回读");
                    var objects=file.Objects.Where(item=>item!=null).ToArray();var terrain=objects.Where(item=>item.Geometry is Mesh && item.Attributes.GetUserString("qx_role")=="terrain").ToArray();
                    report["model_object_count"]=objects.Length;report["terrain_mesh_count"]=terrain.Length;report["all_mesh_object_count"]=objects.Count(item=>item.Geometry is Mesh);
                    if(terrain.Length!=1){report["failure_code"]="terrain_mesh_count_not_one";throw new InvalidOperationException("实际保存模型必须有且仅有一个 qx_role=terrain 的地形网格，当前数量="+terrain.Length);}
                    var mesh=(Mesh)terrain[0].Geometry;report["terrain_name"]=terrain[0].Attributes.Name;report["terrain_id"]=terrain[0].Attributes.GetUserString("qx_terrain_id");
                    report["model_vertex_count"]=mesh.Vertices.Count;report["model_face_count"]=mesh.Faces.Count;report["valid_mesh"]=mesh.IsValid;
                    if(!mesh.IsValid || mesh.Faces.Count==0)throw new InvalidOperationException("回读地形不是有效非空网格");
                    if(acceptance!=null && ((int)acceptance["terrain"]["vertex_count"]!=mesh.Vertices.Count || (int)acceptance["terrain"]["face_count"]!=mesh.Faces.Count))throw new InvalidOperationException("实际回读网格顶点/面数量与原验收记录不一致");
                    if(file.Settings.ModelUnitSystem!=UnitSystem.Meters)throw new InvalidOperationException("回读地形文档单位不是米");
                    int vertices=0,faces=0;bool sawVertices=false,sawFaces=false;
                    using(var stream=new StreamReader(jsonPath,Encoding.UTF8,true,1<<20))
                    using(var reader=new JsonTextReader(stream){FloatParseHandling=FloatParseHandling.Double,DateParseHandling=DateParseHandling.None})
                    {
                        ExpectRead(reader,JsonToken.StartObject);
                        while(reader.Read() && reader.TokenType!=JsonToken.EndObject)
                        {
                            if(reader.TokenType!=JsonToken.PropertyName)throw new InvalidDataException("地形 JSON 属性结构无效");string property=(string)reader.Value;
                            if(property=="vertices")
                            {
                                if(sawVertices)throw new InvalidDataException("地形 JSON 顶点属性重复");sawVertices=true;ExpectRead(reader,JsonToken.StartArray);
                                while(reader.Read() && reader.TokenType!=JsonToken.EndArray)
                                {
                                    if(reader.TokenType!=JsonToken.StartArray)throw new InvalidDataException("地形顶点结构无效");double x=ReadNumber(reader),y=ReadNumber(reader),z=ReadNumber(reader);ExpectRead(reader,JsonToken.EndArray);
                                    if(vertices>=mesh.Vertices.Count)throw new InvalidOperationException("冻结 JSON 顶点多于回读模型");var actual=mesh.Vertices.Point3dAt(vertices);
                                    if(actual.X!=x || actual.Y!=y || actual.Z!=z){report["first_mismatched_vertex"]=vertices;report["model_xyz"]=new JArray(actual.X,actual.Y,actual.Z);report["json_xyz"]=new JArray(x,y,z);throw new InvalidOperationException("保存地形顶点 XYZ 与冻结资源未逐分量精确相等");}vertices++;
                                }
                                report["compared_vertex_count"]=vertices;Console.WriteLine("SAVED_MODEL_VERTICES_EXACT "+vertices);
                            }
                            else if(property=="faces" || property=="triangles")
                            {
                                if(sawFaces)throw new InvalidDataException("地形 JSON 面属性重复");sawFaces=true;ExpectRead(reader,JsonToken.StartArray);
                                while(reader.Read() && reader.TokenType!=JsonToken.EndArray)
                                {
                                    if(reader.TokenType!=JsonToken.StartArray)throw new InvalidDataException("地形面结构无效");int a=ReadInteger(reader),b=ReadInteger(reader),c=ReadInteger(reader);ExpectRead(reader,JsonToken.EndArray);
                                    if(faces>=mesh.Faces.Count)throw new InvalidOperationException("冻结 JSON 三角面多于回读模型");var actual=mesh.Faces[faces];if(actual.IsQuad || actual.A!=a || actual.B!=b || actual.C!=c){report["first_mismatched_face"]=faces;throw new InvalidOperationException("保存地形全部三角面索引与冻结资源不一致");}faces++;
                                }
                                report["compared_face_count"]=faces;Console.WriteLine("SAVED_MODEL_FACES_EXACT "+faces);
                            }
                            else{if(!reader.Read())throw new InvalidDataException("冻结 JSON 属性内容缺失");reader.Skip();}
                        }
                        if(reader.TokenType!=JsonToken.EndObject || reader.Read())throw new InvalidDataException("冻结地形 JSON 未完整结束");
                    }
                    if(!sawVertices || !sawFaces || vertices!=mesh.Vertices.Count || faces!=mesh.Faces.Count)throw new InvalidOperationException("冻结资源和回读模型的完整顶点/面数量不一致");
                    report["all_double_xyz_exact"]=true;report["all_face_indices_exact"]=true;report["all_counts_equal"]=true;report["passed"]=true;
                }
            }
        }
        catch(Exception error){report["error"]=error.ToString();Console.WriteLine(error);}
        report["elapsed_seconds"]=watch.Elapsed.TotalSeconds;CalculationEngine.WriteJson(Path.Combine(output,"saved-model-audit.json"),report);CalculationEngine.WriteJson(Path.Combine(output,"saved-terrain-audit.json"),report);Console.WriteLine("SAVED_MODEL_AUDIT "+((bool)report["passed"] ? "PASS" : "FAIL"));return (bool)report["passed"] ? 0 : 2;
    }
    static void ExpectRead(JsonTextReader reader,JsonToken token){if(!reader.Read() || reader.TokenType!=token)throw new InvalidDataException("冻结地形 JSON 需要 "+token);}
    static double ReadNumber(JsonTextReader reader){if(!reader.Read() || (reader.TokenType!=JsonToken.Float && reader.TokenType!=JsonToken.Integer))throw new InvalidDataException("地形坐标不是数值");double value=Convert.ToDouble(reader.Value,System.Globalization.CultureInfo.InvariantCulture);if(Double.IsNaN(value) || Double.IsInfinity(value))throw new InvalidDataException("地形坐标不是有限值");return value;}
    static int ReadInteger(JsonTextReader reader){if(!reader.Read() || reader.TokenType!=JsonToken.Integer)throw new InvalidDataException("地形面索引不是整数");return Convert.ToInt32(reader.Value,System.Globalization.CultureInfo.InvariantCulture);}
}
