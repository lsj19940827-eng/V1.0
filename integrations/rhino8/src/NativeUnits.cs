// 文档单位由 Rhino 原生转换；计算快照始终采用米，不从坐标大小推断单位。
using System;
using Rhino;
using Newtonsoft.Json.Linq;

namespace QxEarthwork.Rhino8
{
    public static class NativeUnits
    {
        public static JObject ConvertDocumentToMeters(RhinoDoc document)
        {
            if(document==null)throw new ArgumentNullException("document");
            var source=document.ModelUnitSystem;
            // 未声明和自定义单位没有本入口所需的明确比例，不能按一比一继续。
            if(source==UnitSystem.None || source==UnitSystem.Unset || source==UnitSystem.CustomUnits
                || !Enum.IsDefined(typeof(UnitSystem),source))
                throw new ArgumentException("UNSUPPORTED_UNITS：请先为 Rhino 文档明确设置标准长度单位，再换算为米");
            double factor=RhinoMath.UnitScale(source,UnitSystem.Meters);
            if(Double.IsNaN(factor) || Double.IsInfinity(factor) || factor<=0)
                throw new ArgumentException("UNSUPPORTED_UNITS：原单位不能可靠换算为米");
            double originalTolerance=document.ModelAbsoluteTolerance;
            double targetTolerance=originalTolerance*factor;
            if(Double.IsNaN(targetTolerance) || Double.IsInfinity(targetTolerance) || targetTolerance<=0)
                throw new ArgumentException("UNSUPPORTED_UNITS：换算后的文档精度无效");
            if(source!=UnitSystem.Meters)
            {
                // scale=true 同时转换文档几何；绝不能只改单位标记。
                document.AdjustModelUnitSystem(UnitSystem.Meters,true);
                if(document.ModelUnitSystem!=UnitSystem.Meters)
                    throw new InvalidOperationException("Rhino 文档单位换算未完成");
                document.ModelAbsoluteTolerance=targetTolerance;
            }
            var record=new JObject(new JProperty("source_units",source.ToString()),
                new JProperty("target_units","m"),new JProperty("length_scale",factor),
                new JProperty("source_absolute_tolerance",originalTolerance),
                new JProperty("target_absolute_tolerance",document.ModelAbsoluteTolerance),
                new JProperty("native_method","RhinoDoc.AdjustModelUnitSystem(Meters, true)"),
                new JProperty("converted",source!=UnitSystem.Meters));
            if(source!=UnitSystem.Meters)
            {
                record["converted_at_utc"]=DateTime.UtcNow.ToString("o");
                document.Strings.SetString("qx_units_to_meters",record.ToString(Newtonsoft.Json.Formatting.None));
            }
            return record;
        }
    }
}
