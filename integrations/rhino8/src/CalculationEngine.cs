// 全线施工集合运算与实际剖切复核，结果先写独立成果文件等待主程序发布。
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using Rhino;
using Rhino.Geometry;
using Rhino.Geometry.Intersect;
using Rhino.DocObjects;
using Rhino.FileIO;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace QxEarthwork.Rhino8
{
    public sealed class CalculationEngine
    {
        public readonly NativeGeometry Geometry;
        public Action<string,double> Progress;
        public Func<bool> IsCancelled;
        int DegenerateSectionLoops;
        int ExactSectionFallbacks;
        public CalculationEngine(double tolerance) {Geometry=new NativeGeometry(tolerance);}
        void CheckCancel() {if(IsCancelled!=null && IsCancelled()) throw new OperationCanceledException("用户取消计算");}

        public static string HashFile(string path)
        {
            using(var input=File.OpenRead(path)) using(var hash=SHA256.Create())
                return BitConverter.ToString(hash.ComputeHash(input)).Replace("-","").ToLowerInvariant();
        }

        public static string HashText(string text)
        {
            using(var hash=SHA256.Create())
                return BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(text))).Replace("-","").ToLowerInvariant();
        }

        public static void WriteJson(string path,JObject data)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(path)));
            string temporary=path+".tmp-"+Guid.NewGuid().ToString("N");
            File.WriteAllText(temporary,data.ToString(Formatting.Indented),new UTF8Encoding(false));
            if(File.Exists(path)) File.Replace(temporary,path,null); else File.Move(temporary,path);
        }

        sealed class SectionSpan
        {
            public JObject Asset;
            public JArray Sections;
            public List<Mesh> Domain;
            public string Id;
        }

        sealed class Cell
        {
            public List<Mesh> Domain;
            public List<SectionSpan> Members;
        }

        sealed class ReuseUnsafeException : InvalidOperationException
        {
            public ReuseUnsafeException(string message) : base(message) {}
        }

        public JObject Calculate(JObject snapshot,string resourceRoot,string resultDir,string documentId)
        {
            // 单位在全量与局部复用分支之前验证，不能把非米输入静默标为米。
            var coordinateReference=snapshot==null ? null : snapshot["coordinate_reference"] as JObject;
            if(coordinateReference==null)
                throw new ArgumentException("UNSUPPORTED_UNITS：coordinate_reference 必须为含 units='m' 的对象");
            var units=coordinateReference["units"];
            if(units==null)
                throw new ArgumentException("UNSUPPORTED_UNITS：缺少单位；必须明确指定米制单位 'm'");
            if(units.Type!=JTokenType.String)
                throw new ArgumentException("UNSUPPORTED_UNITS：单位必须为字符串 'm'");
            if(!String.Equals((string)units,"m",StringComparison.Ordinal))
                throw new ArgumentException("UNSUPPORTED_UNITS：仅接受米制单位 'm'，当前不提供单位换算");
            var watch=Stopwatch.StartNew();
            // 运行文件身份来自当前实际程序集，输入快照不能自行声明内核版本。
            string engineHash=HashFile(typeof(CalculationEngine).Assembly.Location);
            var plan=snapshot["incremental_plan"] as JObject;
            JObject result;
            if(plan!=null && (string)plan["mode"]=="incremental")
            {
                try {result=CalculateIncremental(snapshot,resourceRoot,resultDir,documentId,engineHash);}
                catch(ReuseUnsafeException error)
                {
                    if(Progress!=null)Progress("局部复用条件不满足，改为全量计算："+error.Message,0);
                    result=CalculateFull(snapshot,resourceRoot,resultDir,documentId);
                    result["recompute"]=new JObject(new JProperty("mode","full"),new JProperty("reason",error.Message));
                }
            }
            else
            {
                result=CalculateFull(snapshot,resourceRoot,resultDir,documentId);
                result["recompute"]=new JObject(new JProperty("mode","full"),new JProperty("reason",plan==null ? "未提供局部复用计划" : (string)plan["reason"]));
            }
            result["engine_sha256"]=engineHash;
            if(snapshot["reuse_context"]!=null)result["reuse_context"]=snapshot["reuse_context"].DeepClone();
            result["test_only"]=(bool?)snapshot["test_only"]==true || (bool?)snapshot["settings"]["test_only"]==true
                || ((JArray)snapshot["assets"]).Any(a=>(bool?)a["test_only"]==true || (bool?)a["is_test"]==true);
            if((bool?)snapshot["settings"]["emit_geometry_manifest"]==true)
            {
                var records=new JArray();
                // 验收清单重新读取已落盘 3DM，核对真正交付的对象，而非临时内存对象。
                using(var saved=File3dm.Read((string)result["model_path"]))
                {
                    if(saved==null)throw new IOException("成果落盘后无法读取");
                    foreach(var obj in saved.Objects)
                        records.Add(new JObject(new JProperty("object_id",obj.Id.ToString()),new JProperty("role",obj.Attributes.GetUserString("qx_role")),
                            new JProperty("asset_id",obj.Attributes.GetUserString("qx_asset_id")),new JProperty("segment_id",obj.Attributes.GetUserString("qx_segment_id")),
                            new JProperty("participants",obj.Attributes.GetUserString("qx_participants")),new JProperty("geometry_crc",obj.Geometry.DataCRC(0).ToString()),
                            new JProperty("input_hash",obj.Attributes.GetUserString("qx_input_hash")),new JProperty("result_id",obj.Attributes.GetUserString("qx_result_id")),
                            new JProperty("reused_from_object",obj.Attributes.GetUserString("qx_reused_from_object"))));
                }
                result["geometry_manifest"]=records;
            }
            result["performance"]["total_seconds"]=watch.Elapsed.TotalSeconds;
            WriteJson(Path.Combine(resultDir,"result-"+(string)result["result_id"]+".json"),result);
            return result;
        }

        static HashSet<string> StringSet(JToken values)
        {return new HashSet<string>(((JArray)(values??new JArray())).Select(v=>(string)v),StringComparer.Ordinal);}

        static bool BoxesOverlap(JToken first,JToken second,double tolerance)
        {
            if(!(first is JArray) || !(second is JArray) || first.Count()!=6 || second.Count()!=6)
                throw new ReuseUnsafeException("复用施工域包围范围缺失");
            for(int axis=0;axis<3;axis++)
                if(Math.Min((double)first[axis+3],(double)second[axis+3])-Math.Max((double)first[axis],(double)second[axis])<=tolerance)return false;
            return true;
        }

        static JArray BoxJson(BoundingBox box)
        {return new JArray(box.Min.X,box.Min.Y,box.Min.Z,box.Max.X,box.Max.Y,box.Max.Z);}

        double StoredSolidVolume(GeometryBase geometry)
        {
            if(geometry==null || !geometry.IsValid)throw new ReuseUnsafeException("旧实体几何无效");
            using(var local=geometry.Duplicate())
            {
                var center=local.GetBoundingBox(true).Center;local.Transform(Transform.Translation(-center.X,-center.Y,-center.Z));
                var brep=local as Brep;var mesh=local as Mesh;
                if(brep!=null)
                {
                    if(!brep.IsSolid)throw new ReuseUnsafeException("旧 Brep 不是闭合实体");
                    using(var mass=VolumeMassProperties.Compute(brep))
                    {if(mass==null)throw new ReuseUnsafeException("旧实体体积不可读取");return Math.Abs(mass.Volume);}
                }
                if(mesh!=null)
                {
                    if(!mesh.IsClosed)throw new ReuseUnsafeException("旧网格不是闭合实体");
                    using(var mass=VolumeMassProperties.Compute(mesh))
                    {if(mass==null)throw new ReuseUnsafeException("旧实体体积不可读取");return Math.Abs(mass.Volume);}
                }
                throw new ReuseUnsafeException("旧计量对象不是可复用的实体");
            }
        }

        JObject CalculateIncremental(JObject snapshot,string resourceRoot,string resultDir,string documentId,string engineHash)
        {
            var plan=(JObject)snapshot["incremental_plan"];var context=snapshot["reuse_context"] as JObject;
            if(context==null || (string)context["version"]!="asset-domain-v1")throw new ReuseUnsafeException("复用上下文版本无效");
            if((string)plan["previous_engine_sha256"]!=engineHash)throw new ReuseUnsafeException("原生运行文件已改变");
            JObject previous;string oldModelPath;
            try
            {
                string previousPath=SafeResource(resourceRoot,(string)plan["previous_result_path"]);
                if(HashFile(previousPath)!=(string)plan["previous_result_sha256"])throw new ReuseUnsafeException("旧成果记录摘要不符");
                previous=JObject.Parse(File.ReadAllText(previousPath,Encoding.UTF8));
                oldModelPath=SafeResource(resourceRoot,(string)previous["model_path"]);
                if(HashFile(oldModelPath)!=(string)previous["model_sha256"])throw new ReuseUnsafeException("旧实体文件摘要不符");
            }
            catch(ReuseUnsafeException) {throw;}
            catch(Exception error) {throw new ReuseUnsafeException("旧成果资源不可复用："+error.Message);}
            if((string)previous["engine_sha256"]!=engineHash || (string)previous["result_id"]!=(string)plan["previous_result_id"]
                || (string)previous["input_hash"]!=(string)plan["previous_input_hash"]
                || (string)previous["geometry_hash"]!=(string)plan["previous_geometry_hash"]
                || (string)previous["model_sha256"]!=(string)plan["previous_geometry_hash"]
                || (string)previous["document_id"]!=documentId || (string)previous["units"]!="m")
                throw new ReuseUnsafeException("旧结果身份、文档或单位已改变");
            if(!(previous["validation"] is JObject) || !(previous["rows"] is JArray))throw new ReuseUnsafeException("旧结果校验或明细缺失");
            foreach(string key in new[]{"closed_solids","nonnegative_volumes","topology_valid","section_check_passed","overlap_resolved"})
                if((bool?)previous["validation"][key]!=true)throw new ReuseUnsafeException("旧结果校验不完整");
            var oldContext=previous["reuse_context"] as JObject;
            if(oldContext==null || (string)oldContext["context_hash"]!=(string)context["context_hash"])
                throw new ReuseUnsafeException("旧地形、坐标或全局参数身份不一致");
            var retained=StringSet(plan["reused_asset_ids"]);var affected=StringSet(plan["affected_asset_ids"]);
            var previousAffected=StringSet(plan["previous_affected_asset_ids"]);
            var currentIds=new HashSet<string>(((JArray)snapshot["assets"]).Where(a=>(bool?)a["enabled"]!=false).Select(a=>(string)a["asset_id"]));
            if(retained.Count==0 || retained.Overlaps(affected) || !currentIds.SetEquals(retained.Concat(affected)))
                throw new ReuseUnsafeException("局部资产范围缺失或重复");
            foreach(string asset in retained)
            {
                if(context["asset_hashes"][asset]==null || !JToken.DeepEquals(context["asset_hashes"][asset],oldContext["asset_hashes"][asset]))
                    throw new ReuseUnsafeException("复用资产的冻结输入已经改变："+asset);
                // 原生端另作保守空间检查，不能只相信 Python 传入的相交计划。
                foreach(string changed in affected)
                    if(BoxesOverlap(context["asset_domains"][asset]["bounds"],context["asset_domains"][changed]["bounds"],0))
                        throw new ReuseUnsafeException("局部边界存在未排除的空间交叠");
                foreach(string changed in previousAffected)
                    if(BoxesOverlap(context["asset_domains"][asset]["bounds"],oldContext["asset_domains"][changed]["bounds"],0))
                        throw new ReuseUnsafeException("旧施工范围与复用域仍有交叠");
            }
            var keptRows=new JArray();var keptGeometry=new HashSet<Guid>();
            double absoluteTolerance=(double?)snapshot["settings"]["volume_absolute_tolerance"]??0.001;
            using(var oldModel=File3dm.Read(oldModelPath))
            {
                if(oldModel==null || oldModel.Settings.ModelUnitSystem!=UnitSystem.Meters)throw new ReuseUnsafeException("旧三维文件无效或非米制");
                var oldObjects=oldModel.Objects.ToDictionary(o=>o.Id);
                foreach(JObject row in (JArray)previous["rows"])
                {
                    var participants=StringSet(row["participants"]);
                    if(!participants.Overlaps(retained))continue;
                    if(!participants.IsSubsetOf(retained) || (string)row["validation_status"]!="PASS")
                        throw new ReuseUnsafeException("公共单元不能跨越局部复用边界");
                    var volumes=new Dictionary<string,double>{{"cut",0},{"backfill",0},{"embankment",0}};
                    foreach(string idText in ((JArray)row["geometry_ids"]).Select(v=>(string)v))
                    {
                        CheckCancel();Guid id;File3dmObject obj;
                        if(!Guid.TryParse(idText,out id) || !oldObjects.TryGetValue(id,out obj) || !keptGeometry.Add(id))
                            throw new ReuseUnsafeException("旧单元实体身份缺失或重复");
                        var attr=obj.Attributes;string role=attr.GetUserString("qx_role");
                        if(!volumes.ContainsKey(role) || attr.GetUserString("qx_segment_id")!=(string)row["segment_id"]
                            || attr.GetUserString("qx_input_hash")!=(string)previous["input_hash"]
                            || attr.GetUserString("qx_result_id")!=(string)previous["result_id"]
                            || attr.GetUserString("owner_plugin")!="QxEarthwork.Rhino8"
                            || attr.GetUserString("project_id")!=(string)snapshot["project_id"]
                            || attr.GetUserString("geometry_hash")!=obj.Geometry.DataCRC(0).ToString())
                            throw new ReuseUnsafeException("旧实体属性或几何指纹不符");
                        if(!StringSet(JArray.Parse(attr.GetUserString("qx_participants")??"[]")).SetEquals(participants))
                            throw new ReuseUnsafeException("旧实体归属与量表不同");
                        volumes[role]+=StoredSolidVolume(obj.Geometry);
                    }
                    foreach(var volume in volumes)
                        if(Math.Abs(volume.Value-(double)row[volume.Key+"_volume"])>Math.Max(absoluteTolerance,Math.Abs(volume.Value)*1e-7))
                            throw new ReuseUnsafeException("旧实体体积与冻结量表不符");
                    keptRows.Add(row.DeepClone());
                }
                foreach(var obj in oldModel.Objects)
                {
                    string role=obj.Attributes.GetUserString("qx_role");
                    if(role=="terrain")continue;
                    var participants=StringSet(JArray.Parse(obj.Attributes.GetUserString("qx_participants")??"[]"));
                    if(participants.Overlaps(retained))
                    {
                        if(!participants.IsSubsetOf(retained))throw new ReuseUnsafeException("旧对象跨越局部复用边界");
                        if(role!="structure" && !keptGeometry.Contains(obj.Id))throw new ReuseUnsafeException("旧计量对象未完整对应量表");
                        foreach(string changed in affected)
                            if(BoxesOverlap(BoxJson(obj.Geometry.GetBoundingBox(true)),context["asset_domains"][changed]["bounds"],0))
                                throw new ReuseUnsafeException("旧复用实体与新的施工范围交叠");
                    }
                    if(participants.Overlaps(previousAffected))
                        foreach(string asset in retained)
                            if(BoxesOverlap(BoxJson(obj.Geometry.GetBoundingBox(true)),context["asset_domains"][asset]["bounds"],0))
                                throw new ReuseUnsafeException("旧受影响实体曾参与复用范围的施工状态");
                }
                JObject computed;File3dm newModel=null;
                if(affected.Count>0)
                {
                    var partial=(JObject)snapshot.DeepClone();partial.Remove("incremental_plan");
                    partial["assets"]=new JArray(((JArray)snapshot["assets"]).Where(a=>affected.Contains((string)a["asset_id"])).Select(a=>a.DeepClone()));
                    if(Progress!=null)Progress("重算相交及衔接影响范围，共 "+affected.Count+" 个施工区段",0);
                    computed=CalculateFull(partial,resourceRoot,Path.Combine(resultDir,"recalculated"),documentId);
                    if((bool?)computed["validation"]["section_check_passed"]!=true)throw new InvalidOperationException("局部重算断面复核失败");
                    newModel=File3dm.Read((string)computed["model_path"]);
                    if(newModel==null)throw new IOException("局部重算模型无法读取");
                    foreach(var obj in newModel.Objects)
                    {
                        if(obj.Attributes.GetUserString("qx_role")=="terrain")continue;
                        foreach(string asset in retained)
                            if(BoxesOverlap(BoxJson(obj.Geometry.GetBoundingBox(true)),context["asset_domains"][asset]["bounds"],0))
                                throw new ReuseUnsafeException("新实体超出已证明分离的复用边界");
                    }
                }
                else
                {
                    computed=new JObject(new JProperty("result_id",Guid.NewGuid().ToString("N")),new JProperty("rows",new JArray()),
                        new JProperty("validation",previous["validation"].DeepClone()),new JProperty("performance",new JObject()));
                }
                using(newModel)
                using(var merged=new File3dm())
                {
                    merged.Settings.ModelUnitSystem=UnitSystem.Meters;
                    string resultId=(string)computed["result_id"];var remapped=new Dictionary<Guid,Guid>();
                    Action<File3dmObject,bool> copy=delegate(File3dmObject obj,bool reuse)
                    {
                        var attr=obj.Attributes.Duplicate();attr.ObjectId=Guid.NewGuid();
                        attr.SetUserString("owner_plugin","QxEarthwork.Rhino8");attr.SetUserString("project_id",(string)snapshot["project_id"]);
                        attr.SetUserString("qx_result_id",resultId);attr.SetUserString("qx_input_hash",(string)snapshot["input_hash"]);
                        attr.SetUserString("snapshot_id",(string)snapshot["snapshot_id"]);attr.SetUserString("geometry_hash",obj.Geometry.DataCRC(0).ToString());
                        if(reuse){attr.SetUserString("qx_reused_from_result",(string)previous["result_id"]);attr.SetUserString("qx_reused_from_object",obj.Id.ToString());}
                        Guid id=merged.Objects.Add(obj.Geometry,attr);if(id==Guid.Empty)throw new IOException("局部成果合并对象失败");
                        remapped.Add(obj.Id,id);
                    };
                    if(newModel!=null)foreach(var obj in newModel.Objects)copy(obj,false);
                    foreach(var obj in oldModel.Objects)
                    {
                        string role=obj.Attributes.GetUserString("qx_role"),owner=obj.Attributes.GetUserString("qx_asset_id");
                        if(keptGeometry.Contains(obj.Id) || (role=="structure" && retained.Contains(owner)) || (newModel==null && role=="terrain"))
                        {
                            if(obj.Attributes.GetUserString("qx_input_hash")!=(string)previous["input_hash"]
                                || obj.Attributes.GetUserString("qx_result_id")!=(string)previous["result_id"]
                                || obj.Attributes.GetUserString("owner_plugin")!="QxEarthwork.Rhino8"
                                || obj.Attributes.GetUserString("project_id")!=(string)snapshot["project_id"]
                                || obj.Attributes.GetUserString("geometry_hash")!=obj.Geometry.DataCRC(0).ToString())
                                throw new ReuseUnsafeException("旧对象身份或几何指纹不符");
                            if(role=="structure")StoredSolidVolume(obj.Geometry);
                            copy(obj,true);
                        }
                    }
                    var rows=(JArray)computed["rows"].DeepClone();foreach(var row in keptRows)rows.Add(row.DeepClone());
                    foreach(JObject row in rows)
                    {
                        var ids=new JArray();foreach(string oldId in ((JArray)row["geometry_ids"]).Select(v=>(string)v))
                        {Guid mapped;if(!remapped.TryGetValue(Guid.Parse(oldId),out mapped))throw new ReuseUnsafeException("合并后实体映射不完整");ids.Add(mapped.ToString());}
                        row["geometry_ids"]=ids;
                    }
                    if(rows.Select(r=>(string)r["segment_id"]).Distinct().Count()!=rows.Count)
                        throw new ReuseUnsafeException("合并后出现重复公共单元");
                    var totals=new JObject();foreach(string key in new[]{"cut_volume","backfill_volume","embankment_volume","fill_volume"})totals[key]=rows.Sum(r=>(double)r[key]);
                    Directory.CreateDirectory(resultDir);string modelPath=Path.Combine(resultDir,"earthwork-"+resultId+".3dm");
                    if(!merged.Write(modelPath,8))throw new IOException("完整局部成果模型保存失败");
                    string modelHash=HashFile(modelPath);
                    computed["input_hash"]=snapshot["input_hash"].DeepClone();computed["document_id"]=documentId;computed["model_path"]=modelPath;
                    computed["geometry_hash"]=modelHash;computed["model_sha256"]=modelHash;computed["created_at"]=DateTime.UtcNow.ToString("o");
                    computed["rows"]=rows;computed["totals"]=totals;computed["processed_asset_ids"]=new JArray(currentIds.OrderBy(s=>s));computed["units"]="m";
                    computed["performance"]["asset_count"]=currentIds.Count;computed["performance"]["cell_count"]=rows.Count;
                    computed["validation"]["reused_geometry_verified"]=true;
                    computed["recompute"]=new JObject(new JProperty("mode","incremental"),new JProperty("reason",plan["reason"]),
                        new JProperty("affected_asset_ids",new JArray(affected.OrderBy(s=>s))),new JProperty("reused_asset_ids",new JArray(retained.OrderBy(s=>s))),
                        new JProperty("reused_cell_count",keptRows.Count),new JProperty("previous_result_id",previous["result_id"]));
                    return computed;
                }
            }
        }

        JObject CalculateFull(JObject snapshot,string resourceRoot,string resultDir,string documentId)
        {
            if((string)snapshot["schema_version"]!="1.0") throw new ArgumentException("未知快照版本");
            var watch=Stopwatch.StartNew();
            snapshot=(JObject)snapshot.DeepClone();
            var settings=(JObject)snapshot["settings"];
            double baseZ=NativeGeometry.Number(settings["base_z"],"共同底高程");
            var terrainDescription=(JObject)snapshot["terrain"];
            JObject terrainJson;
            if(terrainDescription["vertices"]!=null) terrainJson=terrainDescription;
            else
            {
                string path=SafeResource(resourceRoot,(string)terrainDescription["mesh_path"]);
                terrainJson=JObject.Parse(File.ReadAllText(path,Encoding.UTF8));
            }
            Mesh terrain=Geometry.ReadMesh(terrainJson);
            // 所有集合运算在局部坐标中完成，计算结果写入成果前统一恢复大地坐标。
            var bounds=terrain.GetBoundingBox(true);
            var anchor=new Point3d(bounds.Center.X,bounds.Center.Y,bounds.Min.Z);
            var toLocal=Transform.Translation(-anchor.X,-anchor.Y,-anchor.Z);
            var toWorld=Transform.Translation(anchor.X,anchor.Y,anchor.Z);
            terrain.Transform(toLocal);baseZ-=anchor.Z;
            foreach(JObject item in (JArray)snapshot["assets"])
            {
                foreach(JObject section in (JArray)(item["geometry_sections"]??new JArray()))
                {
                    var point=NativeGeometry.Point(section["origin"]);point.Transform(toLocal);section["origin"]=NativeGeometry.PointJson(point);
                    foreach(string role in new[]{"domain","excavation","target","permanent","measured","open_air"})
                        foreach(JArray ring in (JArray)(section[role]??new JArray()))foreach(JArray p in ring)p[1]=(double)p[1]-anchor.Z;
                }
                foreach(JArray rail in (JArray)(item["pipe_axes"]??new JArray()))for(int p=0;p<rail.Count;p++)
                {var point=NativeGeometry.Point(rail[p]);point.Transform(toLocal);rail[p]=NativeGeometry.PointJson(point);}
            }
            double terrainSeconds=watch.Elapsed.TotalSeconds;
            var allE=new List<Mesh>(); var allP=new List<Mesh>(); var allM=new List<Mesh>();
            var domains=new List<Mesh>(); var targetAdd=new List<Mesh>(); var restoreDomains=new List<Mesh>();
            var spans=new List<SectionSpan>();
            var processed=new JArray();var structures=new Dictionary<string,List<Mesh>>();var assetDomains=new Dictionary<string,List<Mesh>>();
            var assets=(JArray)snapshot["assets"];
            int enabledCount=assets.OfType<JObject>().Count(asset=>asset["enabled"]==null || (bool)asset["enabled"]);
            int index=0;
            foreach(JObject asset in assets)
            {
                if(asset["enabled"]!=null && !(bool)asset["enabled"]) continue;
                processed.Add(asset["asset_id"].DeepClone());
                CheckCancel();
                if(Progress!=null) Progress("原生施工实体："+(string)asset["name"],0.25*index/Math.Max(1,enabledCount));
                var sections=(JArray)asset["geometry_sections"];
                if(sections==null || sections.Count<2) throw new ArgumentException("建筑物缺少施工断面 "+(string)asset["asset_id"]);
                var domain=Geometry.LoftRegions(sections,"domain"); domains.AddRange(domain);
                assetDomains[(string)asset["asset_id"]]=domain;
                allE.AddRange(Geometry.LoftRegions(sections,"excavation"));
                string permanentMode=(string)(asset["permanent_mode"]??asset["construction"]["permanent_mode"]);
                var assetPermanent=permanentMode=="native_pipe" ? Geometry.PipeSolids(asset,resourceRoot,toLocal) : Geometry.LoftRegions(sections,"permanent");
                allP.AddRange(assetPermanent);structures.Add((string)asset["asset_id"],assetPermanent);
                if(sections[0]["open_air"]!=null)allP.AddRange(Geometry.LoftRegions(sections,"open_air"));
                allM.AddRange(Geometry.LoftRegions(sections,"measured"));
                string targetMode=(string)(asset["target_mode"]??asset["construction"]["target_mode"]);
                if(targetMode=="restore_terrain" || targetMode=="union_terrain") restoreDomains.AddRange(domain);
                if(targetMode=="finished_profile" || targetMode=="union_terrain") targetAdd.AddRange(Geometry.LoftRegions(sections,"target"));
                if(targetMode!="restore_terrain" && targetMode!="finished_profile" && targetMode!="union_terrain")
                    throw new ArgumentException("未知最终土体模式："+targetMode);
                for(int n=0;n<sections.Count-1;n++)
                {
                    var pair=new JArray(sections[n].DeepClone(),sections[n+1].DeepClone());
                    spans.Add(new SectionSpan {Asset=asset,Sections=pair,Domain=Geometry.LoftRegions(pair,"domain"),
                        Id=(string)asset["asset_id"]+":"+n});
                }
                index++;
            }
            if(processed.Count==0) throw new ArgumentException("没有启用的建筑物");
            CheckCancel();
            if(Progress!=null)Progress("合并施工范围",0.24);
            var domainUnion=Geometry.Union(domains);
            if(Progress!=null)Progress("建立地形有效范围",0.26);
            var coverage=Geometry.TerrainCoverage(terrain,baseZ-1,(double)settings["clip_top_z"]-anchor.Z+1);
            if(Progress!=null)Progress("核对施工范围的地形覆盖",0.28);
            if(Geometry.Volume(Geometry.Difference(domainUnion,coverage))>Math.Max(1e-7,Geometry.Tolerance*Geometry.Tolerance*Geometry.Tolerance))
                throw new InvalidOperationException("TERRAIN_MISSING：施工范围超出地形有效边界或跨越孔洞");
            if(Progress!=null)Progress("原状土裁剪",0.30);
            var original=Geometry.ClipTerrainSolids(terrain,spans.SelectMany(s=>s.Domain).ToList(),baseZ);
            if(Progress!=null)Progress("开挖及保留土体",0.35);
            var excavation=Geometry.Intersect(original,Geometry.Union(allE));
            if(Progress!=null)Progress("原地形与施工槽交集已完成",0.37);
            if(Progress!=null)Progress("最终土体",0.4);
            var restored=Geometry.Union(restoreDomains);
            bool allRestored=Geometry.Volume(Geometry.Difference(domainUnion,restored))<=1e-8;
            // 全域恢复原地面时，目标土体包含原状土；用已验证的包含关系免去大型重复布尔。
            var target=allRestored ? new List<Mesh>() : Geometry.Union(targetAdd.Concat(Geometry.Intersect(original,restored)));
            // 结构与单独计量体相切时分别作差，避免相切并集生成退化接触面。
            // 逐一扣除与扣除并集等价，重叠只扣一次；保留原生构造体可避免巨大相切并集。
            var material=allM;var permanent=allP;
            if(Progress!=null)Progress("单独计量材料扣除",0.43);
            if(Progress!=null)Progress("应挖未挖检查",0.45);
            double volumeTolerance=settings["volume_tolerance"]==null ? 1e-5 : (double)settings["volume_tolerance"];
            double illegalRetained=(allRestored ? 0 : Geometry.Volume(Geometry.Difference(original,Geometry.Union(allE.Concat(target)))))
                +Geometry.Volume(Geometry.Intersect(original,Geometry.Difference(permanent,allE)))
                +Geometry.Volume(Geometry.Intersect(original,Geometry.Difference(material,allE)));
            if(illegalRetained>((double?)settings["volume_absolute_tolerance"]??0.001))
                throw new InvalidOperationException("仍有应挖未挖土体，请检查结构外包、开挖槽与最终土体");
            if(Progress!=null)Progress("回填及填筑分项",0.5);
            // 开挖体属于原状土，回填与新增填筑可直接按原状土边界分离。
            // 此恒等变换避免再次以复杂保留土体作差，计量定义不变。
            var refillEnvelope=Geometry.Difference(Geometry.Difference(Geometry.Union(allE),material),permanent);
            var refill=Geometry.Intersect(original,refillEnvelope);
            var backfill=allRestored ? refill : Geometry.Intersect(target,refill);
            if(Progress!=null)Progress("回填实体已完成",0.52);
            // 用同一真实 TIN 向上封闭的空间分离新增填筑，避免相邻原状土的共面差集退化。
            // 与最终土体减原状土严格等价；地形面、边界和孔洞均来自同一裁切网格。
            var above=targetAdd.Count==0 ? new List<Mesh>() : Geometry.ClipTerrainSolids(terrain,spans.SelectMany(s=>s.Domain).ToList(),(double)settings["clip_top_z"]-anchor.Z+1);
            var embankmentEnvelope=Geometry.Difference(Geometry.Difference(Geometry.Union(targetAdd),material),permanent);
            var embankment=Geometry.Intersect(above,embankmentEnvelope);
            if(Progress!=null)Progress("填筑实体已完成",0.55);
            var fill=backfill.Concat(embankment).ToList();
            var draft=new JObject(new JProperty("status","UNVERIFIED"),new JProperty("input_hash",snapshot["input_hash"]),
                new JProperty("cut_volume",Geometry.Volume(excavation)),new JProperty("backfill_volume",Geometry.Volume(backfill)),
                new JProperty("embankment_volume",Geometry.Volume(embankment)),new JProperty("fill_volume",Geometry.Volume(fill)));
            WriteJson(Path.Combine(resultDir,"draft_geometry_totals.json"),draft);
            if(!String.IsNullOrEmpty(System.Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS")))
            {
                var records=new JArray();
                foreach(var pair in assetDomains)
                {
                    var record=new JObject(new JProperty("asset_id",pair.Key),
                        new JProperty("cut_volume",Geometry.Volume(Geometry.Intersect(excavation,pair.Value))),
                        new JProperty("backfill_volume",Geometry.Volume(Geometry.Intersect(backfill,pair.Value))),
                        new JProperty("embankment_volume",Geometry.Volume(Geometry.Intersect(embankment,pair.Value))),
                        new JProperty("structure_volume",Geometry.Volume(structures[pair.Key])),
                        new JProperty("structure_in_original",Geometry.Volume(Geometry.Intersect(original,structures[pair.Key]))));
                    records.Add(record);
                }
                draft["assets"]=records;WriteJson(Path.Combine(resultDir,"draft_geometry_totals.json"),draft);
            }
            double geometrySeconds=watch.Elapsed.TotalSeconds-terrainSeconds;
            CheckCancel();
            // 计算域按参与区段切成独有/公共单元，禁止逐资产重叠量累计。
            var cells=new List<Cell>();
            foreach(var span in spans)
            {
                var remaining=span.Domain;
                var updated=new List<Cell>();
                foreach(var cell in cells)
                {
                    var common=Geometry.Intersect(cell.Domain,span.Domain);
                    if(Geometry.Volume(common)<=volumeTolerance) {updated.Add(cell);continue;}
                    var unique=Geometry.Difference(cell.Domain,span.Domain);
                    if(Geometry.Volume(unique)>volumeTolerance) updated.Add(new Cell {Domain=unique,Members=cell.Members});
                    var members=new List<SectionSpan>(cell.Members); members.Add(span);
                    updated.Add(new Cell {Domain=common,Members=members});
                    remaining=Geometry.Difference(remaining,cell.Domain);
                }
                if(Geometry.Volume(remaining)>volumeTolerance) updated.Add(new Cell {Domain=remaining,Members=new List<SectionSpan>{span}});
                cells=updated;
                if(cells.Count>2000) throw new InvalidOperationException("公共计算单元超过上限，请缩小任务范围");
                CheckCancel();
            }
            string resultId=Guid.NewGuid().ToString("N");
            var rows=new JArray(); var stages=new Dictionary<string,List<Mesh>> {
                {"cut",excavation},{"backfill",backfill},{"embankment",embankment}};
            var model=new File3dm(); model.Settings.ModelUnitSystem=UnitSystem.Meters;
            var terrainAttr=new ObjectAttributes {Name="原地形"}; terrainAttr.SetUserString("qx_role","terrain");
            using(var world=terrain.DuplicateMesh()){world.Transform(toWorld);model.Objects.AddMesh(world,terrainAttr);}
            foreach(var assetStructures in structures)
            foreach(var structure in assetStructures.Value)
            {
                var attr=new ObjectAttributes {Name="结构完整外包（含空腔占位）"}; attr.SetUserString("qx_role","structure");
                attr.SetUserString("qx_asset_id",assetStructures.Key);attr.SetUserString("qx_participants",new JArray(assetStructures.Key).ToString(Formatting.None));
                attr.ObjectColor=System.Drawing.Color.Gray; attr.ColorSource=ObjectColorSource.ColorFromObject;
                using(var world=Geometry.MeasurementGeometry(structure)){world.Transform(toWorld);model.Objects.Add(world,attr);}
            }
            double maxRelative=(double?)settings["section_relative_tolerance"]??0.005;
            double absoluteTolerance=(double?)settings["volume_absolute_tolerance"]??0.001;
            bool sectionPassed=true;
            int cellIndex=0;
            foreach(var cell in cells)
            {
                CheckCancel();
                if(Progress!=null)Progress("分段实体与独立剖切复核 "+(cellIndex+1)+"/"+cells.Count,0.55+0.4*cellIndex/cells.Count);
                var volumes=new Dictionary<string,double>(); var selected=new Dictionary<string,List<Mesh>>();
                foreach(var stage in stages) {var meshes=Geometry.Intersect(stage.Value,cell.Domain);selected.Add(stage.Key,meshes);volumes.Add(stage.Key,Geometry.Volume(meshes));}
                if(!String.IsNullOrEmpty(System.Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS")))
                    Console.WriteLine("CELL_DRAFT "+cell.Members[0].Id+" "+String.Join(" ",volumes.Select(v=>v.Key+"="+v.Value.ToString("R",System.Globalization.CultureInfo.InvariantCulture))));
                var first=cell.Members[0];
                // 参考量直接来自施工输入的二维集合关系，不能以三维布尔成品自证扣减正确。
                var sourceReference=SourceReferenceVolumes(cell.Domain,first.Sections,original,allE,allM,allP,targetAdd,restoreDomains);
                var participantIds=cell.Members.Select(s=>(string)s.Asset["asset_id"]).Distinct().ToList();
                string segmentId=cell.Members.Count==1 ? first.Id : "common:"+HashText(String.Join("|",cell.Members.Select(s=>s.Id).OrderBy(s=>s))).Substring(0,16);
                var row=new JObject();
                row["asset_id"]=participantIds.Count==1 ? participantIds[0] : "__common__";
                row["segment_id"]=segmentId; row["participants"]=new JArray(participantIds);
                row["name"]=participantIds.Count==1 ? (string)first.Asset["name"] : "公共挖填单元";
                row["station_start"]=(double)first.Sections[0]["station"]; row["station_end"]=(double)first.Sections[1]["station"];
                var geometryIds=new JArray(); var diagnostics=new JArray();
                foreach(var stage in selected)
                {
                    row[stage.Key+"_volume"]=volumes[stage.Key];
                    double reference=sourceReference[stage.Key];
                    row["ref_"+stage.Key+"_volume"]=reference;
                    double solidReference=ReferenceVolume(stage.Value,first.Sections);
                    row["solid_ref_"+stage.Key+"_volume"]=solidReference;
                    double difference=Math.Abs(reference-volumes[stage.Key]);
                    double relative=difference/Math.Max(1e-15,Math.Max(reference,volumes[stage.Key]));
                    if(difference>Math.Max(absoluteTolerance,maxRelative*Math.Max(reference,volumes[stage.Key]))) {sectionPassed=false;diagnostics.Add(stage.Key+"施工输入独立断面复核差异超限："+relative.ToString("G6"));}
                    if(Math.Abs(solidReference-volumes[stage.Key])>Math.Max(absoluteTolerance,maxRelative*Math.Max(solidReference,volumes[stage.Key])))
                    {sectionPassed=false;diagnostics.Add(stage.Key+"成品实体断面体积复核超限");}
                    foreach(var mesh in stage.Value)
                    {
                        try{Geometry.CheckIntersections(mesh);}
                        catch(InvalidOperationException error)
                        {
                            Directory.CreateDirectory(resultDir);
                            using(var diagnostic=new File3dm())using(var shape=Geometry.MeasurementGeometry(mesh))
                            {diagnostic.Objects.Add(shape,new ObjectAttributes{Name=stage.Key+" "+segmentId});diagnostic.Write(Path.Combine(resultDir,"geometry-invalid.3dm"),8);}
                            throw new InvalidOperationException(stage.Key+" "+segmentId+"："+error.Message,error);
                        }
                        var attr=StageAttributes(stage.Key,(string)row["asset_id"],segmentId,resultId);
                        attr.SetUserString("qx_participants",new JArray(participantIds).ToString(Formatting.None));
                        attr.SetUserString("station_start",row["station_start"].ToString());attr.SetUserString("station_end",row["station_end"].ToString());
                        attr.SetUserString("volume",Geometry.Volume(new[]{mesh}).ToString("R",System.Globalization.CultureInfo.InvariantCulture));
                        attr.SetUserString("volume_basis","native_closed_solid_m3");attr.SetUserString("validation_status",diagnostics.Count==0?"PASS":"FAILED");
                        using(var world=Geometry.MeasurementGeometry(mesh)){world.Transform(toWorld);geometryIds.Add(model.Objects.Add(world,attr).ToString());}
                    }
                }
                row["fill_volume"]=volumes["backfill"]+volumes["embankment"];
                row["ref_fill_volume"]=(double)row["ref_backfill_volume"]+(double)row["ref_embankment_volume"];
                row["geometry_ids"]=geometryIds; row["validation_status"]=diagnostics.Count==0 ? "PASS" : "FAILED";
                row["diagnostics"]=diagnostics; row["reference_method"]="independent_input_sections_scanline_membership_adaptive_gauss2";
                rows.Add(row); cellIndex++;
            }
            var totals=new JObject();
            foreach(string key in new string[]{"cut_volume","backfill_volume","embankment_volume","fill_volume"})
                totals[key]=rows.Sum(r=>(double)r[key]);
            foreach(var stage in stages)
            {
                double complete=Geometry.Volume(stage.Value),partitioned=(double)totals[stage.Key+"_volume"];
                if(Math.Abs(partitioned-complete)>Math.Max(absoluteTolerance,complete*1e-7))
                    throw new InvalidOperationException("公共单元分割后的汇总与全线实体体积不一致："+stage.Key+"="+partitioned+"/"+complete);
            }
            Directory.CreateDirectory(resultDir);
            foreach(var obj in model.Objects)
            {
                obj.Attributes.SetUserString("owner_plugin","QxEarthwork.Rhino8");obj.Attributes.SetUserString("project_id",(string)snapshot["project_id"]);
                obj.Attributes.SetUserString("qx_result_id",resultId);obj.Attributes.SetUserString("qx_input_hash",(string)snapshot["input_hash"]);
                obj.Attributes.SetUserString("snapshot_id",(string)snapshot["snapshot_id"]);obj.Attributes.SetUserString("geometry_hash",obj.Geometry.DataCRC(0).ToString());
            }
            string modelPath=Path.Combine(resultDir,"earthwork-"+resultId+".3dm");
            if(!model.Write(modelPath,8)) throw new IOException("三维成果模型保存失败");
            string modelHash=HashFile(modelPath);
            var validation=new JObject();
            validation["closed_solids"]=true; validation["nonnegative_volumes"]=true; validation["topology_valid"]=true;
            validation["section_check_passed"]=sectionPassed; validation["overlap_resolved"]=true;
            validation["degenerate_section_loops"]=DegenerateSectionLoops;
            validation["exact_section_fallbacks"]=ExactSectionFallbacks;
            validation["source_reference_kind"]="independent_numerical_input_sections";
            validation["diagnostics"]=new JArray(sectionPassed ? new string[0] : new string[]{"施工输入或成品实体的独立断面复核超限，禁止正式发布"});
            var performance=new JObject(); performance["terrain_seconds"]=terrainSeconds; performance["geometry_seconds"]=geometrySeconds;
            performance["total_seconds"]=watch.Elapsed.TotalSeconds; performance["terrain_vertices"]=terrain.Vertices.Count;
            performance["terrain_faces"]=terrain.Faces.Count; performance["asset_count"]=assets.Count; performance["cell_count"]=cells.Count;
            var result=new JObject(); result["result_id"]=resultId; result["input_hash"]=snapshot["input_hash"].DeepClone();
            result["geometry_hash"]=modelHash; result["document_id"]=documentId; result["model_path"]=modelPath;
            result["model_sha256"]=modelHash; result["created_at"]=DateTime.UtcNow.ToString("o");
            result["rows"]=rows; result["totals"]=totals; result["validation"]=validation; result["performance"]=performance;
            result["processed_asset_ids"]=processed;result["units"]="m";
            WriteJson(Path.Combine(resultDir,"result-"+resultId+".json"),result);
            return result;
        }

        sealed class InputSection : IDisposable
        {
            public readonly Dictionary<string,List<Curve[]>> Groups=new Dictionary<string,List<Curve[]>>();
            public void Dispose() {foreach(var group in Groups.Values)foreach(var loops in group)foreach(var loop in loops)loop.Dispose();}
        }

        sealed class ScanEdge
        {
            public Curve Owner;
            public Point3d A,B;
            public double Low,High;
        }

        double[] InputSectionAreas(Dictionary<string,List<Mesh>> sources,Plane plane,Dictionary<Mesh,MeshIntersectionCache> caches)
        {
            using(var sections=new InputSection())
            {
                foreach(var source in sources)
                {
                    var group=new List<Curve[]>();sections.Groups.Add(source.Key,group);
                    foreach(var mesh in source.Value)
                    {
                        MeshIntersectionCache cache;
                        if(!caches.TryGetValue(mesh,out cache)){cache=new MeshIntersectionCache();caches.Add(mesh,cache);}
                        var loops=Geometry.SectionCurvesCached(mesh,plane,false,cache);
                        if(loops.Any(loop=>!loop.IsClosed))
                        {
                            foreach(var loop in loops)loop.Dispose();loops=Geometry.SectionCurves(mesh,plane,true);
                            ExactSectionFallbacks++;
                        }
                        group.Add(loops);
                        if(loops.Any(loop=>!loop.IsClosed))throw new InvalidOperationException("施工输入独立剖切出现开口轮廓："+source.Key);
                        foreach(var loop in loops)loop.Transform(Transform.PlaneToPlane(plane,Plane.WorldXY));
                    }
                }
                return ScanlineInputAreas(sections);
            }
        }

        double[] ScanlineInputAreas(InputSection sections)
        {
            // 直接求原始闭合轮廓与扫描线的交点并判断区间归属，不依赖二维或三维布尔成品。
            var curves=sections.Groups.Values.SelectMany(group=>group).SelectMany(loops=>loops).ToArray();
            var domain=sections.Groups["domain"].SelectMany(loops=>loops).ToArray();
            var total=new double[3];if(domain.Length==0)return total;
            var bounds=BoundingBox.Empty;foreach(var curve in domain)bounds.Union(curve.GetBoundingBox(true));
            var boxes=curves.ToDictionary(curve=>curve,curve=>curve.GetBoundingBox(true));
            var polylines=new Dictionary<Curve,Polyline>();
            var edges=new List<ScanEdge>();
            var cuts=new SortedSet<double> {bounds.Min.Y,bounds.Max.Y};
            Action<double> add=value=>{if(value>bounds.Min.Y && value<bounds.Max.Y)cuts.Add(Math.Round(value,10));};
            foreach(var curve in curves)
            {
                Polyline polyline;
                if(!curve.TryGetPolyline(out polyline))
                {
                    // 只离散原始剖切轮廓，逐圈与原生面积交叉核对；不读取布尔后的形状。
                    double exact=CurveArea(curve,Plane.WorldXY),tolerance=1e-6;
                    bool accepted=false;polyline=new Polyline();
                    for(int attempt=0;attempt<5;attempt++)
                    {
                        using(var approximation=curve.ToPolyline(tolerance,0.02,0,0))
                            if(approximation==null || !approximation.TryGetPolyline(out polyline) || !polyline.IsClosed)
                                throw new InvalidOperationException("施工输入剖切轮廓不能闭合折线化");
                        polyline.ReduceSegments(1e-10);
                        double twice=0;for(int n=0;n<polyline.Count-1;n++)twice+=polyline[n].X*polyline[n+1].Y-polyline[n+1].X*polyline[n].Y;
                        twice+=polyline[polyline.Count-1].X*polyline[0].Y-polyline[0].X*polyline[polyline.Count-1].Y;
                        if(Math.Abs(Math.Abs(twice)/2-exact)<=Math.Max(1e-7,exact*1e-6)){accepted=true;break;}
                        tolerance/=4;
                    }
                    if(!accepted)throw new InvalidOperationException("施工输入轮廓折线化面积未收敛");
                }
                // 原始曲线在坐标变换前已核验闭合；变换后只按既有截交闭合距离补齐收尾边，不移动顶点。
                var start=polyline[0];var finish=polyline[polyline.Count-1];
                if(start.DistanceTo(finish)>Math.Min(Geometry.Tolerance,1e-7))throw new InvalidOperationException("施工输入剖切折线收尾距离超过原生闭合容差");
                if(start.X!=finish.X || start.Y!=finish.Y || start.Z!=finish.Z)polyline.Add(start);
                polylines.Add(curve,polyline);
                // 近水平但高度不同的真实边仍影响奇偶性；仅跳过严格水平边。
                for(int n=0;n<polyline.Count-1;n++)if(polyline[n+1].Y!=polyline[n].Y)
                    edges.Add(new ScanEdge{Owner=curve,A=polyline[n],B=polyline[n+1],Low=Math.Min(polyline[n].Y,polyline[n+1].Y),High=Math.Max(polyline[n].Y,polyline[n+1].Y)});
                foreach(var point in polyline)add(point.Y);
                add(boxes[curve].Min.Y);add(boxes[curve].Max.Y);
            }
            if(!String.IsNullOrEmpty(System.Environment.GetEnvironmentVariable("QX_INPUT_SECTION_TRACE")))
                Console.WriteLine("INPUT_SECTION curves="+curves.Length+" vertices="+polylines.Values.Sum(polyline=>polyline.Count)+" strips="+cuts.Count);
            // 相交点也作为积分断点，防止窄小垫层交叠区落在采样点之间。
            for(int first=0;first<curves.Length;first++)for(int last=first+1;last<curves.Length;last++)
            {
                var a=boxes[curves[first]];var b=boxes[curves[last]];
                if(a.Max.X<b.Min.X || b.Max.X<a.Min.X || a.Max.Y<b.Min.Y || b.Max.Y<a.Min.Y)continue;
                var p=polylines[curves[first]];var q=polylines[curves[last]];
                for(int i=0;i<p.Count-1;i++)for(int j=0;j<q.Count-1;j++)
                {
                    if(Math.Max(p[i].X,p[i+1].X)<Math.Min(q[j].X,q[j+1].X) || Math.Max(q[j].X,q[j+1].X)<Math.Min(p[i].X,p[i+1].X)
                        || Math.Max(p[i].Y,p[i+1].Y)<Math.Min(q[j].Y,q[j+1].Y) || Math.Max(q[j].Y,q[j+1].Y)<Math.Min(p[i].Y,p[i+1].Y))continue;
                    var u=p[i+1]-p[i];var v=q[j+1]-q[j];double determinant=u.X*v.Y-u.Y*v.X;
                    if(Math.Abs(determinant)<1e-16)continue;
                    var delta=q[j]-p[i];double s=(delta.X*v.Y-delta.Y*v.X)/determinant;
                    double t=(delta.X*u.Y-delta.Y*u.X)/determinant;
                    if(s>0 && s<1 && t>0 && t<1)add(p[i].Y+s*u.Y);
                }
            }
            var entering=edges.OrderBy(edge=>edge.Low).ToArray();var leaving=edges.OrderBy(edge=>edge.High).ToArray();
            int nextEnter=0,nextLeave=0;var active=new HashSet<ScanEdge>();
            var roleBits=new Dictionary<string,int>{{"domain",1},{"original",2},{"excavation",4},{"material",8},{"permanent",16},{"target",32},{"restore",64}};
            var inputGroups=sections.Groups.SelectMany(group=>group.Value.Select(loops=>Tuple.Create(roleBits[group.Key],loops))).ToArray();
            var cache=new Dictionary<double,double[]>();
            Func<double,double[]> widths=y=>
            {
                double[] saved;if(cache.TryGetValue(y,out saved))return saved;
                CheckCancel();var points=new SortedSet<double> {bounds.Min.X,bounds.Max.X};
                var crossings=curves.ToDictionary(curve=>curve,curve=>new List<double>());
                // 条带按高度顺序推进，仅更新穿过本条带的边，避免每条扫描线遍历整圈细分点。
                while(nextEnter<entering.Length && entering[nextEnter].Low<=y)active.Add(entering[nextEnter++]);
                while(nextLeave<leaving.Length && leaving[nextLeave].High<=y)active.Remove(leaving[nextLeave++]);
                foreach(var edge in active)
                {
                    var a=edge.A;var b=edge.B;crossings[edge.Owner].Add(a.X+(y-a.Y)*(b.X-a.X)/(b.Y-a.Y));
                }
                foreach(var roots in crossings.Values)
                {
                    if(roots.Count%2!=0)throw new InvalidOperationException("闭合施工轮廓的扫描线交点数为奇数");
                    foreach(double x in roots)if(x>bounds.Min.X && x<bounds.Max.X)points.Add(Math.Round(x,10));
                }
                var value=new double[3];var xs=points.ToArray();
                for(int n=0;n<xs.Length-1;n++)
                {
                    double length=xs[n+1]-xs[n];if(length<=1e-10)continue;
                    double x=(xs[n]+xs[n+1])/2;
                    // 原始闭合轮廓的奇偶穿越直接给出归属；重叠实体取并集，孔圈仍按奇偶规则扣除。
                    int membership=0;
                    foreach(var group in inputGroups)
                    {
                        if((membership&group.Item1)!=0)continue;
                        int count=0;foreach(var curve in group.Item2)foreach(double root in crossings[curve])if(root<x)count++;
                        if(count%2==1)membership|=group.Item1;
                    }
                    if((membership&1)==0)continue;
                    bool original=(membership&2)!=0,excavation=(membership&4)!=0;
                    if(original && excavation)value[0]+=length;
                    if((membership&24)!=0)continue;
                    if(original && excavation && (membership&96)!=0)value[1]+=length;
                    if(!original && (membership&32)!=0)value[2]+=length;
                }
                cache.Add(y,value);return value;
            };
            var ys=cuts.ToArray();
            for(int n=0;n<ys.Length-1;n++)
            {
                double height=ys[n+1]-ys[n];if(height<1e-10)continue;
                // 所有折点与交点均已分开，条带内边界为一次函数，中点宽度乘高即精确多边形面积。
                var part=widths((ys[n]+ys[n+1])/2);for(int index=0;index<3;index++)total[index]+=part[index]*height;
            }
            return total;
        }

        Dictionary<string,double> SourceReferenceVolumes(List<Mesh> domain,JArray pair,List<Mesh> original,List<Mesh> excavation,
            List<Mesh> material,List<Mesh> permanent,List<Mesh> target,List<Mesh> restore)
        {
            var sources=new Dictionary<string,List<Mesh>> {{"domain",domain},{"original",original},{"excavation",excavation},
                {"material",material},{"permanent",permanent},{"target",target},{"restore",restore}};
            // 曲面源与当前域均按完整计量几何取界，显示网格不能保证覆盖真实弧顶极值。
            var exactBounds=new Dictionary<Mesh,BoundingBox>();
            foreach(var mesh in sources.Values.SelectMany(group=>group).Distinct())
                using(var shape=Geometry.MeasurementGeometry(mesh))exactBounds.Add(mesh,shape.GetBoundingBox(true));
            var bounds=BoundingBox.Empty;foreach(var mesh in domain)bounds.Union(exactBounds[mesh]);bounds.Inflate(1e-8);
            // 保留所有可能与当前分区相交的输入实体，重叠归属由二维区域判断，不累加面积。
            foreach(string key in sources.Keys.ToArray())sources[key]=sources[key].Where(mesh=>
            {
                var box=exactBounds[mesh];
                return box.Min.X<=bounds.Max.X && box.Max.X>=bounds.Min.X && box.Min.Y<=bounds.Max.Y && box.Max.Y>=bounds.Min.Y
                    && box.Min.Z<=bounds.Max.Z && box.Max.Z>=bounds.Min.Z;
            }).ToList();
            var delta=NativeGeometry.Point(pair[1]["origin"])-NativeGeometry.Point(pair[0]["origin"]);
            var direction=new Vector3d(delta.X,delta.Y,0);if(!direction.Unitize())direction=Vector3d.XAxis;
            var origin=NativeGeometry.Point(pair[0]["origin"]);
            var domainBreaks=domain.SelectMany(mesh=>Geometry.SectionBreaks(mesh,origin,direction)).ToArray();
            double low=domainBreaks.Min(),high=domainBreaks.Max();
            var cuts=new SortedSet<double> {low,high};
            var projectedBounds=new Dictionary<Mesh,Tuple<double,double>>();
            foreach(var mesh in sources.Values.SelectMany(group=>group).Distinct())
            {
                // 投影界包含完整原生包围界，远离本剖切平面的实体才可提前排空。
                var breaks=Geometry.SectionBreaks(mesh,origin,direction).ToArray();
                projectedBounds.Add(mesh,Tuple.Create(breaks.Min(),breaks.Max()));
                foreach(double position in breaks)
                    if(position>low && position<high)cuts.Add(Math.Round(position,9));
            }
            // 缓存仅服务本次只读输入复核；通过、失败或取消均释放原生求交数据。
            var intersectionCaches=new Dictionary<Mesh,MeshIntersectionCache>();
            try
            {
            var cache=new Dictionary<double,double[]>();
            Func<double,double[]> area=position=>
            {
                double[] value;
                if(!cache.TryGetValue(position,out value))
                {
                    CheckCancel();
                    var active=sources.ToDictionary(group=>group.Key,group=>group.Value.Where(mesh=>
                        position>=projectedBounds[mesh].Item1-1e-8 && position<=projectedBounds[mesh].Item2+1e-8).ToList());
                    value=InputSectionAreas(active,new Plane(origin+direction*position,direction),intersectionCaches);cache.Add(position,value);
                }
                return value;
            };
            Func<double,double,double[]> gauss=(a,b)=>
            {
                double width=b-a;var first=area(a+width*0.21132486540518713);var last=area(a+width*0.78867513459481287);
                return Enumerable.Range(0,3).Select(index=>width*(first[index]+last[index])/2).ToArray();
            };
            Func<double,double,int,double[]> integrate=null;
            integrate=(a,b,depth)=>
            {
                double middle=(a+b)/2;var coarse=gauss(a,b);var left=gauss(a,middle);var right=gauss(middle,b);
                var fine=Enumerable.Range(0,3).Select(index=>left[index]+right[index]).ToArray();
                if(Enumerable.Range(0,3).All(index=>Math.Abs(coarse[index]-fine[index])<=Math.Max(1e-7,Math.Abs(fine[index])*1e-6)))return fine;
                if(depth>=14)throw new InvalidOperationException("施工输入独立断面加密积分未收敛");
                left=integrate(a,middle,depth+1);right=integrate(middle,b,depth+1);
                return Enumerable.Range(0,3).Select(index=>left[index]+right[index]).ToArray();
            };
            var total=new double[3];var positions=cuts.ToArray();
            for(int n=0;n<positions.Length-1;n++)
            {
                if(positions[n+1]-positions[n]<1e-9)continue;
                var part=integrate(positions[n],positions[n+1],0);for(int index=0;index<3;index++)total[index]+=part[index];
            }
            return new Dictionary<string,double>{{"cut",total[0]},{"backfill",total[1]},{"embankment",total[2]}};
            }
            finally {foreach(var saved in intersectionCaches.Values)saved.Dispose();}
        }

        public double ReferenceVolume(List<Mesh> meshes,JArray pair)
        {
            if(meshes.Count==0)return 0;
            // 固定平行平面与全部网格顶点断点分段；二点高斯积分分片二次截面积。
            var delta=NativeGeometry.Point(pair[1]["origin"])-NativeGeometry.Point(pair[0]["origin"]);
            var direction=new Vector3d(delta.X,delta.Y,0);if(!direction.Unitize())direction=Vector3d.XAxis;
            var origin=NativeGeometry.Point(pair[0]["origin"]);var cuts=new SortedSet<double>();
            foreach(var mesh in meshes)foreach(double position in Geometry.SectionBreaks(mesh,origin,direction))cuts.Add(Math.Round(position,9));
            var positions=cuts.ToArray();double volume=0;
            for(int n=0;n<positions.Length-1;n++)
            {
                double width=positions[n+1]-positions[n];if(width<1e-9)continue;
                volume+=IntegrateSections(meshes,origin,direction,positions[n],positions[n+1],0);
            }
            return volume;
        }

        double GaussSections(List<Mesh> meshes,Point3d origin,Vector3d direction,double a,double b)
        {
            double width=b-a,d1=a+width*0.21132486540518713,d2=a+width*0.78867513459481287;
            return width*(SectionArea(meshes,new Plane(origin+direction*d1,direction))+SectionArea(meshes,new Plane(origin+direction*d2,direction)))/2;
        }

        double IntegrateSections(List<Mesh> meshes,Point3d origin,Vector3d direction,double a,double b,int depth)
        {
            CheckCancel();double middle=(a+b)/2;
            double coarse=GaussSections(meshes,origin,direction,a,b);
            double fine=GaussSections(meshes,origin,direction,a,middle)+GaussSections(meshes,origin,direction,middle,b);
            if(Math.Abs(coarse-fine)<=Math.Max(1e-7,Math.Abs(fine)*1e-6))return fine;
            if(depth>=14)throw new InvalidOperationException("实际断面加密积分未收敛");
            return IntegrateSections(meshes,origin,direction,a,middle,depth+1)+IntegrateSections(meshes,origin,direction,middle,b,depth+1);
        }

        public Plane InterpolatedPlane(JObject first,JObject last,double t)
        {
            var a=NativeGeometry.Point(first["origin"]); var b=NativeGeometry.Point(last["origin"]);
            var p=a+(b-a)*t;
            var ta=NativeGeometry.Point(first["tangent"]); var tb=NativeGeometry.Point(last["tangent"]);
            var normal=new Vector3d(ta.X+(tb.X-ta.X)*t,ta.Y+(tb.Y-ta.Y)*t,0); normal.Unitize();
            return new Plane(p,normal);
        }

        public double SectionArea(IEnumerable<Mesh> meshes,Plane plane)
        {
            double area=0;
            foreach(var mesh in meshes)
            {
                var loops=Geometry.SectionCurves(mesh,plane);
                try
                {
                    try{area+=CurvesArea(loops,plane);}
                    catch(InvalidOperationException)
                    {
                        // 网格切面退化时回到同一计量 Brep；精确剖切仍失败则保持失败。
                        foreach(var loop in loops)loop.Dispose();loops=Geometry.SectionCurves(mesh,plane,true);
                        area+=CurvesArea(loops,plane);ExactSectionFallbacks++;
                    }
                }
                finally{foreach(var loop in loops)loop.Dispose();}
            }
            return area;
        }

        public double CurvesArea(Curve[] curves,Plane plane)
        {
            var measures=new List<double>();double area=0;
            foreach(var curve in curves)
            {
                if(!curve.IsClosed)throw new InvalidOperationException("真实剖切出现开口轮廓");
                measures.Add(CurveArea(curve,plane));
            }
            for(int n=0;n<curves.Length;n++)
            {
                int depth=0;for(int m=0;m<curves.Length;m++)if(measures[m]>measures[n] && curves[m].Contains(curves[n].PointAtStart,plane,Geometry.Tolerance)==PointContainment.Inside)depth++;
                area+=(depth%2==0?1:-1)*measures[n];
            }
            return area;
        }

        double CurveArea(Curve curve,Plane plane)
        {
            using(var projected=curve.DuplicateCurve())
            {
                projected.Transform(Transform.PlaneToPlane(plane,Plane.WorldXY));
                var box=projected.GetBoundingBox(true);
                if(Math.Max(Math.Abs(box.Min.Z),Math.Abs(box.Max.Z))>Geometry.Tolerance)throw new InvalidOperationException("原生剖切轮廓偏离剖切平面");
                projected.Transform(Transform.PlanarProjection(Plane.WorldXY));
                using(var mass=AreaMassProperties.Compute(projected))
                {
                    if(mass!=null)return Math.Abs(mass.Area);
                    double bound=(box.Max.X-box.Min.X)*(box.Max.Y-box.Min.Y);
                    if(bound<=1e-10){DegenerateSectionLoops++;return 0;}
                    throw new InvalidOperationException("原生剖切面积量算失败；闭合="+curve.IsClosed+"，端距="+curve.PointAtStart.DistanceTo(curve.PointAtEnd)+"，周长="+curve.GetLength()+"，平面包围面积="+bound);
                }
            }
        }

        public static string SafeResource(string root,string path)
        {
            string prefix=Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar)+Path.DirectorySeparatorChar;
            string full=Path.GetFullPath(Path.IsPathRooted(path) ? path : Path.Combine(root,path));
            if(!full.StartsWith(prefix,StringComparison.OrdinalIgnoreCase)) throw new ArgumentException("资源路径超出会话目录");
            return full;
        }

        public static ObjectAttributes StageAttributes(string role,string asset,string segment,string result)
        {
            var attr=new ObjectAttributes {Name=role+" "+segment,ColorSource=ObjectColorSource.ColorFromObject};
            attr.ObjectColor=role=="cut" ? System.Drawing.Color.FromArgb(220,100,70) : role=="backfill" ? System.Drawing.Color.FromArgb(235,185,50) : System.Drawing.Color.FromArgb(70,165,100);
            attr.SetUserString("qx_role",role); attr.SetUserString("qx_asset_id",asset); attr.SetUserString("qx_segment_id",segment);
            attr.SetUserString("qx_result_id",result);
            return attr;
        }
    }
}
