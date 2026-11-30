// 以精确结点表示恢复原曲面求交；不重拟合曲面、轴线或实体边界。
using System;
using System.Collections.Generic;
using System.Linq;
using Rhino.Geometry;

namespace QxEarthwork.Rhino8
{
    internal static class NativeBooleanRecovery
    {
        static double Volume(Brep b)
        {
            using(var p=VolumeMassProperties.Compute(b,true,false,false,false,1e-9,1e-9))
                return p==null?Double.NaN:Math.Abs(p.Volume);
        }
        static double Area(Brep b)
        {using(var p=AreaMassProperties.Compute(b,true,false,false,false,1e-9,1e-9))return p==null?Double.NaN:p.Area;}
        static bool Closed(IEnumerable<Brep> parts)
        {return parts!=null&&parts.Any()&&parts.All(p=>p!=null&&p.IsValid&&p.IsSolid&&p.SolidOrientation==BrepSolidOrientation.Outward);}
        static void Dispose(IEnumerable<Brep> parts)
        {if(parts!=null)foreach(var p in parts)if(p!=null)p.Dispose();}
        static bool ClosedCurvedFace(Brep b)
        {return b.Faces.Any(f=>!f.IsPlanar(1e-8)&&(f.IsClosed(0)||f.IsClosed(1))&&f.UnderlyingSurface() is NurbsSurface);}

        static SortedSet<double> BoundaryParameters(Curve curve)
        {
            var parameters=new SortedSet<double>();
            for(int i=0;i<=32;i++)parameters.Add(curve.Domain.ParameterAt(i/32.0));
            // 原生交边有只在跨度内部出现的窄峰，不能只检查跨度中点。
            for(int span=0;span<curve.SpanCount;span++)
                for(int i=0;i<=4;i++)parameters.Add(curve.SpanDomain(span).ParameterAt(i/4.0));
            return parameters;
        }

        // 闭合拓扑不等于交边和相邻曲面一致；按共同工程长度容差核验边界位置。
        internal static bool CurvedBoundaryConsistent(IEnumerable<Brep> parts,double tolerance)
        {
            double limit=Math.Min(tolerance,NativeGeometry.MeasurementLengthTolerance);
            foreach(var part in parts)foreach(var face in part.Faces)
            {
                if(face.IsPlanar(1e-8)||!(face.IsClosed(0)||face.IsClosed(1)))continue;
                foreach(var loop in face.Loops)foreach(var trim in loop.Trims)
                {
                    var edge=trim.Edge;
                    if(edge==null){if(trim.TrimType!=BrepTrimType.Singular)return false;continue;}
                    foreach(double parameter in BoundaryParameters(trim))
                    {
                        var uv=trim.PointAt(parameter);double edgeParameter;
                        if(!uv.IsValid)return false;
                        var lifted=face.PointAt(uv.X,uv.Y);
                        // 参数对应查询带有切向映射误差；准入只比较真实几何最近距离。
                        if(!lifted.IsValid||!edge.ClosestPoint(lifted,out edgeParameter))return false;
                        var actual=edge.PointAt(edgeParameter);
                        double distance=actual.DistanceTo(lifted);
                        if(!actual.IsValid||!lifted.IsValid||Double.IsNaN(distance)||Double.IsInfinity(distance)||distance>limit)
                        {
                            if(!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS")))
                                Console.WriteLine("CURVED_EDGE_REJECT face="+face.FaceIndex+" edge="+edge.EdgeIndex+" distance="+distance+" limit="+limit);
                            return false;
                        }
                    }
                    foreach(double parameter in BoundaryParameters(edge))
                    {
                        var actual=edge.PointAt(parameter);
                        foreach(int faceIndex in edge.AdjacentFaces())
                        {
                            var adjacent=part.Faces[faceIndex];double u,v;
                            if(!actual.IsValid||!adjacent.ClosestPoint(actual,out u,out v))return false;
                            var projected=adjacent.PointAt(u,v);double distance=actual.DistanceTo(projected);
                            if(!projected.IsValid||Double.IsNaN(distance)||Double.IsInfinity(distance)||distance>limit)
                            {
                                if(!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS")))
                                    Console.WriteLine("CURVED_SURFACE_REJECT face="+faceIndex+" edge="+edge.EdgeIndex+" parameter="+parameter+" distance="+distance+" limit="+limit);
                                return false;
                            }
                        }
                    }
                }
            }
            return true;
        }

        static Brep InsertKnots(Brep original,Brep other,int count,int circularCount,double tolerance)
        {
            var copy=original.DuplicateBrep();bool changed=false;double deviation=0;
            bool trace=!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS"));
            int totalLongitudinal=0,totalCircular=0;
            foreach(var f in copy.Faces)
            {
                int period=f.IsClosed(0)?0:f.IsClosed(1)?1:-1;
                if(period<0||f.IsPlanar(1e-8)||!(f.UnderlyingSurface() is NurbsSurface))continue;
                int longitudinal=1-period;var domain=f.Domain(longitudinal);double lower=domain.Max,upper=domain.Min;
                foreach(var point in other.GetBoundingBox(true).GetCorners().Concat(other.Vertices.Select(v=>v.Location)))
                {
                    double u,v;if(!f.ClosestPoint(point,out u,out v))continue;
                    double parameter=longitudinal==0?u:v;
                    if(Double.IsNaN(parameter)||Double.IsInfinity(parameter)){copy.Dispose();return null;}
                    lower=Math.Min(lower,parameter);upper=Math.Max(upper,parameter);
                }
                if(lower>=upper){copy.Dispose();return null;}
                using(var old=(Surface)f.UnderlyingSurface().Duplicate())using(var n=old.ToNurbsSurface())
                {
                    int knotsUBefore=n.KnotsU.Count,knotsVBefore=n.KnotsV.Count;
                    int pointsUBefore=n.Points.CountU,pointsVBefore=n.Points.CountV;
                    int insertedLongitudinal=0,insertedCircular=0;
                    var knots=longitudinal==0?n.KnotsU:n.KnotsV;
                    for(int i=0;i<=count;i++)
                    {
                        double parameter=lower+(upper-lower)*i/count;
                        int beforeCount=knots.Count;
                        if(parameter>domain.Min&&parameter<domain.Max&&knots.InsertKnot(parameter))
                            insertedLongitudinal+=knots.Count-beforeCount;
                    }
                    var circular=period==0?n.KnotsU:n.KnotsV;
                    for(int i=1;i<circularCount;i++)
                    {
                        int beforeCount=circular.Count;
                        if(circular.InsertKnot(n.Domain(period).ParameterAt(i/(double)circularCount)))insertedCircular+=circular.Count-beforeCount;
                    }
                    if(trace)
                        Console.WriteLine("EXACT_KNOT_INSERT face="+f.FaceIndex+" count="+count+" circular_count="+circularCount+" longitudinal_direction="+longitudinal
                            +" inserted_longitudinal="+insertedLongitudinal+" inserted_circular="+insertedCircular
                            +" knots_u_before="+knotsUBefore+" knots_u_after="+n.KnotsU.Count
                            +" knots_v_before="+knotsVBefore+" knots_v_after="+n.KnotsV.Count
                            +" controls_u_before="+pointsUBefore+" controls_u_after="+n.Points.CountU
                            +" controls_v_before="+pointsVBefore+" controls_v_after="+n.Points.CountV);
                    // 插入失败或结点重数已饱和时保留原面，不把一次复制误记为表示改变。
                    if(insertedLongitudinal+insertedCircular==0)continue;
                    if(old.Domain(0)!=n.Domain(0)||old.Domain(1)!=n.Domain(1)){copy.Dispose();return null;}
                    for(int i=0;i<=64;i++)for(int j=0;j<=16;j++)
                    {
                        double u=old.Domain(0).ParameterAt(i/64.0),v=old.Domain(1).ParameterAt(j/16.0);
                        var oldPoint=old.PointAt(u,v);var newPoint=n.PointAt(u,v);double distance=oldPoint.DistanceTo(newPoint);
                        if(!oldPoint.IsValid||!newPoint.IsValid||Double.IsNaN(distance)||Double.IsInfinity(distance)){copy.Dispose();return null;}
                        deviation=Math.Max(deviation,distance);
                    }
                    foreach(var loop in f.Loops)foreach(var trim in loop.Trims)for(int i=0;i<=16;i++)
                    {
                        var uv=trim.PointAt(trim.Domain.ParameterAt(i/16.0));
                        var oldPoint=old.PointAt(uv.X,uv.Y);var newPoint=n.PointAt(uv.X,uv.Y);double distance=oldPoint.DistanceTo(newPoint);
                        if(!uv.IsValid||!oldPoint.IsValid||!newPoint.IsValid||Double.IsNaN(distance)||Double.IsInfinity(distance)){copy.Dispose();return null;}
                        deviation=Math.Max(deviation,distance);
                    }
                    if(Double.IsNaN(deviation)||Double.IsInfinity(deviation)||deviation>Math.Min(1e-10,tolerance)
                        ||!f.ChangeSurface(copy.AddSurface(n))){copy.Dispose();return null;}
                    changed=true;totalLongitudinal+=insertedLongitudinal;totalCircular+=insertedCircular;
                }
            }
            copy.Compact();double before=Volume(original),area=Area(original);
            bool preserved=changed&&Closed(new[]{copy})&&copy.Faces.Count==original.Faces.Count&&copy.Edges.Count==original.Edges.Count
                &&copy.Trims.Count==original.Trims.Count&&copy.Vertices.Count==original.Vertices.Count
                &&Math.Abs(Volume(copy)-before)<=Math.Max(1e-7,before*1e-7)&&Math.Abs(Area(copy)-area)<=Math.Max(1e-7,area*1e-9);
            if(trace)
                Console.WriteLine("EXACT_KNOT_REPRESENTATION count="+count+" inserted_longitudinal="+totalLongitudinal
                    +" inserted_circular="+totalCircular+" deviation="+deviation+" preserved="+preserved);
            if(!preserved){copy.Dispose();return null;}return copy;
        }

        // 顶点不足以发现漏切的曲面区域；复核原活动域内部及原修剪边的归属。
        static bool BoundaryWithin(Brep[] parts,Brep container,bool outside,double tolerance)
        {
            using(var classifier=new NativeSolidMembership(container))
                return BoundaryWithinCore(parts,container,classifier,outside,tolerance);
        }
        static bool BoundaryWithinCore(Brep[] parts,Brep container,NativeSolidMembership classifier,bool outside,double tolerance)
        {
            // 真实边界顶点使用共同工程长度容差，内部求解精度另行控制。
            foreach(var part in parts)foreach(var vertex in part.Vertices)
                if(!Membership(vertex.Location,classifier,outside,Math.Min(NativeGeometry.MeasurementLengthTolerance,tolerance)))return false;
            foreach(var part in parts)foreach(var f in part.Faces)
            {
                var loops=f.Loops.Where(l=>l.LoopType==BrepLoopType.Outer||l.LoopType==BrepLoopType.Inner)
                    .Select(l=>new KeyValuePair<BrepLoopType,Curve>(l.LoopType,l.To2dCurve())).ToArray();
                try
                {
                    if(!loops.Any(l=>l.Key==BrepLoopType.Outer)||loops.Any(l=>l.Value==null||!l.Value.IsClosed))return false;
                    for(int i=1;i<16;i++)for(int j=1;j<16;j++)
                    {
                        double u=f.Domain(0).ParameterAt(i/16.0),v=f.Domain(1).ParameterAt(j/16.0);bool interior;
                        // 直接检查真实二维修剪轮廓，避免面查询把已裁掉的凹区误报为活跃区域。
                        if(!TrimInterior(loops,new Point3d(u,v,0),out interior))return false;
                        if(interior&&!Membership(f.PointAt(u,v),classifier,outside,tolerance))return false;
                    }
                    foreach(var loop in f.Loops)foreach(var trim in loop.Trims)
                    for(int i=0;i<=8;i++)
                    {
                        var uv=trim.PointAt(trim.Domain.ParameterAt(i/8.0));
                        if(!Membership(f.PointAt(uv.X,uv.Y),classifier,outside,tolerance))return false;
                    }
                }
                finally{foreach(var loop in loops)if(loop.Value!=null)loop.Value.Dispose();}
            }
            return true;
        }
        static bool TrimInterior(KeyValuePair<BrepLoopType,Curve>[] loops,Point3d uv,out bool interior)
        {
            bool outer=false,excluded=false;
            foreach(var loop in loops)
            {
                // 该容差仅用于二维参数轮廓的查询，实际三维归属仍使用原严格容差。
                var relation=loop.Value.Contains(uv,Plane.WorldXY,1e-10);
                if(relation==PointContainment.Unset){interior=false;return false;}
                if(loop.Key==BrepLoopType.Outer&&relation==PointContainment.Inside)outer=true;
                if(loop.Key==BrepLoopType.Inner&&relation!=PointContainment.Outside)excluded=true;
            }
            interior=outer&&!excluded;return true;
        }
        static bool Membership(Point3d p,NativeSolidMembership classifier,bool outside,double tolerance)
        {
            PointContainment relation;
            bool known=classifier.TryClassify(p,tolerance,out relation);
            bool valid=known&&(relation==PointContainment.Coincident||relation==(outside?PointContainment.Outside:PointContainment.Inside));
            if(!valid&&!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS")))
                Console.WriteLine("BOUNDARY_REJECT outside="+outside+" tolerance="+tolerance+" known="+known+" relation="+relation+" point="+p);
            return valid;
        }

        static void Trace(string directory,string message)
        {
            if(String.IsNullOrEmpty(directory))return;
            System.IO.Directory.CreateDirectory(directory);
            System.IO.File.AppendAllText(System.IO.Path.Combine(directory,"recovery-progress.log"),DateTime.UtcNow.ToString("O")+" "+message+Environment.NewLine);
        }

        static bool AcceptPair(Brep source,Brep cutter,Brep[] d,Brep[] c,double tolerance,double linear,double before,double limit)
        {
            // 原生有效候选先恢复真实交边和全部修剪，原完整门控与精确结点路径共用。
            double mapping=Math.Min(linear,1e-8);
            string directory=Environment.GetEnvironmentVariable("QX_TRIM_ACCEPT_DIAGNOSTICS"),capture=Environment.GetEnvironmentVariable("QX_TRIM_CAPTURE_CRC");
            long id=DateTime.UtcNow.Ticks;Newtonsoft.Json.Linq.JObject evidence=null;
            bool save=!String.IsNullOrEmpty(directory)&&!String.IsNullOrEmpty(capture)&&d!=null&&c!=null
                &&d.Concat(c).Any(p=>p!=null&&p.DataCRC(0).ToString(System.Globalization.CultureInfo.InvariantCulture)==capture);
            if(!String.IsNullOrEmpty(directory)&&d!=null&&c!=null&&d.Concat(c).All(p=>p!=null))
            {
                System.IO.Directory.CreateDirectory(directory);
                evidence=new Newtonsoft.Json.Linq.JObject{{"id",id},{"source_crc",source.DataCRC(0)},{"cutter_crc",cutter.DataCRC(0)},
                    {"original_before",before},{"original_conservation_limit",limit},{"original_membership_linear",linear},{"candidate_mapping_limit",mapping},
                    {"raw_difference_crc",new Newtonsoft.Json.Linq.JArray(d.Select(p=>p.DataCRC(0)))},{"raw_common_crc",new Newtonsoft.Json.Linq.JArray(c.Select(p=>p.DataCRC(0)))},
                    {"raw_difference_volume",d.Sum(p=>Volume(p))},{"raw_common_volume",c.Sum(p=>Volume(p))},{"captured_target",save}};
                if(save)SavePairEvidence(directory,id,"raw",source,cutter,d,c);
            }
            bool accepted=Closed(d)&&Closed(c)&&d.Concat(c).All(p=>p.IsManifold)
                &&NativeTrimRecovery.NormalizeForBoolean(d,tolerance,mapping)&&NativeTrimRecovery.NormalizeForBoolean(c,tolerance,mapping)
                &&Closed(d)&&Closed(c)&&Math.Abs(d.Sum(p=>Volume(p))+c.Sum(p=>Volume(p))-before)<=limit
                &&BoundaryWithin(d,source,false,linear)&&BoundaryWithin(d,cutter,true,linear)
                &&BoundaryWithin(c,source,false,linear)&&BoundaryWithin(c,cutter,false,linear)
                &&ExactFacesConsistent(d,tolerance)&&ExactFacesConsistent(c,tolerance);
            if(evidence!=null)
            {
                evidence["accepted"]=accepted;evidence["candidate_difference_volume"]=d.Sum(p=>Volume(p));evidence["candidate_common_volume"]=c.Sum(p=>Volume(p));
                System.IO.File.AppendAllText(System.IO.Path.Combine(directory,"candidate-acceptance.jsonl"),evidence.ToString(Newtonsoft.Json.Formatting.None)+Environment.NewLine);
                if(save)SavePairEvidence(directory,id,accepted?"accepted":"rejected",source,cutter,d,c);
            }
            return accepted;
        }

        // 候选原生面自交核对独立于显示网格；复用保存审计的原活动域和真实三维边证据。
        // 这里只加候选拒绝条件，不更改原 operands、守恒、修剪或工程长度门槛。
        const double ExactUvLimit=1e-10;
        static bool ExactFinite(double value)
        {return !Double.IsNaN(value)&&!Double.IsInfinity(value);}

        static bool ExactOnBoundary(BrepFace face,Point3d point,double limit)
        {
            if(face==null||!point.IsValid||!ExactFinite(limit)||limit<=0)return false;
            // 只查询原 Outer/Inner 引用的三维边；最近点只作候选，原 PointAt 距离才是正见证。
            foreach(int index in face.Loops.Where(loop=>loop.LoopType==BrepLoopType.Outer||loop.LoopType==BrepLoopType.Inner)
                .SelectMany(loop=>loop.Trims).Where(trim=>trim.Edge!=null).Select(trim=>trim.Edge.EdgeIndex).Distinct())
            {
                var edge=face.Brep.Edges[index];double parameter;
                if(!edge.ClosestPoint(point,out parameter)||!ExactFinite(parameter)
                    ||parameter<edge.Domain.Min||parameter>edge.Domain.Max)continue;
                var actual=edge.PointAt(parameter);double distance=actual.DistanceTo(point);
                if(actual.IsValid&&ExactFinite(distance)&&distance<=limit)return true;
            }
            return false;
        }

        static bool ExactBoxKnown(BoundingBox box)
        {
            return box.IsValid&&new[]{box.Min.X,box.Min.Y,box.Min.Z,box.Max.X,box.Max.Y,box.Max.Z}.All(ExactFinite);
        }
        static bool ExactBoxesOverlap(BoundingBox first,BoundingBox second,double limit)
        {
            return Math.Min(first.Max.X,second.Max.X)>=Math.Max(first.Min.X,second.Min.X)-limit
                &&Math.Min(first.Max.Y,second.Max.Y)>=Math.Max(first.Min.Y,second.Min.Y)-limit
                &&Math.Min(first.Max.Z,second.Max.Z)>=Math.Max(first.Min.Z,second.Min.Z)-limit;
        }
        static bool ExactFaceReject(string reason,int faceA,int faceB,double parameter,double length)
        {
            if(!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS")))
                Console.WriteLine("BOOLEAN_FACE_SELF_REJECT reason="+reason+" faceA="+faceA+" faceB="+faceB
                    +" parameter="+parameter.ToString("R",System.Globalization.CultureInfo.InvariantCulture)
                    +" length="+length.ToString("R",System.Globalization.CultureInfo.InvariantCulture));
            return false;
        }
        sealed class FaceEvidence : IDisposable
        {
            internal readonly BrepFace Face;internal readonly Surface Surface;
            readonly List<KeyValuePair<BrepLoopType,Curve>> loops=new List<KeyValuePair<BrepLoopType,Curve>>();
            readonly double limit;readonly List<Point2d> hints=new List<Point2d>();internal bool LoopsKnown=true;
            internal FaceEvidence(BrepFace face,double limit)
            {
                Face=face;this.limit=limit;Surface=face.UnderlyingSurface();bool outer=false;
                foreach(var loop in face.Loops)
                {
                    if(loop.LoopType==BrepLoopType.Unknown){LoopsKnown=false;continue;}
                    if(loop.LoopType!=BrepLoopType.Outer&&loop.LoopType!=BrepLoopType.Inner)continue;
                    var curve=loop.To2dCurve();loops.Add(new KeyValuePair<BrepLoopType,Curve>(loop.LoopType,curve));
                    if(curve==null||!curve.IsValid||!curve.IsClosed)LoopsKnown=false;
                    if(loop.LoopType==BrepLoopType.Outer)outer=true;
                    foreach(var trim in loop.Trims)foreach(double t in BoundaryParameters(trim))
                    {var uv=trim.PointAt(t);if(uv.IsValid)hints.Add(new Point2d(uv.X,uv.Y));}
                }
                LoopsKnown=LoopsKnown&&outer&&Surface!=null&&Surface.IsValid;
            }
            static double Domain(Surface surface,int axis,double value)
            {
                var d=surface.Domain(axis);if(!ExactFinite(value)||!d.IsValid||d.Length<=0)return Double.NaN;
                if(value>=d.Min&&value<=d.Max)return value;
                if(surface.IsPeriodic(axis))return d.Min+(value-d.Min)-Math.Floor((value-d.Min)/d.Length)*d.Length;
                return Math.Max(d.Min,Math.Min(d.Max,value));
            }
            bool Evaluate(double u,double v,out Point3d p,out Vector3d du,out Vector3d dv)
            {
                p=Point3d.Unset;du=dv=Vector3d.Unset;Vector3d[] der;
                return ExactFinite(u)&&ExactFinite(v)&&Surface.Evaluate(u,v,1,out p,out der)&&p.IsValid&&der!=null&&der.Length>=2
                    &&(du=der[0]).IsValid&&(dv=der[1]).IsValid;
            }
            bool Refine(Point3d target,double seedU,double seedV,out Point2d uv,out double distance)
            {
                uv=Point2d.Unset;distance=Double.NaN;double u=Domain(Surface,0,seedU),v=Domain(Surface,1,seedV);
                for(int iteration=0;iteration<40;iteration++)
                {
                    Point3d p;Vector3d du,dv;if(!Evaluate(u,v,out p,out du,out dv))return false;
                    var r=p-target;double old=r.SquareLength;if(!ExactFinite(old)||old<0)return false;
                    // 极点或精确端点也可以用原曲面点的实际三维距离直接证明。
                    if(old<=1e-24){uv=new Point2d(u,v);distance=Math.Sqrt(old);return true;}
                    double a=du*du,b=du*dv,c=dv*dv,det=a*c-b*b;
                    if(!ExactFinite(det)||a<=0||c<=0||det<=a*c*1e-14)return false;
                    double ru=-(r*du),rv=-(r*dv),su=(c*ru-b*rv)/det,sv=(a*rv-b*ru)/det;
                    if(!ExactFinite(su)||!ExactFinite(sv))return false;
                    if((du*su+dv*sv).Length<=1e-12){uv=new Point2d(u,v);distance=Math.Sqrt(old);return ExactFinite(distance);}
                    bool moved=false;
                    for(int step=0;step<18;step++)
                    {
                        double f=Math.Pow(.5,step),nu=Domain(Surface,0,u+f*su),nv=Domain(Surface,1,v+f*sv);
                        Point3d next;Vector3d x,y;if(!Evaluate(nu,nv,out next,out x,out y))continue;
                        double nextDistance=next.DistanceToSquared(target);if(!ExactFinite(nextDistance)||nextDistance<0||nextDistance>old+1e-26)continue;
                        if(next.DistanceTo(p)<=1e-13){uv=new Point2d(nu,nv);distance=Math.Sqrt(nextDistance);return ExactFinite(distance);}
                        u=nu;v=nv;moved=true;break;
                    }
                    // 停滞不等于几何失败；返回域内实际曲面点的距离上界，调用方仍按原限拒绝。
                    if(!moved){uv=new Point2d(u,v);distance=Math.Sqrt(old);return ExactFinite(distance);}
                }
                // 最后一次参数更新后重新求值，不能把旧距离与新参数混合。
                Point3d final;Vector3d finalU,finalV;
                if(!Evaluate(u,v,out final,out finalU,out finalV))return false;
                uv=new Point2d(u,v);distance=final.DistanceTo(target);return ExactFinite(distance);
            }
            internal bool Project(Point3d target,out Point2d uv,out double distance)
            {
                uv=Point2d.Unset;distance=Double.NaN;if(!target.IsValid||Surface==null)return false;
                double u,v;Point2d candidate;double d;
                if(Surface.ClosestPoint(target,out u,out v)&&Refine(target,u,v,out candidate,out d))
                {uv=candidate;distance=d;if(d<=limit)return true;}
                // 多种独立种子只帮助寻找真实数学点，不把参数映射误差当作几何距离。
                var seeds=new List<Point2d>(hints);
                for(int i=0;i<=4;i++)for(int j=0;j<=4;j++)seeds.Add(new Point2d(Surface.Domain(0).ParameterAt(i/4.0),Surface.Domain(1).ParameterAt(j/4.0)));
                foreach(var seed in seeds.Where(p=>p.IsValid).OrderBy(p=>Surface.PointAt(p.X,p.Y).DistanceToSquared(target)).Take(12))
                {
                    if(!Refine(target,seed.X,seed.Y,out candidate,out d))continue;
                    if(!ExactFinite(distance)||d<distance){uv=candidate;distance=d;}
                    if(distance<=limit)return true;
                }
                return uv.IsValid&&ExactFinite(distance);
            }
            bool Relation(double u,double v,out bool active)
            {
                active=false;if(!LoopsKnown||!ExactFinite(u)||!ExactFinite(v))return false;
                bool outer=false,outerBoundary=false,inner=false;
                foreach(var loop in loops)
                {
                    var relation=loop.Value.Contains(new Point3d(u,v,0),Plane.WorldXY,ExactUvLimit);
                    if(relation==PointContainment.Unset)return false;
                    if(loop.Key==BrepLoopType.Outer){outer|=relation==PointContainment.Inside;outerBoundary|=relation==PointContainment.Coincident;}
                    else inner|=relation==PointContainment.Inside;
                }
                active=(outer||outerBoundary)&&!inner;return true;
            }
            IEnumerable<double> Branches(int axis,double value)
            {
                yield return value;var d=Surface.Domain(axis);
                // 闭合不等于周期；只在真实 domain 两端读回几何相同后考虑端点分支。
                if(Surface.IsPeriodic(axis))
                {foreach(double n in new[]{value-d.Length,value+d.Length})if(n>=d.Min-ExactUvLimit&&n<=d.Max+ExactUvLimit)yield return Math.Max(d.Min,Math.Min(d.Max,n));}
                else if(Surface.IsClosed(axis))
                {if(Math.Abs(value-d.Min)<=ExactUvLimit)yield return d.Max;else if(Math.Abs(value-d.Max)<=ExactUvLimit)yield return d.Min;}
            }
            internal bool Active(Point3d point,out bool known)
            {
                known=false;if(!LoopsKnown)return false;Point2d uv;double distance;if(!Project(point,out uv,out distance)||distance>limit)return false;
                if(ExactOnBoundary(Face,point,limit)){known=LoopsKnown;return known;}
                bool allKnown=true;int verified=0;foreach(double u in Branches(0,uv.X))foreach(double v in Branches(1,uv.Y))
                {
                    var actual=Surface.PointAt(u,v);if(!actual.IsValid||actual.DistanceTo(point)>limit)continue;
                    verified++;
                    bool active;if(!Relation(u,v,out active)){allKnown=false;continue;}if(active){known=true;return true;}
                }
                known=verified>0&&allKnown&&LoopsKnown;return false;
            }
            public void Dispose(){foreach(var loop in loops)if(loop.Value!=null)loop.Value.Dispose();}
        }
        static bool ExactFacesConsistent(IEnumerable<Brep> parts,double tolerance)
        {
            if(parts==null||!ExactFinite(tolerance)||tolerance<=0)return false;
            var actualParts=parts.ToArray();
            if(!Closed(actualParts)||actualParts.Any(part=>!part.IsManifold))return false;
            double limit=Math.Min(tolerance,1e-7);
            try
            {
                foreach(var part in actualParts)using(var local=part.DuplicateBrep())
                {
                    if(local==null||!local.IsValid)return false;
                    var bounds=local.GetBoundingBox(true);if(!ExactBoxKnown(bounds))return false;
                    var center=bounds.Center;
                    // 与独立保存审计相同的局部数值坐标；只平移查询副本，不动待登记候选。
                    if(!center.IsValid||!local.Transform(Transform.Translation(-center.X,-center.Y,-center.Z)))return false;
                    var regions=new List<FaceEvidence>();
                    try
                    {
                        foreach(var face in local.Faces)regions.Add(new FaceEvidence(face,limit));
                        if(regions.Any(region=>!region.LoopsKnown))return ExactFaceReject("uv_loops_unknown",-1,-1,Double.NaN,Double.NaN);
                        for(int a=0;a<local.Faces.Count;a++)for(int b=a+1;b<local.Faces.Count;b++)
                        {
                            var firstFace=local.Faces[a];var secondFace=local.Faces[b];
                            var firstBox=firstFace.GetBoundingBox(true);var secondBox=secondFace.GetBoundingBox(true);
                            if(!ExactBoxKnown(firstBox)||!ExactBoxKnown(secondBox))return ExactFaceReject("face_bbox_unknown",a,b,Double.NaN,Double.NaN);
                            if(!ExactBoxesOverlap(firstBox,secondBox,limit))continue;
                            using(var first=firstFace.DuplicateFace(false))using(var second=secondFace.DuplicateFace(false))
                            {
                                if(first==null||second==null||!first.IsValid||!second.IsValid)return ExactFaceReject("single_face_unknown",a,b,Double.NaN,Double.NaN);
                                Curve[] curves=null;Point3d[] points=null;
                                try
                                {
                                    if(!Rhino.Geometry.Intersect.Intersection.BrepBrep(first,second,limit,out curves,out points))
                                        return ExactFaceReject("native_query_unknown",a,b,Double.NaN,Double.NaN);
                                    // 已知孤立点没有交线长度或重叠面积；未知归属仍拒绝。
                                    foreach(var point in points??new Point3d[0])
                                    {
                                        bool firstKnown,secondKnown;
                                        if(!point.IsValid)return ExactFaceReject("point_invalid",a,b,Double.NaN,0);
                                        regions[a].Active(point,out firstKnown);regions[b].Active(point,out secondKnown);
                                        if(!firstKnown||!secondKnown)return ExactFaceReject("point_activity_unknown",a,b,Double.NaN,0);
                                    }
                                    foreach(var curve in curves??new Curve[0])
                                    {
                                        if(curve==null||!curve.IsValid)return ExactFaceReject("curve_invalid",a,b,Double.NaN,Double.NaN);
                                        double length=curve.GetLength();
                                        if(!ExactFinite(length)||length<0)return ExactFaceReject("curve_length_unknown",a,b,Double.NaN,length);
                                        if(length<=tolerance)continue;
                                        bool contactKnown=false,contact=false;
                                        foreach(double parameter in BoundaryParameters(curve))
                                        {
                                            if(!ExactFinite(parameter)||parameter<curve.Domain.Min||parameter>curve.Domain.Max)
                                                return ExactFaceReject("curve_parameter_unknown",a,b,parameter,length);
                                            var point=curve.PointAt(parameter);bool firstKnown,secondKnown;
                                            if(!point.IsValid)return ExactFaceReject("curve_point_invalid",a,b,parameter,length);
                                            bool firstActive=regions[a].Active(point,out firstKnown),secondActive=regions[b].Active(point,out secondKnown);
                                            if(!firstKnown||!secondKnown)return ExactFaceReject("curve_activity_unknown",a,b,parameter,length);
                                            // 未修剪底面的延伸交线不属于两张原活动面，不据此误拒绝。
                                            if(!firstActive||!secondActive)continue;
                                            if(ExactOnBoundary(firstFace,point,limit)&&ExactOnBoundary(secondFace,point,limit))continue;
                                            // 接触证书只在原活动域已知之后使用；完整原面严格同侧，不能用角度豁免通用曲面。
                                            if(!contactKnown)
                                            {
                                                contact=NativeGeometry.PlanarContactCertificate(curve,firstFace,secondFace,limit)
                                                    ||NativeGeometry.PlanarContactCertificate(curve,secondFace,firstFace,limit);
                                                contactKnown=true;
                                            }
                                            if(!contact)return ExactFaceReject("active_face_interior_curve",a,b,parameter,length);
                                        }
                                    }
                                }
                                finally{if(curves!=null)foreach(var curve in curves)if(curve!=null)curve.Dispose();}
                            }
                        }
                    }
                    finally{foreach(var region in regions)region.Dispose();}
                }
                return true;
            }
            catch(Exception error)
            {
                return ExactFaceReject("native_or_activity_exception_"+error.GetType().Name,-1,-1,Double.NaN,Double.NaN);
            }
        }

        static void SavePairEvidence(string directory,long id,string state,Brep source,Brep cutter,Brep[] d,Brep[] c)
        {
            using(var file=new Rhino.FileIO.File3dm())
            {
                file.Settings.ModelUnitSystem=Rhino.UnitSystem.Meters;
                file.Objects.AddBrep(source,new Rhino.DocObjects.ObjectAttributes{Name="source"});
                file.Objects.AddBrep(cutter,new Rhino.DocObjects.ObjectAttributes{Name="subtract"});
                for(int i=0;i<d.Length;i++)file.Objects.AddBrep(d[i],new Rhino.DocObjects.ObjectAttributes{Name="difference_"+i});
                for(int i=0;i<c.Length;i++)file.Objects.AddBrep(c[i],new Rhino.DocObjects.ObjectAttributes{Name="common_"+i});
                file.Write(System.IO.Path.Combine(directory,"pair-"+id+"-"+state+".3dm"),8);
            }
        }

        internal static bool RequiresTrimPrecision(Brep source,Brep cutter)
        {return ClosedCurvedFace(source)||ClosedCurvedFace(cutter);}

        internal static bool AcceptPositiveCandidates(Brep source,Brep cutter,Brep[] difference,Brep[] common,double tolerance,double query)
        {
            // 仅在当次真实正量差交对登记前恢复候选，原operands/before和原四归属不改。
            double before=Volume(source),limit=Math.Max(1e-7,before*1e-7),linear=Math.Min(query,NativeGeometry.MeasurementLengthTolerance);
            return AcceptPair(source,cutter,difference,common,tolerance,linear,before,limit);
        }

        public static bool TryPair(Brep source,Brep cutter,double tolerance,out Brep[] difference,out Brep[] common)
        {
            difference=null;common=null;
            bool refineA=ClosedCurvedFace(source),refineB=ClosedCurvedFace(cutter);
            if(!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS")))
                Console.WriteLine("RECOVERY_INPUT refine_source="+refineA+" refine_cutter="+refineB);
            if(!refineA&&!refineB)return false;
            double before=Volume(source),limit=Math.Max(1e-7,before*1e-7);
            string diagnostic=Environment.GetEnvironmentVariable("QX_RECOVERY_DIAGNOSTICS");
            long pairId=DateTime.UtcNow.Ticks;
            if(!String.IsNullOrEmpty(diagnostic))
            {
                System.IO.Directory.CreateDirectory(diagnostic);
                using(var file=new Rhino.FileIO.File3dm())
                {
                    file.Settings.ModelUnitSystem=Rhino.UnitSystem.Meters;
                    file.Objects.AddBrep(source,new Rhino.DocObjects.ObjectAttributes{Name="source"});
                    file.Objects.AddBrep(cutter,new Rhino.DocObjects.ObjectAttributes{Name="subtract"});
                    file.Write(System.IO.Path.Combine(diagnostic,"recovery-"+pairId+".3dm"),8);
                }
            }
            var levels=new[]{1e-5,1e-6,1e-7,1e-8,1e-9}.Select(v=>Math.Min(v,tolerance)).Distinct().ToArray();
            foreach(double linear in levels)
            {
                Trace(diagnostic,"pair="+pairId+" raw start tolerance="+linear);
                var d=Brep.CreateBooleanDifference(source,cutter,linear);var c=Brep.CreateBooleanIntersection(source,cutter,linear);
                bool valid=AcceptPair(source,cutter,d,c,tolerance,linear,before,limit);
                Trace(diagnostic,"pair="+pairId+" raw end tolerance="+linear+" passed="+valid);
                if(valid){difference=d;common=c;return true;}Dispose(d);Dispose(c);
            }
            // 圆周四等分已存在，改用实际新增的精确结点；避免无效纵向高密搜索。
            foreach(var layout in new[]{Tuple.Create(32,8),Tuple.Create(64,8),Tuple.Create(128,8),Tuple.Create(128,16),Tuple.Create(128,32),Tuple.Create(256,32),Tuple.Create(512,32)})
            using(var a=refineA?InsertKnots(source,cutter,layout.Item1,layout.Item2,tolerance):source.DuplicateBrep())
            using(var b=refineB?InsertKnots(cutter,source,layout.Item1,layout.Item2,tolerance):cutter.DuplicateBrep())
            {
                if(a==null||b==null)continue;
                foreach(double linear in levels)
                {
                    Trace(diagnostic,"pair="+pairId+" knots start longitudinal="+layout.Item1+" circular="+layout.Item2+" tolerance="+linear);
                    var d=Brep.CreateBooleanDifference(a,b,linear);var c=Brep.CreateBooleanIntersection(a,b,linear);
                    bool valid=AcceptPair(source,cutter,d,c,tolerance,linear,before,limit);
                    Trace(diagnostic,"pair="+pairId+" knots end longitudinal="+layout.Item1+" circular="+layout.Item2+" tolerance="+linear+" passed="+valid);
                    if(!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS")))
                        Console.WriteLine("EXACT_KNOT_BOOLEAN count="+layout.Item1+" circular_count="+layout.Item2+" tolerance="+linear+" passed="+valid);
                    if(valid){difference=d;common=c;return true;}Dispose(d);Dispose(c);
                }
            }
            return false;
        }
    }
}
