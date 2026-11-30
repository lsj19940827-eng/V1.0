    // 恢复布尔候选的二维修剪；共享顶点、原曲面及拓扑连接保持不变。
using System;
using System.Collections.Generic;
using System.Linq;
using Rhino.Geometry;

namespace QxEarthwork.Rhino8
{
    internal static class NativeTrimRecovery
    {
        static bool Finite(double value)
        {return !Double.IsNaN(value)&&!Double.IsInfinity(value);}

        static bool Reject(string reason)
        {
            if(!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS")))
                Console.WriteLine("TRIM_RECOVERY_REJECT "+reason);
            return false;
        }

        static IEnumerable<double> Parameters(Curve curve)
        {
            var result=new SortedSet<double>();
            for(int i=0;i<=32;i++)result.Add(curve.Domain.ParameterAt(i/32.0));
            for(int span=0;span<curve.SpanCount;span++)
                for(int i=0;i<=4;i++)result.Add(curve.SpanDomain(span).ParameterAt(i/4.0));
            return result;
        }

        const double QueryScale=1000;

        static double QueryRoundoff(Curve curve)
        {
            double magnitude=curve.GetBoundingBox(true).GetCorners().Max(p=>Math.Max(Math.Abs(p.X),Math.Max(Math.Abs(p.Y),Math.Abs(p.Z))));
            using(var nurbs=curve.ToNurbsCurve())
                if(nurbs!=null)foreach(var cp in nurbs.Points)magnitude=Math.Max(magnitude,Math.Max(Math.Abs(cp.Location.X),Math.Max(Math.Abs(cp.Location.Y),Math.Abs(cp.Location.Z))));
            return 64*2.2204460492503131e-16*Math.Max(1,magnitude)+1e-12;
        }

        static Transform QueryTransform(Curve curve,out double roundoff)
        {
            var box=curve.GetBoundingBox(true);var center=box.Center;
            // 查询副本的坐标放大，不改变原几何；另加保守舍入余量，不扣减实际误差。
            roundoff=QueryRoundoff(curve);
            return Transform.Scale(Point3d.Origin,QueryScale)*Transform.Translation(-center.X,-center.Y,-center.Z);
        }

        static bool QueryPreserved(Curve original,Curve query,Transform transform,double roundoff)
        {
            Transform inverse;
            if(query==null||!query.IsValid||query.Domain!=original.Domain||!Finite(roundoff)||!transform.TryGetInverse(out inverse))return false;
            using(var a=original.ToNurbsCurve())using(var b=query.ToNurbsCurve())
            {
                if(a==null||b==null||a.Degree!=b.Degree||a.Points.Count!=b.Points.Count||a.Knots.Count!=b.Knots.Count)return false;
                for(int i=0;i<a.Knots.Count;i++)if(a.Knots[i]!=b.Knots[i])return false;
                for(int i=0;i<a.Points.Count;i++)
                {
                    var before=a.Points[i];var after=b.Points[i];var restored=after.Location;restored.Transform(inverse);
                    if(!Finite(before.Weight)||before.Weight<=0||before.Weight!=after.Weight||!restored.IsValid
                        ||restored.DistanceTo(before.Location)>roundoff)return false;
                }
            }
            return true;
        }

        static bool TrimDistanceCore(Curve curve,Surface surface,BrepEdge edge,double limit,Curve query,Transform transform,double roundoff)
        {
            foreach(double t in Parameters(curve))
            {
                var uv=curve.PointAt(t);double et;
                if(!uv.IsValid)return false;
                var point=surface.PointAt(uv.X,uv.Y);
                var target=point;if(query!=null)target.Transform(transform);
                if(!point.IsValid||!target.IsValid||!(query??edge).ClosestPoint(target,out et)||!edge.Domain.IncludesParameter(et))return false;
                // 参数读回原三维边后直接求米制距离，查询放大的副本不进入量算或布尔。
                double distance=point.DistanceTo(edge.PointAt(et));
                if(!Finite(distance)||distance+roundoff>limit)return false;
            }
            return true;
        }

        static bool TrimDistance(Curve curve,Surface surface,BrepEdge edge,double limit)
        {
            if(TrimDistanceCore(curve,surface,edge,limit,null,Transform.Identity,0))return true;
            double roundoff;var transform=QueryTransform(edge,out roundoff);
            using(var query=edge.DuplicateCurve())
                return query!=null&&query.IsValid&&query.Transform(transform)&&QueryPreserved(edge,query,transform,roundoff)
                    &&TrimDistanceCore(curve,surface,edge,limit,query,transform,roundoff);
        }

        static bool InDomain(Curve curve,Surface surface)
        {
            foreach(double t in Parameters(curve))
            {
                var uv=curve.PointAt(t);
                // 不将闭合曲面当成可任意平移的周期曲面，跨接缝未知分支直接拒绝。
                if(!uv.IsValid||uv.X<surface.Domain(0).Min-1e-10||uv.X>surface.Domain(0).Max+1e-10
                    ||uv.Y<surface.Domain(1).Min-1e-10||uv.Y>surface.Domain(1).Max+1e-10)return false;
            }
            return true;
        }

        static bool CoversEdge(Curve curve,Surface surface,BrepEdge edge,double limit)
        {
            // 对完整曲线双向校核，避免有限采样漏掉窄峰或未覆盖的三维交边。
            using(var expected=edge.DuplicateCurve())using(var lifted=surface.Pushup(curve,1e-9))
            {
                double maximum,ta,tb,minimum,sa,sb;
                if(expected==null||!expected.IsValid||lifted==null||!lifted.IsValid)return false;
                if(Curve.GetDistancesBetweenCurves(lifted,expected,1e-10,out maximum,out ta,out tb,out minimum,out sa,out sb)
                    &&Finite(maximum)&&Finite(minimum)&&maximum+1e-9<=limit)return true;
                double roundoff;var transform=QueryTransform(expected,out roundoff);
                roundoff=Math.Max(roundoff,QueryRoundoff(lifted));
                using(var queryEdge=expected.DuplicateCurve())using(var queryLift=lifted.DuplicateCurve())
                {
                    if(queryEdge==null||queryLift==null||!queryEdge.Transform(transform)||!queryLift.Transform(transform)
                        ||!QueryPreserved(expected,queryEdge,transform,roundoff*.5)||!QueryPreserved(lifted,queryLift,transform,roundoff*.5)
                        ||!Curve.GetDistancesBetweenCurves(queryLift,queryEdge,1e-10*QueryScale,out maximum,out ta,out tb,out minimum,out sa,out sb)
                        ||!Finite(maximum)||!Finite(minimum)||!lifted.Domain.IncludesParameter(ta)||!expected.Domain.IncludesParameter(tb))return false;
                    double direct=lifted.PointAt(ta).DistanceTo(expected.PointAt(tb));
                    return Finite(direct)&&Math.Max(maximum/QueryScale,direct)+roundoff+1e-9<=limit;
                }
            }
        }

        static double[] Basis(NurbsCurve curve,double parameter)
        {
            int count=curve.Points.Count,degree=curve.Degree;var knots=new double[curve.Knots.Count+2];knots[0]=curve.Knots[0];
            for(int i=0;i<curve.Knots.Count;i++)knots[i+1]=curve.Knots[i];knots[knots.Length-1]=curve.Knots[curve.Knots.Count-1];
            int span=parameter>=curve.Domain.Max?count-1:degree;
            if(parameter<curve.Domain.Max)while(span<count-1&&parameter>=knots[span+1])span++;
            var basis=new double[degree+1];var left=new double[degree+1];var right=new double[degree+1];basis[0]=1;
            for(int j=1;j<=degree;j++)
            {
                left[j]=parameter-knots[span+1-j];right[j]=knots[span+j]-parameter;double saved=0;
                for(int r=0;r<j;r++){double denominator=right[r+1]+left[j-r];double value=denominator==0?0:basis[r]/denominator;basis[r]=saved+right[r+1]*value;saved=left[j-r]*value;}basis[j]=saved;
            }
            var result=new double[count];double sum=0;
            for(int j=0;j<=degree;j++){int index=span-degree+j;double weight=curve.Points[index].Weight;if(!Finite(weight)||weight<=0)return null;result[index]=basis[j]*weight;sum+=result[index];}
            if(!Finite(sum)||sum<=0)return null;for(int i=0;i<count;i++)result[i]/=sum;return result;
        }

        static bool Solve(double[,] matrix,double[,] rhs)
        {
            int count=matrix.GetLength(0);
            for(int i=0;i<count;i++)
            {
                int pivot=i;for(int r=i+1;r<count;r++)if(Math.Abs(matrix[r,i])>Math.Abs(matrix[pivot,i]))pivot=r;
                if(!Finite(matrix[pivot,i])||Math.Abs(matrix[pivot,i])<1e-14)return false;
                if(pivot!=i){for(int c=i;c<count;c++){double value=matrix[i,c];matrix[i,c]=matrix[pivot,c];matrix[pivot,c]=value;}for(int c=0;c<2;c++){double value=rhs[i,c];rhs[i,c]=rhs[pivot,c];rhs[pivot,c]=value;}}
                for(int r=i+1;r<count;r++){double value=matrix[r,i]/matrix[i,i];if(value==0)continue;matrix[r,i]=0;for(int c=i+1;c<count;c++)matrix[r,c]-=value*matrix[i,c];for(int c=0;c<2;c++)rhs[r,c]-=value*rhs[i,c];}
            }
            for(int i=count-1;i>=0;i--)for(int k=0;k<2;k++){double value=rhs[i,k];for(int c=i+1;c<count;c++)value-=matrix[i,c]*rhs[c,k];rhs[i,k]=value/matrix[i,i];if(!Finite(rhs[i,k]))return false;}
            return true;
        }

        static Curve CorrectMapping(BrepTrim trim,Curve basis,int refinement,double limit)
        {
            var surface=trim.Face.UnderlyingSurface();var curve=basis.ToNurbsCurve();
            if(curve==null||!curve.IsValid||!curve.Knots.IsClampedStart||!curve.Knots.IsClampedEnd){if(curve!=null)curve.Dispose();return null;}
            for(int round=0;round<refinement;round++)
            {
                var values=new List<double>();for(int span=0;span<curve.SpanCount;span++)values.Add(curve.SpanDomain(span).ParameterAt(.5));
                foreach(double value in values)if(!curve.Knots.InsertKnot(value)){curve.Dispose();return null;}
            }
            int count=curve.Points.Count,degree=curve.Degree;if(count>8192){curve.Dispose();return null;}
            var matrix=new double[count,count];var rhs=new double[count,2];double roundoff;var transform=QueryTransform(trim.Edge,out roundoff);
            using(var query=trim.Edge.DuplicateCurve())
            {
                if(query==null||!query.Transform(transform)||!QueryPreserved(trim.Edge,query,transform,roundoff)){curve.Dispose();return null;}
                for(int i=0;i<count;i++)
                {
                    double parameter=0;for(int j=1;j<=degree;j++)parameter+=curve.Knots[i+j-1];parameter/=degree;
                    var values=Basis(curve,parameter);if(values==null){curve.Dispose();return null;}
                    for(int j=0;j<count;j++)matrix[i,j]=values[j];
                    // 原两端及二维接缝支路固定，仅校正内部同一原边的参数曲线。
                    if(i==0||i==count-1)continue;
                    var uv=curve.PointAt(parameter);var point=surface.PointAt(uv.X,uv.Y);var transformed=point;transformed.Transform(transform);double et,u,v,distance;
                    if(!point.IsValid||!query.ClosestPoint(transformed,out et)||!trim.Edge.Domain.IncludesParameter(et)
                        ||!NativeEdgeRecovery.Project(surface,trim.Edge.PointAt(et),out u,out v,out distance)
                        ||distance+roundoff>limit*.9
                        ||Math.Abs(u-uv.X)>surface.Domain(0).Length*1e-5||Math.Abs(v-uv.Y)>surface.Domain(1).Length*1e-5)
                    {curve.Dispose();return null;}
                    rhs[i,0]=u-uv.X;rhs[i,1]=v-uv.Y;
                }
            }
            if(!Solve(matrix,rhs)){curve.Dispose();return null;}
            for(int i=0;i<count;i++){var point=curve.Points[i];if(!curve.Points.SetPoint(i,new Point3d(point.Location.X+rhs[i,0],point.Location.Y+rhs[i,1],0),point.Weight)){curve.Dispose();return null;}}
            if(!curve.IsValid||curve.Domain!=basis.Domain||curve.PointAtStart.DistanceTo(basis.PointAtStart)>1e-12||curve.PointAtEnd.DistanceTo(basis.PointAtEnd)>1e-12)
            {curve.Dispose();return null;}return curve;
        }

        static bool MappingGuards(Curve curve,Surface surface,BrepTrim trim,double limit)
        {return curve!=null&&curve.IsValid&&curve.Domain==trim.Domain&&InDomain(curve,surface)&&Endpoints(curve,surface,trim,limit)
            &&TrimDistance(curve,surface,trim.Edge,limit)&&CoversEdge(curve,surface,trim.Edge,limit);}

        static bool Endpoints(Curve curve,Surface surface,BrepTrim trim,double limit)
        {
            var a=curve.PointAtStart;var b=curve.PointAtEnd;
            if(!a.IsValid||!b.IsValid)return false;
            var pa=surface.PointAt(a.X,a.Y);var pb=surface.PointAt(b.X,b.Y);
            double da=pa.DistanceTo(trim.StartVertex.Location),db=pb.DistanceTo(trim.EndVertex.Location);
            return pa.IsValid&&pb.IsValid&&Finite(da)&&Finite(db)&&da<=limit&&db<=limit;
        }

        static bool Repair(Brep part,double limit)
        {
            // 非流形候选继续拒绝，不更改接缝类型或删减未经整链证明的拓扑。
            if(part==null||part.Edges.Any(e=>e.TrimIndices().Length!=2))return Reject("topology");
            foreach(var edge in part.Edges)foreach(double t in Parameters(edge))
            {
                var point=edge.PointAt(t);
                foreach(int fi in edge.AdjacentFaces())
                {
                    var surface=part.Faces[fi].UnderlyingSurface();double u,v;
                    if(!point.IsValid||!surface.ClosestPoint(point,out u,out v))return false;
                    var projected=surface.PointAt(u,v);double distance=point.DistanceTo(projected);
                    if(!projected.IsValid||!Finite(distance)||distance>limit)return Reject("edge_surface edge="+edge.EdgeIndex+" face="+fi+" distance="+distance);
                }
            }
            bool changed=false;
            foreach(var trim in part.Trims)
            {
                if(trim.Edge==null){if(trim.TrimType!=BrepTrimType.Singular)return false;continue;}
                var surface=trim.Face.UnderlyingSurface();
                if(TrimDistance(trim,surface,trim.Edge,limit)&&CoversEdge(trim,surface,trim.Edge,limit))continue;
                // 合格的原接缝保持原样；不把非等参拟合曲线伪装成接缝。
                if(trim.TrimType==BrepTrimType.Seam)return Reject("unproved_seam trim="+trim.TrimIndex);
                var domain=trim.Domain;
                using(var edge=trim.Edge.DuplicateCurve())using(var curve=surface.Pullback(edge,1e-9))
                {
                    if(curve==null||!curve.IsValid||!curve.Domain.IsValid)return false;
                    if(trim.IsReversed()&&!curve.Reverse())return false;
                    curve.Domain=domain;
                    if(curve.Domain!=domain||!InDomain(curve,surface)||!Endpoints(curve,surface,trim,limit))return Reject("pullback_domain_endpoints trim="+trim.TrimIndex);
                    Curve corrected=null;
                    try
                    {
                        if(!MappingGuards(curve,surface,trim,limit))
                        {
                            foreach(int refinement in new[]{0,1,2,3})
                            {
                                var trial=CorrectMapping(trim,curve,refinement,limit);
                                if(MappingGuards(trial,surface,trim,limit)){corrected=trial;break;}
                                if(trial!=null)trial.Dispose();
                            }
                            if(corrected==null)return Reject("pullback_mapping trim="+trim.TrimIndex);
                        }
                        var actual=corrected??curve;
                        if(!trim.SetTrimCurve(part.AddTrimCurve(actual),domain)||trim.Domain!=domain||!Endpoints(trim,surface,trim,limit))return false;
                        // 端点不能判断闭合边方向，读回真实代理的内部参数映射。
                        foreach(double t in Parameters(actual))
                        {
                            var installed=trim.PointAt(t);var expected=actual.PointAt(t);double distance=installed.DistanceTo(expected);
                            if(!installed.IsValid||!expected.IsValid||!Finite(distance)||distance>1e-10)return false;
                        }
                    }
                    finally{if(corrected!=null)corrected.Dispose();}
                    changed=true;
                }
            }
            if(changed)
                // 只重算二维修剪缓存和类型；不移动几何、不重建边、不改变原边或顶点容差。
                part.SetTolerancesBoxesAndFlags(false,false,false,true,true,true,false,true);
            foreach(var trim in part.Trims)
                if(trim.Edge!=null&&!CoversEdge(trim,trim.Face.UnderlyingSurface(),trim.Edge,limit))
                    return Reject("final_bidirectional_curve trim="+trim.TrimIndex);
            foreach(var loop in part.Loops)
            {
                using(var curve=loop.To2dCurve())
                    if(curve==null||!curve.IsValid||!curve.IsClosed)return Reject("loop_closed loop="+loop.LoopIndex);
                for(int i=0;i<loop.Trims.Count;i++)
                {
                    var a=loop.Trims[i];var b=loop.Trims[(i+1)%loop.Trims.Count];
                    var ua=a.PointAtEnd;var ub=b.PointAtStart;
                    if(!ua.IsValid||!ub.IsValid)return false;
                    var pa=a.Face.PointAt(ua.X,ua.Y);var pb=b.Face.PointAt(ub.X,ub.Y);
                    double distance=pa.DistanceTo(pb);
                    if(!pa.IsValid||!pb.IsValid||!Finite(distance)||distance>limit)return false;
                }
            }
            return part.IsValid&&part.IsSolid&&part.IsManifold&&part.SolidOrientation==BrepSolidOrientation.Outward;
        }

        internal static bool Normalize(Brep[] parts,double tolerance)
        {
            return NormalizeCore(parts,tolerance,Math.Min(tolerance,NativeGeometry.MeasurementLengthTolerance));
        }

        internal static bool NormalizeForBoolean(Brep[] parts,double tolerance,double linear)
        {
            // 修剪恢复必须满足本轮严格归属精度；交边恢复仍保留调用方的原移动范围。
            double limit=Math.Min(Math.Min(tolerance,NativeGeometry.MeasurementLengthTolerance),linear);
            return NormalizeCore(parts,tolerance,limit);
        }

        static bool NormalizeCore(Brep[] parts,double tolerance,double limit)
        {
            if(parts==null||parts.Length==0)return false;
            foreach(var part in parts)if(!NativeEdgeRecovery.Refine(part,tolerance)||!Repair(part,limit))return false;
            return NativeBooleanRecovery.CurvedBoundaryConsistent(parts,tolerance);
        }
    }
}
