// 保留 Rhino 原生曲线，以原生平面弧长定位桩号；采样只服务施工断面。
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using Rhino;
using Rhino.Geometry;
using Rhino.FileIO;
using Rhino.DocObjects;
using Newtonsoft.Json.Linq;

namespace QxEarthwork.Rhino8
{
    public static class NativeAlignment
    {
        public static JObject Bind(Curve curve,string root,double start,double spacing,double chordTolerance,string reference)
        {
            root=Path.GetFullPath(root);
            if(curve==null || !curve.IsValid || curve.IsClosed)throw new ArgumentException("轴线须为有效开放原生曲线");
            if(spacing<=0 || chordTolerance<=0)throw new ArgumentException("采样间距和弦高容差必须为正");
            using(var plan=curve.DuplicateCurve())
            {
                plan.Transform(Transform.PlanarProjection(Plane.WorldXY));
                double length=plan.GetLength();if(length<=1e-8)throw new ArgumentException("纯竖直轴线没有平面桩距");
                var parameters=new SortedSet<double>{curve.Domain.T0,curve.Domain.T1};
                var spaced=plan.DivideByLength(spacing,true);if(spaced!=null)foreach(var t in spaced)parameters.Add(t);
                double from=curve.Domain.T0,kink;
                while(curve.GetNextDiscontinuity(Continuity.G1_locus_continuous,from,curve.Domain.T1,out kink))
                {parameters.Add(kink);from=kink+Math.Max(1e-12,curve.Domain.Length*1e-12);}
                var initial=parameters.ToArray();
                for(int i=0;i<initial.Length-1;i++)Refine(curve,initial[i],initial[i+1],chordTolerance,parameters,0);
                var samples=new JArray();
                foreach(double t in parameters)
                {
                    var point=curve.PointAt(t);var tangent=curve.TangentAt(t);
                    double horizontal=Math.Sqrt(tangent.X*tangent.X+tangent.Y*tangent.Y);
                    if(horizontal<1e-8)throw new ArgumentException("含竖直管段须显式分段；不能生成零桩距施工断面");
                    double station=start+(t==curve.Domain.T0 ? 0 : plan.GetLength(new Interval(curve.Domain.T0,t)));
                    samples.Add(new JObject(new JProperty("station",station),new JProperty("origin",NativeGeometry.PointJson(point)),
                        new JProperty("tangent",new JArray(tangent.X/horizontal,tangent.Y/horizontal,0)),
                        new JProperty("vertical_slope",Math.Abs(tangent.Z/horizontal))));
                }
                string folder=Path.Combine(root,"axes");Directory.CreateDirectory(folder);
                string path=Path.Combine(folder,Guid.NewGuid().ToString("N")+".3dm");Guid id;
                using(var model=new File3dm())
                {model.Settings.ModelUnitSystem=UnitSystem.Meters;id=model.Objects.AddCurve(curve,new ObjectAttributes{Name="冻结原生空间轴线"});if(!model.Write(path,8))throw new IOException("原生轴线保存失败");}
                return new JObject(new JProperty("source","rhino_curve"),new JProperty("native_curve_path",path),
                    new JProperty("native_curve_sha256",CalculationEngine.HashFile(path)),new JProperty("native_curve_id",id.ToString()),
                    new JProperty("native_samples",samples),new JProperty("elevation_reference",reference),
                    new JProperty("native_curve_length",curve.GetLength()),
                    new JProperty("sampling",new JObject(new JProperty("method","Rhino planar arc length and adaptive chord"),
                        new JProperty("maximum_spacing",spacing),new JProperty("chord_tolerance",chordTolerance))));
            }
        }

        static void Refine(Curve curve,double a,double b,double tolerance,SortedSet<double> values,int depth)
        {
            var chord=new Line(curve.PointAt(a),curve.PointAt(b));
            double error=new[]{0.25,0.5,0.75}.Max(f=>chord.DistanceTo(curve.PointAt(a+(b-a)*f),true));
            if(error<=tolerance)return;
            if(depth>=20 || values.Count>10000)throw new InvalidOperationException("轴线采样未收敛，请分段");
            double m=(a+b)/2;values.Add(m);Refine(curve,a,m,tolerance,values,depth+1);Refine(curve,m,b,tolerance,values,depth+1);
        }

        public static Curve Read(string root,string path,string digest,string id)
        {
            path=CalculationEngine.SafeResource(root,path);
            if(CalculationEngine.HashFile(path)!=digest)throw new IOException("原生轴线资源指纹不一致");
            using(var model=File3dm.Read(path))
            {
                if(model==null || model.Settings.ModelUnitSystem!=UnitSystem.Meters)throw new IOException("原生轴线必须采用米制文件");
                var found=model.Objects.FirstOrDefault(o=>o.Id.ToString()==id);
                if(found==null || !(found.Geometry is Curve))throw new IOException("原生轴线对象不存在");
                return ((Curve)found.Geometry).DuplicateCurve();
            }
        }
    }
}
