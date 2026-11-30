// 本机受认证桥接；文档变更集中到 Rhino 主线程，未发布结果保持隐藏。
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Net;
using System.Text;
using System.Threading;
using System.Diagnostics;
using Rhino;
using Rhino.Geometry;
using Rhino.DocObjects;
using Rhino.FileIO;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace QxEarthwork.Rhino8
{
    public sealed class BridgeClient : IDisposable
    {
        public readonly RhinoDoc Document;
        public readonly string DocumentId,ClientId,ResourceRoot,ProjectId;
        const string Owner="QxEarthwork.Rhino8";
        readonly string Url,Token;
        readonly HashSet<string> Commands=new HashSet<string>();
        readonly Dictionary<string,JObject> Results=new Dictionary<string,JObject>();
        readonly Dictionary<string,List<Guid>> Staged=new Dictionary<string,List<Guid>>();
        readonly List<Guid> Published=new List<Guid>();
        volatile bool Stopped,Cancelled;
        bool ModificationReported;
        int Busy;
        public bool IsCalculationRunning {get{return Volatile.Read(ref Busy)!=0;}}
        readonly int DocumentThread;
        readonly Action<Action> Dispatch;
        readonly string RuntimeDirectory;
        public bool Mutating;
        public Mesh Terrain;
        public NativeGeometry Geometry;
        public JObject LastSnapshot;
        readonly object StatusLock=new object();
        JObject StatusCache=new JObject();
        public bool ObserveStatus;
        public bool IsStopped {get{return Stopped;}}
        public JObject LatestStatus {get{lock(StatusLock)return (JObject)StatusCache.DeepClone();}}

        public BridgeClient(string discovery,RhinoDoc doc,Action<Action> dispatcher=null,string runtimeDirectory=null)
        {
            Dispatch=dispatcher;
            RuntimeDirectory=runtimeDirectory;
            var config=JObject.Parse(File.ReadAllText(discovery,Encoding.UTF8));
            if((string)config["protocol_version"]!="1.0") throw new ArgumentException("发现文件版本不支持");
            var uri=new Uri((string)config["url"]);
            if(!uri.IsLoopback || uri.Scheme!="http" || (uri.Host!="127.0.0.1" && uri.Host!="localhost"))
                throw new ArgumentException("桥接只允许本机 HTTP 地址");
            Url=uri.ToString().TrimEnd('/');Token=(string)config["token"];
            if(String.IsNullOrWhiteSpace(Token)) throw new ArgumentException("缺少认证凭据");
            ResourceRoot=Path.GetFullPath((string)config["resource_root"]);
            ProjectId=(string)config["project_id"];
            if(String.IsNullOrWhiteSpace(ProjectId))throw new ArgumentException("发现文件缺少项目身份");
            Directory.CreateDirectory(ResourceRoot);
            Document=doc;ClientId=Guid.NewGuid().ToString("N");
            DocumentThread=Thread.CurrentThread.ManagedThreadId;
            if(Document.ModelUnitSystem!=UnitSystem.Meters)
            {
                if(Document.Objects.Count==0){Document.ModelUnitSystem=UnitSystem.Meters;Document.ModelAbsoluteTolerance=0.001;}
                else throw new ArgumentException("请先运行 QxUnitsToMeters，按文档声明单位将几何换算为米，再连接挖填工作区");
            }
            DocumentId=doc.Strings.GetValue("qx_document_id");
            if(String.IsNullOrEmpty(DocumentId)) {DocumentId=Guid.NewGuid().ToString("N");doc.Strings.SetString("qx_document_id",DocumentId);}
            Geometry=new NativeGeometry(Math.Max(doc.ModelAbsoluteTolerance,0.0001));
            RestoreDocument();
            Hello();
            RhinoDoc.SelectObjects+=OnSelection;
            RhinoDoc.DeleteRhinoObject+=OnDeleted;
            RhinoDoc.ReplaceRhinoObject+=OnReplaced;
            RhinoDoc.BeforeTransformObjects+=OnTransform;
            RhinoDoc.CloseDocument+=OnClose;
            new Thread(Poll){IsBackground=true,Name="Qx Rhino bridge"}.Start();
        }

        JObject Request(string path,JObject payload,int timeout=10000)
        {
            var request=(HttpWebRequest)WebRequest.Create(Url+path);
            request.Method=payload==null ? "GET" : "POST";
            request.Timeout=timeout;request.ReadWriteTimeout=timeout;request.Proxy=null;
            request.Headers[HttpRequestHeader.Authorization]="Bearer "+Token;
            if(payload!=null)
            {
                payload["client_id"]=ClientId;
                byte[] bytes=Encoding.UTF8.GetBytes(payload.ToString(Formatting.None));
                request.ContentType="application/json";request.ContentLength=bytes.Length;
                using(var stream=request.GetRequestStream()) stream.Write(bytes,0,bytes.Length);
            }
            using(var response=(HttpWebResponse)request.GetResponse())
            using(var reader=new StreamReader(response.GetResponseStream(),Encoding.UTF8))
                return JObject.Parse(reader.ReadToEnd());
        }

        void Hello()
        {
            var hello=new JObject();hello["protocol_version"]="1.0";hello["document_id"]=DocumentId;hello["document_serial"]=Document.RuntimeSerialNumber;
            hello["exclusive_session"]=true;
            hello["rhino_version"]=RhinoApp.Version.ToString();
            hello["capabilities"]=new JArray("native_terrain","native_loft","native_boolean","native_volume","native_section","two_phase_commit","terrain_box_bounds_v1");
            JObject proof=null;Ui(delegate{proof=PublishedProof();});hello["published_result"]=proof;
            Request("/v1/hello",hello);
        }

        public JObject RequestAction(string action,JObject data)
        {
            if(Stopped)throw new InvalidOperationException("工程连接已关闭，请重新连接");
            return Request("/v1/action",new JObject(new JProperty("action",action),new JProperty("data",data??new JObject())));
        }

        bool Owned(RhinoObject obj)
        {return obj!=null && obj.Attributes.GetUserString("owner_plugin")==Owner && obj.Attributes.GetUserString("project_id")==ProjectId;}
        void Stamp(ObjectAttributes attr)
        {attr.SetUserString("owner_plugin",Owner);attr.SetUserString("project_id",ProjectId);}
        public RhinoObject[] AllObjects()
        {return Document.Objects.GetObjectList(new ObjectEnumeratorSettings{ObjectTypeFilter=ObjectType.AnyObject,NormalObjects=true,HiddenObjects=true,LockedObjects=true}).ToArray();}
        string DocumentKey(string suffix){return "qx_"+ProjectId+"_"+suffix;}
        static string Fingerprint(RhinoObject obj)
        {return CalculationEngine.HashText(obj.Geometry.DataCRC(0).ToString(System.Globalization.CultureInfo.InvariantCulture)+"|"+String.Join("|",new[]{"qx_role","qx_asset_id","qx_segment_id","qx_participants","qx_input_hash","volume"}.Select(k=>obj.Attributes.GetUserString(k)??"")));}

        void RestoreDocument()
        {
            string saved=Document.Strings.GetValue(DocumentKey("published"));
            if(!String.IsNullOrEmpty(saved))
            {
                var manifest=JObject.Parse(saved);
                foreach(var entry in ((JObject)manifest["objects"]).Properties())
                {Guid id;if(Guid.TryParse(entry.Name,out id) && Owned(Document.Objects.FindId(id)))Published.Add(id);}
            }
            saved=Document.Strings.GetValue(DocumentKey("snapshot"));
            if(!String.IsNullOrEmpty(saved))LastSnapshot=JObject.Parse(saved);
            foreach(var obj in AllObjects())
            {
                if(!Owned(obj))continue;
                if(obj.Attributes.GetUserString("qx_status")=="prepared")
                {string id=obj.Attributes.GetUserString("qx_result_id");if(!Staged.ContainsKey(id))Staged[id]=new List<Guid>();Staged[id].Add(obj.Id);}
                if(Published.Contains(obj.Id) && obj.Attributes.GetUserString("qx_role")=="terrain" && obj.Geometry is Mesh)Terrain=((Mesh)obj.Geometry).DuplicateMesh();
            }
        }

        JObject PublishedProof()
        {
            string saved=Document.Strings.GetValue(DocumentKey("published"));
            if(String.IsNullOrEmpty(saved))return null;
            var manifest=JObject.Parse(saved);var expected=(JObject)manifest["objects"];
            string result=(string)manifest["result_id"];
            var found=AllObjects().Where(o=>Owned(o) && o.Attributes.GetUserString("qx_result_id")==result).ToList();
            bool valid=found.Count==expected.Count && found.Count>0;
            foreach(var obj in found)if((string)expected[obj.Id.ToString()]!=Fingerprint(obj) || obj.Attributes.GetUserString("qx_input_hash")!=(string)manifest["input_hash"])valid=false;
            manifest.Remove("objects");manifest["object_count"]=found.Count;manifest["geometry_verified"]=valid;return manifest;
        }

        void SavePublished(JObject result,IEnumerable<Guid> ids)
        {
            var objects=new JObject();foreach(var id in ids){var obj=Document.Objects.FindId(id);if(!Owned(obj))throw new IOException("发布对象缺失");objects[id.ToString()]=Fingerprint(obj);}
            var manifest=new JObject(new JProperty("result_id",result["result_id"]),new JProperty("input_hash",result["input_hash"]),
                new JProperty("geometry_hash",result["geometry_hash"]),new JProperty("document_id",DocumentId),new JProperty("objects",objects));
            Document.Strings.SetString(DocumentKey("published"),manifest.ToString(Formatting.None));
            if(LastSnapshot!=null)Document.Strings.SetString(DocumentKey("snapshot"),LastSnapshot.ToString(Formatting.None));
        }

        void Poll()
        {
            bool disconnected=false;
            DateTime checkAt=DateTime.UtcNow.AddSeconds(2);
            DateTime statusAt=DateTime.MinValue;
            while(!Stopped)
            {
                try
                {
                    if(disconnected) {Hello();disconnected=false;}
                    if(ObserveStatus && DateTime.UtcNow>=statusAt)
                    {
                        var status=Request("/v1/status",null);
                        lock(StatusLock)StatusCache=status;
                        statusAt=DateTime.UtcNow.AddSeconds(1);
                    }
                    var response=Request("/v1/commands?client_id="+Uri.EscapeDataString(ClientId),null);
                    foreach(JObject command in (JArray)response["commands"])
                    {
                        string id=(string)command["command_id"];
                        lock(Commands) if(Commands.Contains(id)) {Ack(id,"done",null);continue;}
                        try {Execute((string)command["type"],(JObject)command["payload"]);lock(Commands) Commands.Add(id);Ack(id,"done",null);}
                        catch(Exception e) {Failure((string)command["payload"]["job_id"],"COMMAND_FAILED",e.Message);lock(Commands) Commands.Add(id);Ack(id,"failed",e.Message);}
                    }
                    if(Busy==0 && !ModificationReported && Published.Count>0 && DateTime.UtcNow>=checkAt)
                    {
                        checkAt=DateTime.UtcNow.AddSeconds(2);JObject proof=null;
                        Ui(delegate{if(!Stopped && Document.IsAvailable && !Document.IsClosing)proof=PublishedProof();});
                        if(proof!=null && !(bool)proof["geometry_verified"]){ModificationReported=true;Event("model_modified",new JObject());}
                    }
                }
                catch(WebException) {disconnected=true;lock(StatusLock)StatusCache=new JObject(new JProperty("connected",false),new JProperty("result_status","DISCONNECTED"));}
                catch(Exception e) {RhinoApp.WriteLine("渠系桥接："+e.Message);}
                Thread.Sleep(disconnected ? 1500 : 250);
            }
        }

        void Ack(string id,string status,string message)
        {var data=new JObject();data["command_id"]=id;data["status"]=status;data["message"]=message;Request("/v1/ack",data);}

        public void Event(string name,JObject data)
        {
            data["event"]=name;data["document_id"]=DocumentId;
            ThreadPool.QueueUserWorkItem(delegate {try {Request("/v1/event",data);} catch(Exception) {}});
        }

        void Failure(string job,string code,string message)
        {
            var data=new JObject();data["job_id"]=job;data["code"]=code;data["message"]=message;
            try {Request("/v1/failure",data);} catch(Exception) {}
            RhinoApp.WriteLine("渠系联动失败："+message);
        }

        public void Ui(Action action)
        {
            if(Thread.CurrentThread.ManagedThreadId==DocumentThread){action();return;}
            Exception error=null;
            using(var done=new ManualResetEvent(false))
            {
                Action run=delegate {try {action();} catch(Exception e) {error=e;} finally {done.Set();}};
                if(Dispatch!=null)Dispatch(run);else RhinoApp.InvokeOnUiThread(run);
                if(!done.WaitOne(300000)) throw new TimeoutException("Rhino 文档操作超时");
            }
            if(error!=null) throw new InvalidOperationException(error.Message,error);
        }

        void Execute(string kind,JObject data)
        {
            if(kind=="open_workbench") {Ui(delegate {RhinoApp.RunScript("_QxEarthwork",false);});return;}
            if(kind=="cancel") {Cancelled=true;return;}
            if(kind=="calculate") {BeginCalculation(data);return;}
            if(kind=="terrain_import") {Ui(delegate {ImportTerrain(data);});return;}
            if(kind=="terrain_select") {Ui(delegate {SelectTerrain(data);});return;}
            if(kind=="axis_select") {Ui(delegate {SelectAxis(data);});return;}
            if(kind=="sample_terrain") {Sample(data);return;}
            if(kind=="terrain_box_bounds") {Ui(delegate {SampleTerrainBoxBounds(data);});return;}
            if(kind=="commit") {Commit(data);return;}
            if(kind=="publish") {Ui(delegate {Publish(data);});return;}
            if(kind=="rollback") {Ui(delegate {Rollback(data);});return;}
            if(kind=="select") {Ui(delegate {Select(data);});return;}
            if(kind=="show_stage") {Ui(delegate {ShowStage((string)data["role"]);});return;}
            if(kind=="section") {Ui(delegate {Section(data);});return;}
            if(kind=="export_dxf") {Ui(delegate {ExportDxf(data);});return;}
            throw new ArgumentException("未知桥接命令："+kind);
        }

        void BeginCalculation(JObject data)
        {
            if(Interlocked.CompareExchange(ref Busy,1,0)!=0) throw new InvalidOperationException("已有几何任务正在运行");
            Geometry.ClearTerrainQueryIndex();
            Cancelled=false;
            // 监控线程不操作交互文档；原生几何在独立计算器进程中执行。
            var worker=new Thread((ThreadStart)delegate {
                string job=(string)data["job_id"];
                try
                {
                    string path=CalculationEngine.SafeResource(ResourceRoot,(string)data["snapshot_path"]);
                    if(CalculationEngine.HashFile(path)!=(string)data["snapshot_sha256"]) throw new IOException("冻结快照文件校验失败");
                    var snapshot=JObject.Parse(File.ReadAllText(path,Encoding.UTF8));
                    if((string)snapshot["input_hash"]!=(string)data["input_hash"]) throw new IOException("冻结快照输入身份不匹配");
                    string resultDir=CalculationEngine.SafeResource(ResourceRoot,(string)data["result_dir"]);
                    Action<string,double> report=delegate(string message,double progress) {
                        var update=new JObject();update["job_id"]=job;update["input_hash"]=data["input_hash"].DeepClone();
                        update["phase"]="native_geometry";update["message"]=message;update["progress"]=progress;
                        Request("/v1/progress",update);
                    };
                    // 每个任务独立加载 Rhino 原生内核，取消或失败不会损坏交互文档。
                    string folder=String.IsNullOrEmpty(RuntimeDirectory) ? Path.GetDirectoryName(typeof(BridgeClient).Assembly.Location) : RuntimeDirectory;
                    string runner=Path.Combine(folder,"QxNativeRunner.exe");
                    string manifestPath=Path.Combine(folder,"plugin-manifest.json");
                    if(!File.Exists(runner) || !File.Exists(manifestPath))throw new IOException("缺少配套原生计算器或构建清单，请重新安装完整插件目录");
                    var manifest=JObject.Parse(File.ReadAllText(manifestPath,Encoding.UTF8));
                    if(CalculationEngine.HashFile(runner)!=(string)manifest["runner_sha256"])throw new IOException("原生计算器与构建清单不匹配");
                    string rhinoSystem=Path.GetDirectoryName(typeof(RhinoApp).Assembly.Location);
                    var info=new ProcessStartInfo(runner,"\""+rhinoSystem+"\" calculate \""+path+"\" \""+resultDir+"\" \""+ResourceRoot+"\" \""+DocumentId+"\"")
                        {UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,
                         StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8};
                    var errors=new StringBuilder();
                    string phase="正在启动 Rhino 原生计算器";double fraction=0;
                    using(var process=new Process{StartInfo=info})
                    {
                        process.OutputDataReceived+=delegate(object sender,DataReceivedEventArgs line){
                            if(line.Data==null || !line.Data.StartsWith("PROGRESS "))return;
                            var parts=line.Data.Split(new[]{' '},3);double value;
                            if(parts.Length==3 && Double.TryParse(parts[1],System.Globalization.NumberStyles.Float,System.Globalization.CultureInfo.InvariantCulture,out value))
                            {phase=parts[2];fraction=value;try{report(phase,fraction);}catch(Exception){}}
                        };
                        process.ErrorDataReceived+=delegate(object sender,DataReceivedEventArgs line){if(line.Data!=null)lock(errors)errors.AppendLine(line.Data);};
                        process.Start();process.BeginOutputReadLine();process.BeginErrorReadLine();
                        var heartbeat=DateTime.UtcNow;
                        while(!process.WaitForExit(200))
                        {
                            if(Cancelled || Stopped){process.Kill();process.WaitForExit();throw new OperationCanceledException("计算已取消");}
                            if((DateTime.UtcNow-heartbeat).TotalSeconds>=1){heartbeat=DateTime.UtcNow;try{report(phase,fraction);}catch(Exception){}}
                        }
                        process.WaitForExit();
                        if(process.ExitCode!=0)throw new InvalidOperationException("Rhino 原生任务失败："+errors.ToString());
                    }
                    string[] results=Directory.GetFiles(resultDir,"result-*.json");
                    if(results.Length!=1)throw new IOException("原生任务没有返回唯一结果");
                    var result=JObject.Parse(File.ReadAllText(results[0],Encoding.UTF8));
                    if(Cancelled || Stopped) throw new OperationCanceledException("计算已取消，结果不发布");
                    LastSnapshot=snapshot;
                    lock(Results) Results[(string)result["result_id"]]=result;
                    var response=new JObject();response["job_id"]=job;response["input_hash"]=data["input_hash"].DeepClone();response["result"]=result;
                    Request("/v1/result",response);
                }
                catch(Exception e) {Failure(job,e is OperationCanceledException ? "CANCELLED" : "GEOMETRY_FAILED",e.Message);}
                finally {Interlocked.Exchange(ref Busy,0);GC.Collect();}
            },32*1024*1024){IsBackground=true,Name="Qx native geometry"};
            worker.SetApartmentState(ApartmentState.STA);worker.Start();
        }

        void Commit(JObject data)
        {
            string resultId=(string)data["result_id"];
            JObject result;
            lock(Results) Results.TryGetValue(resultId,out result);
            if(result==null)
            {
                string jobDir=CalculationEngine.SafeResource(ResourceRoot,Path.Combine("jobs",(string)data["job_id"]));
                string prepared=Path.Combine(jobDir,"prepared_result.json");
                result=JObject.Parse(File.ReadAllText(prepared,Encoding.UTF8));
                lock(Results) Results[resultId]=result;
            }
            if((string)result["geometry_hash"]!=(string)data["geometry_hash"] || (string)result["input_hash"]!=(string)data["input_hash"])
                throw new IOException("提交对象与冻结结果不匹配");
            string modelPath=CalculationEngine.SafeResource(ResourceRoot,(string)result["model_path"]);
            if(CalculationEngine.HashFile(modelPath)!=(string)result["model_sha256"]) throw new IOException("待提交模型哈希不匹配");
            Ui(delegate {
                if(Staged.ContainsKey(resultId)) return;
                var ids=new List<Guid>();
                Mutating=true;uint undo=Document.BeginUndoRecord("发布渠系挖填模型");
                try
                {
                    using(var model=File3dm.Read(modelPath))
                    {
                        if(model==null) throw new IOException("待提交3DM无法读取");
                        foreach(var item in model.Objects)
                        {
                            var attr=item.Attributes.Duplicate();attr.SetUserString("qx_result_id",resultId);
                            Stamp(attr);attr.SetUserString("qx_input_hash",(string)result["input_hash"]);
                            attr.SetUserString("qx_commit_id",(string)data["commit_id"]);attr.SetUserString("qx_status","prepared");
                            Guid id=Document.Objects.Add(item.Geometry,attr);
                            if(id==Guid.Empty) throw new IOException("Rhino 添加暂存对象失败");
                            ids.Add(id);if(id!=item.Id)throw new IOException("Rhino 对象身份冲突，请移除重复导入的本插件成果后重试");
                        }
                    }
                    Staged.Add(resultId,ids);
                    foreach(var old in Published)Document.Objects.Hide(old,true);
                    foreach(var id in ids)Document.Objects.Show(id,true);
                    Document.Views.Redraw();
                }
                catch {foreach(var id in ids) Document.Objects.Delete(id,true);foreach(var id in Published)Document.Objects.Show(id,true);throw;}
                finally {if(undo!=0)Document.EndUndoRecord(undo);Mutating=false;}
            });
            var confirmation=(JObject)data.DeepClone();confirmation["document_id"]=DocumentId;
            Request("/v1/committed",confirmation);
        }

        void Publish(JObject data)
        {
            string id=(string)data["result_id"];
            List<Guid> staged;
            if(!Staged.TryGetValue(id,out staged)) throw new InvalidOperationException("找不到已提交对象，不能发布");
            Mutating=true;
            try
            {
                foreach(var old in Published) Document.Objects.Hide(old,true);
                Published.Clear();Published.AddRange(staged);
                foreach(var item in staged)
                {
                    var obj=Document.Objects.FindId(item);
                    if(obj==null) throw new IOException("已提交对象被删除");
                    var attr=obj.Attributes.Duplicate();attr.SetUserString("qx_status","published");
                    Document.Objects.ModifyAttributes(item,attr,true);Document.Objects.Show(item,true);
                }
                JObject result;lock(Results)Results.TryGetValue(id,out result);
                if(result==null)throw new InvalidOperationException("发布结果元数据缺失");
                SavePublished(result,staged);Document.Strings.SetString("qx_published_result_id",id);Document.Views.Redraw();
                ModificationReported=false;
            }
            finally {Mutating=false;}
        }

        void Rollback(JObject data)
        {
            List<Guid> staged;string id=(string)data["result_id"];
            if(!Staged.TryGetValue(id,out staged)) return;
            Mutating=true;
            try {foreach(var item in staged) Document.Objects.Delete(item,true);Staged.Remove(id);foreach(var item in Published) Document.Objects.Show(item,true);Document.Views.Redraw();}
            finally {Mutating=false;}
        }

        public void ImportTerrain(JObject data)
        {
            string path=Path.GetFullPath((string)data["source_path"]);
            string extension=Path.GetExtension(path).ToLowerInvariant();
            if(!File.Exists(path) || (extension!=".dwg" && extension!=".dxf" && extension!=".3dm")) throw new ArgumentException("请选择有效的 DWG、DXF 或 3DM");
            if(data["native_sources_path"]!=null)
            {
                string resource=CalculationEngine.SafeResource(ResourceRoot,(string)data["native_sources_path"]);
                var source=NativeTerrainSources.Read(resource,(string)data["native_sources_sha256"]);
                var evidence=new JObject(new JProperty("native_sources_path",resource),new JProperty("native_sources_sha256",source.SourceSha256),
                    new JProperty("source_point_count",source.Points.Count));
                foreach(string field in new[]{"raw_native_sources_path","quality_report_path"})
                {
                    if(data[field]==null)continue;
                    string hashField=field.Replace("_path","_sha256");
                    string audited=CalculationEngine.SafeResource(ResourceRoot,(string)data[field]);
                    if(CalculationEngine.HashFile(audited)!=(string)data[hashField])throw new IOException("地形处理记录摘要不符");
                    evidence[field]=audited;evidence[hashField]=data[hashField];
                }
                if(evidence["quality_report_path"]!=null)
                    evidence["elevation_filter"]=JObject.Parse(File.ReadAllText((string)evidence["quality_report_path"],System.Text.Encoding.UTF8));
                bool pointCloud=(string)data["meshing_method"]=="meshpatch_points";
                evidence["meshing_method"]=pointCloud ? "meshpatch_points" : "meshpatch";
                evidence["constraint_mode"]=pointCloud ? "point_cloud" : "contour_edges";
                var terrainPoints=source.Points;var terrainConstraints=source.Constraints;
                if((string)data["conflict_policy"]=="gcd_max")
                {
                    string audit=Path.Combine(Path.GetDirectoryName(resource),"terrain-height-resolution.json");
                    source.ResolveGcdMax(audit);evidence["conflict_policy"]="gcd_max";
                    evidence["height_resolution_path"]=audit;evidence["height_resolution_sha256"]=CalculationEngine.HashFile(audit);
                }
                if((bool?)data["filter_elevation_outliers"]??(evidence["elevation_filter"]==null))
                {
                    var cleaned=NativeTerrainQuality.Clean(terrainPoints,terrainConstraints);
                    terrainPoints=cleaned.Points;terrainConstraints=cleaned.Constraints;
                    evidence["elevation_filter"]=cleaned.Report;
                }
                Polyline boundary=data["boundary"] is JArray ? new Polyline(((JArray)data["boundary"]).Select(NativeGeometry.Point)) : null;
                var holes=new List<Polyline>();
                if(data["holes"] is JArray)foreach(JArray hole in (JArray)data["holes"])holes.Add(new Polyline(hole.Select(NativeGeometry.Point)));
                var made=Geometry.BuildTerrainMeshPatch(terrainPoints,pointCloud ? new List<IList<Point3d>>() : terrainConstraints,boundary,holes,
                    (bool?)data["automatic_boundary"]??true,(double?)data["boundary_gap_factor"]??4.0,
                    NativeGeometry.IndependentElevationPoints(terrainPoints,terrainConstraints));
                evidence["boundary_filter"]=Geometry.LastTerrainBoundaryReport;
                AcceptTerrain(made,path,source.EntityCount,source.Statistics,evidence);return;
            }
            using(var isolated=RhinoDoc.CreateHeadless(null))
            {
                isolated.ModelUnitSystem=UnitSystem.Meters;
                if(!isolated.Import(path)) throw new IOException("Rhino 原生地形导入失败");
                BuildSelectedTerrain(isolated.Objects.GetObjectList(ObjectType.AnyObject).ToArray(),data,path);
            }
        }

        public void SelectTerrain(JObject data)
        {
            using(var get=new Rhino.Input.Custom.GetObject())
            {
                get.SetCommandPrompt("选择原始地形点、等高线、地形网格或曲面");
                get.GeometryFilter=ObjectType.Point|ObjectType.PointSet|ObjectType.Curve|ObjectType.Mesh|ObjectType.Surface|ObjectType.Brep;
                get.GetMultiple(1,0);
                if(get.CommandResult()!=Rhino.Commands.Result.Success) throw new OperationCanceledException("地形选择已取消");
                BuildSelectedTerrain(get.Objects().Select(o=>o.Object()).ToArray(),data,"Rhino selection");
            }
        }

        public void SelectAxis(JObject data)
        {
            if(Document.ModelUnitSystem!=UnitSystem.Meters)throw new ArgumentException("绑定轴线前请将 Rhino 文档单位转换为米");
            using(var get=new Rhino.Input.Custom.GetObject())
            {
                get.SetCommandPrompt("选择真实空间管轴线或渠道内底线");get.GeometryFilter=ObjectType.Curve;get.Get();
                if(get.CommandResult()!=Rhino.Commands.Result.Success)throw new OperationCanceledException("轴线选择已取消");
                SubmitAxis(get.Object(0).Curve(),data);
            }
        }

        public void SubmitAxis(Curve curve,JObject data)
        {
            if(Document.ModelUnitSystem!=UnitSystem.Meters)throw new ArgumentException("绑定轴线前请将 Rhino 文档单位转换为米");
            if(String.IsNullOrWhiteSpace((string)data["asset_id"]))throw new ArgumentException("请选择需要绑定轴线的建筑物ID");
            bool grasshopper=(bool?)data["grasshopper"]==true;
            var before=grasshopper ? Request("/v1/status",null) : null;
            var alignment=NativeAlignment.Bind(curve,ResourceRoot,(double?)data["station_start"]??0,
                (double?)data["sample_spacing"]??5,(double?)data["chord_tolerance"]??0.01,(string)data["elevation_reference"]);
            var payload=new JObject(new JProperty("asset_id",data["asset_id"]),new JProperty("alignment",alignment));
            if(grasshopper)
            {
                payload["source"]="grasshopper";payload["expected_design_revision"]=before["design_revision"];
                payload["expected_project_generation"]=before["project_generation"];
            }
            Event("axis_bound",payload);
        }

        public void SubmitTerrain(Mesh source)
        {
            if(Document.ModelUnitSystem!=UnitSystem.Meters)throw new ArgumentException("地形必须使用米制坐标");
            if(source==null || !source.IsValid || source.Faces.Count==0)throw new ArgumentException("Grasshopper 地形网格无效");
            var terrain=source.DuplicateMesh();terrain.Vertices.UseDoublePrecisionVertices=true;
            terrain.Faces.ConvertQuadsToTriangles();terrain.Normals.ComputeNormals();
            AcceptTerrain(terrain,"Grasshopper",1,new JObject(new JProperty("Mesh",1)));
        }

        void BuildSelectedTerrain(RhinoObject[] objects,JObject options,string source)
        {
            var points=new List<Point3d>();var edges=new List<IList<Point3d>>();var meshes=new List<Mesh>();
            var evidence=new JObject();
            var requestedLayers=options["layer_names"] as JArray;
            HashSet<string> layers=requestedLayers==null ? null : new HashSet<string>(requestedLayers.Select(t=>(string)t));
            double spacing=(double?)options["sample_spacing"]??2.0;
            if(spacing<=0) throw new ArgumentException("地形采样间距必须大于零");
            var stats=new JObject();int accepted=0;
            foreach(var obj in objects)
            {
                string layer=obj.Document.Layers[obj.Attributes.LayerIndex].FullPath;
                if(layers!=null && !layers.Contains(layer)) continue;
                var key=obj.Geometry.ObjectType.ToString();stats[key]=(int?)stats[key]+1??1;
                var point=obj.Geometry as Rhino.Geometry.Point;
                if(point!=null) {points.Add(point.Location);accepted++;continue;}
                var cloud=obj.Geometry as PointCloud;
                if(cloud!=null) {points.AddRange(cloud.GetPoints());accepted++;continue;}
                var mesh=obj.Geometry as Mesh;
                if(mesh!=null) {meshes.Add(mesh.DuplicateMesh());accepted++;continue;}
                var curve=obj.Geometry as Curve;
                if(curve!=null)
                {
                    if(curve.GetBoundingBox(true).Diagonal.Length<Geometry.Tolerance) continue;
                    Polyline polyline;
                    if(!curve.TryGetPolyline(out polyline))
                    {
                        var parameters=curve.DivideByLength(spacing,true);
                        if(parameters==null) continue;
                        polyline=new Polyline(parameters.Select(curve.PointAt));
                    }
                    points.AddRange(polyline);edges.Add(polyline.ToList());accepted++;continue;
                }
                var brep=obj.Geometry as Brep;
                if(brep==null && obj.Geometry is Surface) brep=((Surface)obj.Geometry).ToBrep();
                if(brep!=null) {var made=Mesh.CreateFromBrep(brep,MeshingParameters.Default);if(made!=null) meshes.AddRange(made);accepted++;}
            }
            Mesh terrain;
            if(meshes.Count>0 && points.Count==0)
            {
                terrain=new Mesh();terrain.Vertices.UseDoublePrecisionVertices=true;
                foreach(var mesh in meshes) {terrain.Append(mesh);mesh.Dispose();}
                // 已建地形按原双精度 XYZ 和面索引接收。CombineIdentical 使用单精度
                // 坐标识别相同点，大地坐标下会把不同测量点合并并产生退化三角面。
                // Append 已保留各源网格的索引；此处不再次合点或重新建网。
                terrain.Faces.ConvertQuadsToTriangles();terrain.Normals.ComputeNormals();
            }
            else
            {
                foreach(var mesh in meshes) {for(int n=0;n<mesh.Vertices.Count;n++) points.Add(mesh.Vertices.Point3dAt(n));mesh.Dispose();}
                if((bool?)options["filter_elevation_outliers"]??true)
                {
                    var cleaned=NativeTerrainQuality.Clean(points,edges);
                    points=cleaned.Points;edges=cleaned.Constraints;evidence["elevation_filter"]=cleaned.Report;
                }
                Polyline boundary=null;var holes=new List<Polyline>();
                if(options["boundary"] is JArray) boundary=new Polyline(((JArray)options["boundary"]).Select(NativeGeometry.Point));
                if(options["holes"] is JArray) foreach(JArray hole in (JArray)options["holes"]) holes.Add(new Polyline(hole.Select(NativeGeometry.Point)));
                bool pointCloud=options["meshing_method"]==null || (string)options["meshing_method"]=="meshpatch_points";
                terrain=Geometry.BuildTerrainMeshPatch(points,pointCloud ? new List<IList<Point3d>>() : edges,boundary,holes,
                    (bool?)options["automatic_boundary"]??true,(double?)options["boundary_gap_factor"]??4.0,
                    NativeGeometry.IndependentElevationPoints(points,edges));
                evidence["boundary_filter"]=Geometry.LastTerrainBoundaryReport;
            }
            AcceptTerrain(terrain,source,accepted,stats,evidence.Count>0 ? evidence : null);
        }

        void AcceptTerrain(Mesh terrain,string source,int accepted,JObject stats,JObject sourceEvidence=null)
        {
            if(!terrain.IsValid || terrain.Faces.Count==0)
            {
                string reason;terrain.IsValidWithLog(out reason);
                throw new InvalidOperationException("原生地形计算网无效："+reason);
            }
            Geometry.ClearTerrainQueryIndex();
            if(Terrain!=null) Terrain.Dispose();Terrain=terrain;
            string terrainId=Guid.NewGuid().ToString("N");
            string path=Path.Combine(ResourceRoot,"terrain",terrainId+".json");
            Geometry.WriteMesh(path,terrain);
            var bounds=terrain.GetBoundingBox(true);var description=new JObject();
            description["terrain_id"]=terrainId;description["geometry_hash"]=CalculationEngine.HashFile(path);description["mesh_sha256"]=CalculationEngine.HashFile(path);
            description["mesh_path"]=path;description["vertex_count"]=terrain.Vertices.Count;description["face_count"]=terrain.Faces.Count;
            description["bounds"]=new JArray(NativeGeometry.PointJson(bounds.Min),NativeGeometry.PointJson(bounds.Max));
            description["source"]=source;description["unit_system"]="m";description["local_origin"]=NativeGeometry.PointJson(bounds.Min);description["document_id"]=DocumentId;
            description["source_object_count"]=accepted;description["source_types"]=stats;
            if(sourceEvidence!=null)description["source_preprocessing"]=sourceEvidence;
            // 完整地形资源在主程序逐点、逐面核验后才接收；整图校验需要与文档操作相同的等待窗口。
            var response=new JObject();response["terrain"]=description;response["document_id"]=DocumentId;Request("/v1/terrain",response,300000);
            Mutating=true;
            try
            {
                foreach(var obj in Document.Objects.GetObjectList(ObjectType.Mesh).ToArray())
                    if(Owned(obj) && obj.Attributes.GetUserString("qx_role")=="terrain" && String.IsNullOrEmpty(obj.Attributes.GetUserString("qx_result_id"))) Document.Objects.Delete(obj,true);
                var attributes=new ObjectAttributes {Name="原生冻结计算地形"};attributes.SetUserString("qx_role","terrain");attributes.SetUserString("qx_terrain_id",terrainId);
                Stamp(attributes);
                Document.Objects.AddMesh(terrain,attributes);Document.Views.Redraw();
            }
            finally {Mutating=false;}
            RhinoApp.WriteLine("地形已接收："+terrain.Vertices.Count+"点 / "+terrain.Faces.Count+"三角面");
        }

        void Sample(JObject data)
        {
            if(Terrain==null) throw new InvalidOperationException("当前 Rhino 会话尚无计算地形");
            var sampled=new JArray();var missing=new JArray();int index=0;
            foreach(JArray point in (JArray)data["points_xy"])
            {
                double x=(double)point[0],y=(double)point[1];double? z=Geometry.TerrainHeight(Terrain,x,y);
                if(z.HasValue) sampled.Add(new JArray(x,y,z.Value));else {sampled.Add(JValue.CreateNull());missing.Add(index);}
                index++;
            }
            var response=new JObject();response["request_id"]=data["request_id"];response["points_xyz"]=sampled;response["missing_indices"]=missing;
            Event("terrain_samples",response);
        }

        void SampleTerrainBoxBounds(JObject data)
        {
            if(Stopped) throw new InvalidOperationException("工程连接已关闭，请重新连接");
            if(Terrain==null) throw new InvalidOperationException("当前 Rhino 会话尚无计算地形");
            var boxes=data["boxes_xy"] as JArray;
            if(boxes==null) throw new ArgumentException("boxes_xy 必须是 XY 范围数组");
            for(int index=0;index<boxes.Count;index++)
            {
                var box=boxes[index] as JArray;
                if(box==null || box.Count!=4) throw new ArgumentException("boxes_xy["+index+"] 必须为 [min_x,min_y,max_x,max_y]");
                var values=new double[4];
                for(int coordinate=0;coordinate<4;coordinate++)
                {
                    var value=box[coordinate];
                    if(value==null || (value.Type!=JTokenType.Integer && value.Type!=JTokenType.Float))
                        throw new ArgumentException("boxes_xy["+index+"]["+coordinate+"] 必须为有限数值");
                    values[coordinate]=NativeGeometry.Number(value,"boxes_xy["+index+"]["+coordinate+"]");
                }
                if(values[2]<values[0] || values[3]<values[1])
                    throw new ArgumentException("boxes_xy["+index+"] 最大坐标不得小于最小坐标");
            }
            var bounds=Geometry.TerrainBoxBounds(Terrain,boxes);
            var response=new JObject();response["request_id"]=data["request_id"];response["bounds"]=bounds;
            Event("terrain_box_bounds",response);
        }

        void ExportDxf(JObject data)
        {
            string model=CalculationEngine.SafeResource(ResourceRoot,(string)data["model_path"]);
            if(CalculationEngine.HashFile(model)!=(string)data["model_sha256"])throw new IOException("已发布模型文件哈希不匹配");
            string target=Path.GetFullPath((string)data["output_path"]);
            if(Path.GetExtension(target).ToLowerInvariant()!=".dxf")throw new ArgumentException("成果输出须为DXF文件");
            using(var isolated=RhinoDoc.CreateHeadless(null))
            using(var modelFile=File3dm.Read(model))
            {
                isolated.ModelUnitSystem=UnitSystem.Meters;
                isolated.ModelAbsoluteTolerance=DxfDeclaredTolerance();
                var layers=new Dictionary<string,int>();
                foreach(var obj in modelFile.Objects)
                {
                    string role=obj.Attributes.GetUserString("qx_role");
                    if(!new[]{"terrain","structure","cut","backfill","embankment"}.Contains(role))continue;
                    if(!layers.ContainsKey(role))layers[role]=isolated.Layers.Add(new Layer{Name="QX_EW_"+role.ToUpperInvariant()});
                    var attributes=obj.Attributes.Duplicate();attributes.LayerIndex=layers[role];
                    attributes.SetUserString("qx_source_result_id",(string)data["result_id"]);
                    attributes.SetUserString("qx_source_model_sha256",(string)data["model_sha256"]);
                    // DXF 默认方案可能将 Brep 降成线框，显式导出原生网格，保留真实面和闭合体。
                    using(var mesh=DxfMesh(obj.Geometry,role))
                        if(isolated.Objects.AddMesh(mesh,attributes)==Guid.Empty)throw new IOException("DXF实体添加失败");
                }
                if(!isolated.Export(target))throw new IOException("Rhino 原生DXF导出失败");
            }
            var result=new JObject();result["result_id"]=data["result_id"];result["output_path"]=target;Event("dxf_exported",result);
        }

        Mesh DxfMesh(GeometryBase geometry,string role)
        {
            var sourceMesh=geometry as Mesh;
            var brep=geometry as Brep;
            if(sourceMesh!=null)
            {
                // 原网已经是发布几何。世界大坐标下的CombineIdentical/Weld按单精度
                // 识别顶点，会合并原本不同的双精度XYZ；地形绝不能再次规整或删面。
                var copy=sourceMesh.DuplicateMesh();
                try
                {
                    copy.Vertices.UseDoublePrecisionVertices=true;
                    if(!copy.IsValid || copy.Vertices.Count<3 || copy.Faces.Count==0)
                        throw new IOException("DXF原始网格无效");
                    if(role!="terrain")
                    using(var local=copy.DuplicateMesh())
                    {
                        var bounds=local.GetBoundingBox(true);
                        if(!bounds.IsValid || !local.Transform(Transform.Translation(-bounds.Center.X,-bounds.Center.Y,-bounds.Center.Z)))
                            throw new IOException("DXF网格局部坐标变换失败");
                        DxfSolidVolume(local);
                    }
                    return copy;
                }
                catch {copy.Dispose();throw;}
            }
            if(brep==null || role=="terrain")throw new IOException("DXF模型包含不支持的实体类型");
            if(!brep.IsValid || !brep.IsSolid || !brep.IsManifold || brep.SolidOrientation!=BrepSolidOrientation.Outward)
                throw new IOException("DXF原始Brep没有保持有效闭合流形且朝外");
            var box=brep.GetBoundingBox(true);
            if(!box.IsValid)throw new IOException("DXF原始Brep包围范围无效");
            var anchor=box.Center;
            using(var local=brep.DuplicateBrep())
            {
                if(!local.Transform(Transform.Translation(-anchor.X,-anchor.Y,-anchor.Z)))
                    throw new IOException("DXF原生Brep局部坐标变换失败");
                double tolerance=DxfDeclaredTolerance();
                var settings=new MeshingParameters{Tolerance=tolerance,RelativeTolerance=0,
                    MinimumEdgeLength=tolerance,SimplePlanes=true,DoublePrecision=true,
                    JaggedSeams=false,ClosedObjectPostProcess=true};
                var fragments=Mesh.CreateFromBrep(local,settings);
                if(fragments==null || fragments.Length==0)throw new IOException("DXF原生实体网格化失败");
                Mesh mesh=null;
                try
                {
                    // 即使在局部坐标中，也只合并完全相同的double XYZ，不以float舍入
                    // 或网格删面代替真实的薄片、相邻边和细小施工区间。
                    mesh=DxfExactMesh(fragments);
                    mesh.UnifyNormals();mesh.Normals.ComputeNormals();
                    if(!mesh.IsClosed)mesh.HealNakedEdges(tolerance);
                    if(mesh.SolidOrientation()<0)mesh.Flip(true,true,true);
                    double volume=DxfSolidVolume(mesh);
                    using(var original=VolumeMassProperties.Compute(local,true,false,false,false,1e-9,1e-9))
                    {
                        if(original==null || !DxfFinitePositive(original.Volume)
                            || Math.Abs(original.Volume-volume)>Math.Max(0.001,original.Volume*0.005))
                            throw new IOException("DXF交换网格体积偏差超限");
                    }
                    if(!mesh.Transform(Transform.Translation(anchor.X,anchor.Y,anchor.Z)) || !mesh.IsValid)
                        throw new IOException("DXF交换网格还原世界坐标失败");
                    return mesh;
                }
                catch {if(mesh!=null)mesh.Dispose();throw;}
                finally {foreach(var part in fragments)if(part!=null)part.Dispose();}
            }
        }

        double DxfDeclaredTolerance()
        {
            double tolerance=Geometry.Tolerance;
            var settings=LastSnapshot==null?null:LastSnapshot["settings"] as JObject;
            if(settings!=null)
                foreach(string key in new[]{"tolerance_m","linear_tolerance"})
                    if(settings[key]!=null)
                    {
                        double declared=(double)settings[key];
                        if(!DxfFinitePositive(declared))throw new IOException("DXF冻结长度容差无效");
                        tolerance=Math.Min(tolerance,declared);
                    }
            if(!DxfFinitePositive(tolerance))throw new IOException("DXF长度容差无效");
            return tolerance;
        }

        static Mesh DxfExactMesh(IEnumerable<Mesh> fragments)
        {
            var mesh=new Mesh();mesh.Vertices.UseDoublePrecisionVertices=true;
            var exact=new Dictionary<Tuple<double,double,double>,int>();
            try
            {
                foreach(var part in fragments)
                {
                    if(part==null)throw new IOException("DXF原生实体网格片段缺失");
                    var remap=new int[part.Vertices.Count];
                    for(int index=0;index<remap.Length;index++)
                    {
                        var point=part.Vertices.Point3dAt(index);
                        if(!point.IsValid)throw new IOException("DXF原生实体网格顶点无效");
                        var key=Tuple.Create(point.X,point.Y,point.Z);int mapped;
                        if(!exact.TryGetValue(key,out mapped))
                        {mapped=mesh.Vertices.Add(point);exact.Add(key,mapped);}
                        remap[index]=mapped;
                    }
                    foreach(var face in part.Faces)
                        if(face.IsQuad)mesh.Faces.AddFace(remap[face.A],remap[face.B],remap[face.C],remap[face.D]);
                        else mesh.Faces.AddFace(remap[face.A],remap[face.B],remap[face.C]);
                }
                return mesh;
            }
            catch {mesh.Dispose();throw;}
        }

        static bool DxfFinitePositive(double value)
        {return !Double.IsNaN(value) && !Double.IsInfinity(value) && value>0;}

        static double DxfSolidVolume(Mesh mesh)
        {
            bool oriented,boundary;
            if(!mesh.IsValid || !mesh.IsClosed || !mesh.IsManifold(true,out oriented,out boundary)
                || !oriented || boundary || mesh.SolidOrientation()<=0)
                throw new IOException("DXF交换网格没有保持有效闭合流形且朝外");
            using(var properties=VolumeMassProperties.Compute(mesh))
            {
                if(properties==null || !DxfFinitePositive(properties.Volume))
                    throw new IOException("DXF交换网格体积非正有限");
                return properties.Volume;
            }
        }

        public void Select(JObject data)
        {
            Document.Objects.UnselectAll();
            foreach(var obj in AllObjects())
                if(Owned(obj) && Published.Contains(obj.Id) && (obj.Attributes.GetUserString("qx_asset_id")== (string)data["asset_id"]
                    || ((string)obj.Attributes.GetUserString("qx_participants")??"").Contains("\""+(string)data["asset_id"]+"\""))
                    && (data["segment_id"]==null || obj.Attributes.GetUserString("qx_segment_id")== (string)data["segment_id"])) obj.Select(true);
            Document.Views.Redraw();
        }

        public void ShowStage(string role)
        {
            if(!new[]{"all","terrain","structure","cut","backfill","embankment"}.Contains(role)) throw new ArgumentException("未知施工阶段");
            Mutating=true;
            try {foreach(var obj in AllObjects())
                {
                    string tag=obj.Attributes.GetUserString("qx_role");
                    if(!Owned(obj) || !Published.Contains(obj.Id) || String.IsNullOrEmpty(tag)) continue;
                    if(role=="all" || tag==role) Document.Objects.Show(obj,true);else Document.Objects.Hide(obj,true);
                }
                Document.Views.Redraw();}
            finally {Mutating=false;}
        }

        public void Section(JObject data)
        {
            if(LastSnapshot==null) throw new InvalidOperationException("当前会话尚无可剖切快照，请先计算");
            double station=NativeGeometry.Number(data["station"],"剖切桩号");
            string assetId=(string)data["asset_id"];
            var asset=((JArray)LastSnapshot["assets"]).OfType<JObject>().FirstOrDefault(a=>(assetId==null || (string)a["asset_id"]==assetId)
                && station>=(double)a["station_start"] && station<=(double)a["station_end"]);
            if(asset==null) throw new ArgumentException("剖切桩号不在建筑物范围内");
            var sections=(JArray)asset["geometry_sections"];Plane plane=Plane.Unset;
            var engine=new CalculationEngine(Geometry.Tolerance);
            for(int n=0;n<sections.Count-1;n++)
            {
                double a=(double)sections[n]["station"],b=(double)sections[n+1]["station"];
                if(station>=a && station<=b) {plane=engine.InterpolatedPlane((JObject)sections[n],(JObject)sections[n+1],(station-a)/(b-a));break;}
            }
            if(!plane.IsValid) throw new InvalidOperationException("无法定位真实剖切平面");
            var areas=new JObject();var regions=new Dictionary<string,List<Brep>>();
            try
            {
                // 同一平面可同时命中相邻实体的端盖；先对同角色二维区域求并集，再统一量算和绘制。
                foreach(string role in new[]{"cut","backfill","embankment"})
                {
                    var selected=AllObjects().Where(o=>Owned(o) && o.Attributes.GetUserString("qx_role")==role && Published.Contains(o.Id)).ToList();
                    regions[role]=SectionRegionUnion(selected,plane);
                    areas[role]=regions[role].Sum(region=>SectionRegionArea(region));
                }
                Mutating=true;
                foreach(var old in Document.Objects.GetObjectList(ObjectType.Curve).ToArray()) if(Owned(old) && old.Attributes.GetUserString("qx_role")=="section") Document.Objects.Delete(old,true);
                foreach(var pair in regions)
                {
                    foreach(var region in pair.Value)
                    {
                        var edges=region.DuplicateNakedEdgeCurves(true,true);
                        Curve[] loops;
                        try {loops=Curve.JoinCurves(edges,Math.Min(Geometry.Tolerance,1e-7));}
                        finally {foreach(var edge in edges)edge.Dispose();}
                        try
                        {
                            foreach(var loop in loops)
                            {
                                if(!loop.IsClosed)throw new InvalidOperationException("真实剖切并集出现开口边界");
                                loop.Transform(Transform.PlaneToPlane(Plane.WorldXY,plane));
                                var attr=new ObjectAttributes {Name="真实剖切 "+station.ToString("F3")+" "+pair.Key};
                                Stamp(attr);attr.SetUserString("qx_role","section");attr.SetUserString("qx_section_stage",pair.Key);Document.Objects.AddCurve(loop,attr);
                            }
                        }
                        finally {foreach(var loop in loops)loop.Dispose();}
                    }
                }
                Document.Views.Redraw();
            }
            finally {Mutating=false;foreach(var group in regions.Values)foreach(var region in group)region.Dispose();}
            var result=new JObject();result["asset_id"]=asset["asset_id"];result["station"]=station;result["areas"]=areas;Event("section_created",result);
        }

        List<Brep> SectionRegionUnion(IEnumerable<RhinoObject> objects,Plane plane)
        {
            double tolerance=Math.Min(Geometry.Tolerance,1e-7);
            var parts=new List<Brep>();Brep[] united=null;
            try
            {
                foreach(var obj in objects)
                {
                    var loops=NativeGeometry.CutGeometry(obj.Geometry,plane,tolerance);
                    try
                    {
                        if(loops.Length==0)continue;
                        foreach(var loop in loops)
                        {
                            if(!loop.IsClosed && loop.PointAtStart.DistanceTo(loop.PointAtEnd)<=tolerance)loop.MakeClosed(tolerance);
                            if(!loop.IsClosed)throw new InvalidOperationException("真实剖切出现开口轮廓");
                            loop.Transform(Transform.PlaneToPlane(plane,Plane.WorldXY));
                            var bounds=loop.GetBoundingBox(true);
                            if(Math.Max(Math.Abs(bounds.Min.Z),Math.Abs(bounds.Max.Z))>Geometry.Tolerance)
                                throw new InvalidOperationException("真实剖切轮廓偏离剖切平面");
                            loop.Transform(Transform.PlanarProjection(Plane.WorldXY));
                        }
                        // 每个实体的外环、内环一起建面，保留孔洞；不同实体之间执行集合并集。
                        var made=Brep.CreatePlanarBreps(loops,tolerance);
                        if(made==null || made.Length==0)throw new InvalidOperationException("真实剖切原生平面区域构造失败");
                        parts.AddRange(made);
                        if(made.Any(region=>!region.IsValid))throw new InvalidOperationException("真实剖切原生平面区域无效");
                    }
                    finally {foreach(var loop in loops)loop.Dispose();}
                }
                if(parts.Count==0)return new List<Brep>();
                united=parts.Count==1 ? new[]{parts[0].DuplicateBrep()} : Brep.CreatePlanarUnion(parts,Plane.WorldXY,tolerance);
                if(united==null || united.Length==0 || united.Any(region=>!region.IsValid))
                    throw new InvalidOperationException("真实剖切原生平面区域并集失败");
                double sourceArea=parts.Sum(region=>SectionRegionArea(region)),unionArea=united.Sum(region=>SectionRegionArea(region));
                double areaTolerance=Math.Max(1e-8,sourceArea*1e-7);
                if(unionArea>sourceArea+areaTolerance || unionArea<parts.Max(region=>SectionRegionArea(region))-areaTolerance)
                    throw new InvalidOperationException("真实剖切并集面积不满足集合边界");
                var result=united.ToList();united=null;return result;
            }
            finally
            {
                foreach(var part in parts)part.Dispose();
                if(united!=null)foreach(var part in united)if(part!=null)part.Dispose();
            }
        }

        static double SectionRegionArea(Brep region)
        {
            using(var mass=AreaMassProperties.Compute(region))
            {
                if(mass==null || Double.IsNaN(mass.Area) || Double.IsInfinity(mass.Area) || mass.Area<0)
                    throw new InvalidOperationException("真实剖切原生区域面积量算失败");
                return mass.Area;
            }
        }

        void OnSelection(object sender,RhinoObjectSelectionEventArgs args)
        {
            if(args.Document!=Document || Mutating) return;
            var obj=args.RhinoObjects.FirstOrDefault(o=>Owned(o) && Published.Contains(o.Id) && !String.IsNullOrEmpty(o.Attributes.GetUserString("qx_asset_id")));
            if(obj==null) return;
            var data=new JObject();data["asset_id"]=obj.Attributes.GetUserString("qx_asset_id");data["segment_id"]=obj.Attributes.GetUserString("qx_segment_id");Event("selection_changed",data);
        }
        void OnDeleted(object sender,RhinoObjectEventArgs args)
        {if(!Stopped && !Mutating && !Document.IsClosing && args.TheObject!=null && args.TheObject.Document==Document && Published.Contains(args.ObjectId)) Event("model_modified",new JObject());}
        void OnReplaced(object sender,RhinoReplaceObjectEventArgs args)
        {if(!Stopped && !Mutating && !Document.IsClosing && args.Document==Document && Owned(args.OldRhinoObject) && Published.Contains(args.OldRhinoObject.Id)) Event("model_modified",new JObject());}
        void OnTransform(object sender,RhinoTransformObjectsEventArgs args)
        {if(!Stopped && !Mutating && !Document.IsClosing && args.Objects.Any(o=>o.Document==Document && Published.Contains(o.Id)))Event("model_modified",new JObject());}
        void OnClose(object sender,DocumentEventArgs args)
        {if(args.Document==Document)Dispose("document_closed");}
        public void Dispose()
        {if(!Stopped)Dispose(!Document.IsAvailable || Document.IsClosing ? "document_closed" : "disconnect");}
        void Dispose(string reason)
        {
            if(Stopped)return;
            Stopped=true;Cancelled=true;
            Geometry.ClearTerrainQueryIndex();
            // 关闭原因随释放会话一并传输，避免异步关闭事件晚于新文档的连接。
            try{Request("/v1/disconnect",new JObject(new JProperty("reason",reason),new JProperty("document_id",DocumentId)),1000);}catch(Exception){}
            RhinoDoc.SelectObjects-=OnSelection;RhinoDoc.DeleteRhinoObject-=OnDeleted;RhinoDoc.ReplaceRhinoObject-=OnReplaced;RhinoDoc.CloseDocument-=OnClose;
            RhinoDoc.BeforeTransformObjects-=OnTransform;
        }
    }
}
