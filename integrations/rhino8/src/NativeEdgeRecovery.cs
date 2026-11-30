// 在候选原相邻曲面上恢复同一交支；不改动 source/cutter 的原曲面和输入。
using System;
using System.Collections.Generic;
using System.Linq;
using Rhino.Geometry;

namespace QxEarthwork.Rhino8
{
    internal static class NativeEdgeRecovery
    {
        static bool Finite(double value){return !Double.IsNaN(value)&&!Double.IsInfinity(value);}
        static double Dot(Vector3d a,Vector3d b){return a*b;}
        static bool Domain(Surface s,int axis,double value,out double actual)
        {
            actual=value;var domain=s.Domain(axis);
            if(value>=domain.Min&&value<=domain.Max)return true;
            if(!s.IsClosed(axis)||!s.IsPeriodic(axis))return false;
            actual=value-Math.Floor((value-domain.Min)/domain.Length)*domain.Length;
            return Finite(actual);
        }
        static bool Evaluate(Surface surface,double u,double v,out Point3d point,out Vector3d du,out Vector3d dv)
        {
            point=Point3d.Unset;du=dv=Vector3d.Unset;double a,b;Vector3d[] derivatives;
            if(!Domain(surface,0,u,out a)||!Domain(surface,1,v,out b)
                ||!surface.Evaluate(a,b,1,out point,out derivatives)||derivatives==null||derivatives.Length<2||!point.IsValid)return false;
            du=derivatives[0];dv=derivatives[1];return du.IsValid&&dv.IsValid;
        }
        static bool Solve(double[,] matrix,double[] rhs,out double[] result)
        {
            int n=rhs.Length;var a=(double[,])matrix.Clone();var b=(double[])rhs.Clone();var scale=new double[n];result=null;
            for(int c=0;c<n;c++)
            {
                for(int r=0;r<n;r++)scale[c]=Math.Max(scale[c],Math.Abs(a[r,c]));
                if(!Finite(scale[c])||scale[c]<1e-15)return false;
                for(int r=0;r<n;r++)a[r,c]/=scale[c];
            }
            for(int c=0;c<n;c++)
            {
                int pivot=c;for(int r=c+1;r<n;r++)if(Math.Abs(a[r,c])>Math.Abs(a[pivot,c]))pivot=r;
                if(Math.Abs(a[pivot,c])<1e-12)return false;
                if(pivot!=c)
                {
                    for(int k=c;k<n;k++){double swap=a[c,k];a[c,k]=a[pivot,k];a[pivot,k]=swap;}
                    double swapValue=b[c];b[c]=b[pivot];b[pivot]=swapValue;
                }
                double divisor=a[c,c];for(int k=c;k<n;k++)a[c,k]/=divisor;b[c]/=divisor;
                for(int r=0;r<n;r++)if(r!=c)
                {double factor=a[r,c];for(int k=c;k<n;k++)a[r,k]-=factor*a[c,k];b[r]-=factor*b[c];}
            }
            result=new double[n];for(int c=0;c<n;c++){result[c]=b[c]/scale[c];if(!Finite(result[c]))return false;}
            return true;
        }
        internal static bool Project(Surface surface,Point3d point,out double u,out double v,out double distance)
        {
            u=v=distance=Double.NaN;if(!point.IsValid||!surface.ClosestPoint(point,out u,out v))return false;
            for(int iteration=0;iteration<30;iteration++)
            {
                Point3d q;Vector3d du,dv;if(!Evaluate(surface,u,v,out q,out du,out dv))return false;
                var residual=q-point;double[] step;
                if(!Solve(new[,]{{Dot(du,du),Dot(du,dv)},{Dot(du,dv),Dot(dv,dv)}},new[]{-Dot(residual,du),-Dot(residual,dv)},out step))return false;
                if((du*step[0]+dv*step[1]).Length<=1e-12){distance=q.DistanceTo(point);return Finite(distance);}
                bool accepted=false;
                for(int trial=0;trial<16;trial++)
                {
                    double fraction=Math.Pow(.5,trial);Point3d next;Vector3d a,b;
                    if(Evaluate(surface,u+fraction*step[0],v+fraction*step[1],out next,out a,out b)
                        &&next.DistanceToSquared(point)<=residual.SquareLength+1e-24)
                    {u+=fraction*step[0];v+=fraction*step[1];accepted=true;break;}
                }
                // 投影仅提供有效曲面点及距离上界；调用者另行检查交点残差或严格距离。
                // 数值停滞不等于曲面求值失败，不能因此丢弃仍有效的初始化参数。
                if(!accepted){distance=q.DistanceTo(point);return Finite(distance);}
            }
            // 最后一轮可能已经更新参数，必须重算当前点，不能复用更新前的距离。
            Point3d witness;Vector3d witnessDu,witnessDv;
            if(!Evaluate(surface,u,v,out witness,out witnessDu,out witnessDv))return false;
            distance=witness.DistanceTo(point);return Finite(distance);
        }
        static bool IntersectionPoint(Surface a,Surface b,Point3d seed,Vector3d tangent,double movementLimit,out Point3d point,out Point2d uv)
        {
            point=Point3d.Unset;uv=Point2d.Unset;if(!tangent.Unitize())return false;
            double ua,va,ub,vb,da,db;
            if(!Project(a,seed,out ua,out va,out da)||!Project(b,seed,out ub,out vb,out db))return false;
            var x=new[]{ua,va,ub,vb};
            for(int iteration=0;iteration<40;iteration++)
            {
                Point3d pa,pb;Vector3d au,av,bu,bv;
                if(!Evaluate(a,x[0],x[1],out pa,out au,out av)||!Evaluate(b,x[2],x[3],out pb,out bu,out bv))return false;
                var na=Vector3d.CrossProduct(au,av);var nb=Vector3d.CrossProduct(bu,bv);
                if(!na.Unitize()||!nb.Unitize()||Vector3d.CrossProduct(na,nb).Length<1e-5)return false;
                var delta=pa-pb;double plane=Dot(tangent,pa-seed),residual=Math.Max(delta.Length,Math.Abs(plane));
                if(residual<=1e-11)
                {point=pa;uv=new Point2d(x[0],x[1]);return point.DistanceTo(seed)<=movementLimit;}
                var jacobian=new[,]{{au.X,av.X,-bu.X,-bv.X},{au.Y,av.Y,-bu.Y,-bv.Y},{au.Z,av.Z,-bu.Z,-bv.Z},{Dot(tangent,au),Dot(tangent,av),0.0,0.0}};
                double[] step;if(!Solve(jacobian,new[]{-delta.X,-delta.Y,-delta.Z,-plane},out step))return false;
                bool accepted=false;
                for(int trial=0;trial<16;trial++)
                {
                    double fraction=Math.Pow(.5,trial);var y=x.Select((value,index)=>value+fraction*step[index]).ToArray();
                    Point3d qa,qb;Vector3d qu,qv,ru,rv;
                    if(!Evaluate(a,y[0],y[1],out qa,out qu,out qv)||!Evaluate(b,y[2],y[3],out qb,out ru,out rv))continue;
                    if(Math.Max(qa.DistanceTo(qb),Math.Abs(Dot(tangent,qa-seed)))<residual){x=y;accepted=true;break;}
                }
                if(!accepted)return false;
            }
            return false;
        }
        static IEnumerable<double> Parameters(Curve curve,int subdivision,bool audit)
        {
            var values=new SortedSet<double>();int uniform=(audit?1024:128*subdivision),perSpan=(audit?16:8*subdivision);
            for(int i=0;i<=uniform;i++)values.Add(curve.Domain.ParameterAt(i/(double)uniform));
            for(int span=0;span<curve.SpanCount;span++)for(int i=0;i<=perSpan;i++)values.Add(curve.SpanDomain(span).ParameterAt(i/(double)perSpan));
            return values;
        }
        static bool Accurate(Curve curve,Surface a,Surface b,Curve old,double limit,double movementLimit)
        {
            foreach(double t in Parameters(curve,1,true))
            {
                var point=curve.PointAt(t);double u,v,da,db,ot;
                if(!point.IsValid||!Project(a,point,out u,out v,out da)||!Project(b,point,out u,out v,out db)
                    ||da>limit||db>limit||!old.ClosestPoint(point,out ot)||point.DistanceTo(old.PointAt(ot))>movementLimit)return false;
            }
            return true;
        }
        internal static bool Refine(Brep part,double tolerance)
        {
            if(part==null||!part.IsValid||!part.IsSolid||!part.IsManifold)return false;
            double limit=Math.Min(1e-8,tolerance*.1),vertexLimit=Math.Min(1e-7,tolerance);
            foreach(var edge in part.Edges)
            {
                var faces=edge.AdjacentFaces().Distinct().ToArray();
                if(faces.Length!=2)continue;
                if(!faces.Any(i=>!part.Faces[i].IsPlanar(1e-8)&&(part.Faces[i].IsClosed(0)||part.Faces[i].IsClosed(1))))continue;
                // 已达到严格余量的原边保持不动；只恢复实际偏离原相邻面的候选边。
                bool needs=false;
                foreach(double t in Parameters(edge,1,false))
                {
                    foreach(int fi in faces)
                    {
                        var point=edge.PointAt(t);double u,v;var surface=part.Faces[fi].UnderlyingSurface();
                        if(!surface.ClosestPoint(point,out u,out v))return false;
                        double distance=point.DistanceTo(surface.PointAt(u,v));
                        if(!Finite(distance))return false;if(distance>limit){needs=true;break;}
                    }
                    if(needs)break;
                }
                if(!needs)continue;
                int first=part.Faces[faces[0]].IsPlanar(1e-8)?faces[0]:faces[1],second=faces.First(i=>i!=first);
                var a=part.Faces[first].UnderlyingSurface();var b=part.Faces[second].UnderlyingSurface();bool installed=false;
                using(var old=edge.DuplicateCurve())foreach(int subdivision in new[]{1,2,4,8})
                {
                    var points=new List<Point2d>();Point3d firstPoint=Point3d.Unset,last=Point3d.Unset;bool solved=true;
                    foreach(double t in Parameters(old,subdivision,false))
                    {
                        Point3d point;Point2d uv;
                        if(!IntersectionPoint(a,b,old.PointAt(t),old.TangentAt(t),tolerance,out point,out uv)){solved=false;break;}
                        if(last.IsValid&&last.DistanceTo(point)<1e-12)continue;
                        if(!firstPoint.IsValid)firstPoint=point;points.Add(uv);last=point;
                    }
                    if(!solved)continue;
                    bool closed=old.IsClosed;
                    if(!firstPoint.IsValid||!last.IsValid
                        ||firstPoint.DistanceTo(edge.StartVertex.Location)>vertexLimit
                        ||last.DistanceTo(edge.EndVertex.Location)>vertexLimit
                        ||(closed&&firstPoint.DistanceTo(last)>vertexLimit))continue;
                    // 覆盖空间模式要求保留原求解末点；删末点会把闭合交线变成开放曲线。
                    // 保留有序 UV 与真实末点，不自动改用最短周期绕行或替换共享顶点。
                    using(var curve=a.InterpolatedCurveOnSurfaceUV(points,1e-10,closed,1))
                    {
                        if(curve==null||!curve.IsValid||curve.IsClosed!=closed||!Accurate(curve,a,b,old,limit,tolerance)
                            ||curve.PointAtStart.DistanceTo(edge.StartVertex.Location)>vertexLimit
                            ||curve.PointAtEnd.DistanceTo(edge.EndVertex.Location)>vertexLimit)continue;
                        var domain=edge.Domain;curve.Domain=domain;
                        if(curve.Domain!=domain||!edge.SetEdgeCurve(part.AddEdgeCurve(curve),domain))return false;
                        foreach(double t in Parameters(curve,1,false))
                            if(edge.PointAt(t).DistanceTo(curve.PointAt(t))>1e-10)return false;
                        installed=true;
                        if(!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS")))
                            Console.WriteLine("EDGE_INTERSECTION_RECOVERED edge="+edge.EdgeIndex+" subdivision="+subdivision+" points="+points.Count);
                        break;
                    }
                }
                if(!installed)return false;
            }
            return true;
        }
    }
}
