// 读取经前处理核对且绑定 SHA256 的原高程点与中心折线，不创建 CAD 显示对象。
using System;
using System.IO;
using System.Collections.Generic;
using System.Text;
using Rhino.Geometry;
using Newtonsoft.Json.Linq;

namespace QxEarthwork.Rhino8
{
    public sealed class NativeTerrainSources
    {
        public readonly List<Point3d> Points=new List<Point3d>();
        public readonly List<IList<Point3d>> Constraints=new List<IList<Point3d>>();
        public readonly JObject Statistics=new JObject();
        public int EntityCount;
        public string SourcePath {get;private set;}
        public string SourceSha256 {get;private set;}
        sealed class SourceRecord
        {public string Layer;public int Offset;public List<Point3d> Points;}
        readonly List<SourceRecord> Records=new List<SourceRecord>();

        public static NativeTerrainSources Read(string path,string expectedSha256)
        {
            if(String.IsNullOrEmpty(expectedSha256) || CalculationEngine.HashFile(path)!=expectedSha256)
                throw new IOException("前处理中心线资源摘要不符");
            var result=new NativeTerrainSources{SourcePath=Path.GetFullPath(path),SourceSha256=expectedSha256};bool ended=false;
            using(var reader=new StreamReader(path,Encoding.UTF8))
            {
                string first=reader.ReadLine();if(first==null)throw new IOException("中心线资源为空");
                var header=JObject.Parse(first);
                if((string)header["kind"]!="header" || (string)header["schema_version"]!="1.0")
                    throw new IOException("中心线资源版本不兼容");
                string line;
                while((line=reader.ReadLine())!=null)
                {
                    var item=JObject.Parse(line);string kind=(string)item["kind"];
                    if(kind=="end")
                    {
                        if((int?)item["point_count"]!=result.Points.Count || (int?)item["entity_count"]!=result.EntityCount || reader.ReadLine()!=null)
                            throw new IOException("中心线资源的完整数量不符");
                        ended=true;break;
                    }
                    string layer=(string)item["layer"];
                    if(!(kind=="point" && layer=="GCD") && !(kind=="polyline" && (layer=="SQX" || layer=="JQX")))
                        throw new IOException("中心线资源含不允许的图层或类型");
                    var coordinates=item["points"] as JArray;
                    if(coordinates==null || (kind=="point" ? coordinates.Count!=1 : coordinates.Count<2))
                        throw new IOException("中心线资源的坐标数量无效");
                    var points=new List<Point3d>();
                    foreach(var coordinate in coordinates)points.Add(NativeGeometry.Point(coordinate));
                    result.Records.Add(new SourceRecord{Layer=layer,Offset=result.Points.Count,Points=points});
                    result.Points.AddRange(points);
                    if(kind=="polyline")result.Constraints.Add(points);
                    string key=layer+"/"+kind;result.Statistics[key]=(int?)result.Statistics[key]+1??1;result.EntityCount++;
                }
            }
            if(!ended || CalculationEngine.HashFile(path)!=expectedSha256)throw new IOException("中心线资源不完整或读取期间发生变化");
            return result;
        }

        public JObject ResolveGcdMax(string auditPath)
        {
            // 用户指定：同位置 GCD 取较高高程，GCD 优先于等高线；保留完整取值记录。
            var gcd=new Dictionary<Point2d,double>();
            foreach(var record in Records)if(record.Layer=="GCD")foreach(var point in record.Points)
            {
                var xy=new Point2d(point.X,point.Y);double old;
                if(!gcd.TryGetValue(xy,out old) || point.Z>old)gcd[xy]=point.Z;
            }
            var selected=new Dictionary<Point2d,double>();
            foreach(var point in Points)
            {
                var xy=new Point2d(point.X,point.Y);double z,old;
                if(!gcd.TryGetValue(xy,out z))z=point.Z;
                if(selected.TryGetValue(xy,out old) && old!=z)
                {
                    // 只统一双精度浮点舍入量级差异，不扩大工程容差或平均明显不同的等高线。
                    double rounding=64*2.2204460492503131e-16*Math.Max(1,Math.Max(Math.Abs(old),Math.Abs(z)));
                    if(Math.Abs(old-z)>rounding)throw new ArgumentException("等高线之间存在明显高程冲突且无 GCD 依据："+point.X+","+point.Y);
                    z=Math.Max(old,z);
                }
                selected[xy]=z;
            }
            var changes=new JArray();int substantive=0,roundingOnly=0;
            foreach(var record in Records)for(int index=0;index<record.Points.Count;index++)
            {
                var original=record.Points[index];var xy=new Point2d(original.X,original.Y);double z=selected[xy];
                if(original.Z==z)continue;
                string reason=gcd.ContainsKey(xy) ? "GCD_MAX_PRIORITY" : "DOUBLE_PRECISION_ROUNDING";
                if(reason=="GCD_MAX_PRIORITY")substantive++;else roundingOnly++;
                var made=new Point3d(original.X,original.Y,z);
                changes.Add(new JObject(new JProperty("layer",record.Layer),new JProperty("source_index",record.Offset+index),
                    new JProperty("original_xyz",NativeGeometry.PointJson(original)),new JProperty("selected_xyz",NativeGeometry.PointJson(made)),new JProperty("reason",reason)));
                record.Points[index]=made;Points[record.Offset+index]=made;
            }
            var audit=new JObject(new JProperty("policy","gcd_max"),new JProperty("source_path",SourcePath),
                new JProperty("source_sha256",SourceSha256),new JProperty("source_point_count",Points.Count),new JProperty("gcd_priority_changes",substantive),
                new JProperty("rounding_only_changes",roundingOnly),new JProperty("changes",changes));
            CalculationEngine.WriteJson(auditPath,audit);return audit;
        }
    }
}
