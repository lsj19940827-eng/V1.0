// 原实体归属查询：先用真实活动面上的有向法向，再以原生横截射线处理歧义。
using System;
using System.Collections.Generic;
using Rhino.Geometry;
using Rhino.Geometry.Intersect;

namespace QxEarthwork.Rhino8
{
    internal sealed class NativeSolidMembership : IDisposable
    {
        const double UvTolerance=1e-10;
        readonly Brep container;
        readonly FaceRegion[] regions;
        readonly BoundingBox bounds;
        bool disposed;

        sealed class LoopRegion
        {
            internal BrepLoopType Type;
            internal Curve Curve;
        }
        sealed class FaceRegion
        {
            internal bool Valid=true;
            internal readonly List<LoopRegion> Loops=new List<LoopRegion>();
        }
        sealed class Crossing
        {
            internal double Parameter;
            internal Point3d Point;
            internal double NormalDot;
        }

        public NativeSolidMembership(Brep container)
        {
            if(container==null||!container.IsValid||!container.IsSolid
                ||container.SolidOrientation!=BrepSolidOrientation.Outward)
                throw new ArgumentException("归属查询要求有效、闭合、正向的原 Brep。","container");
            this.container=container;
            bounds=container.GetBoundingBox(true);
            regions=new FaceRegion[container.Faces.Count];
            try
            {
                foreach(var face in container.Faces)
                {
                    var region=new FaceRegion();regions[face.FaceIndex]=region;bool outer=false;
                    foreach(var loop in face.Loops)
                    {
                        if(loop.LoopType==BrepLoopType.Unknown){region.Valid=false;continue;}
                        // Slit 和面上曲线或点没有面积，不把它们解释成孔洞。
                        if(loop.LoopType!=BrepLoopType.Outer&&loop.LoopType!=BrepLoopType.Inner)continue;
                        var curve=loop.To2dCurve();
                        region.Loops.Add(new LoopRegion{Type=loop.LoopType,Curve=curve});
                        if(curve==null||!curve.IsValid||!curve.IsClosed)region.Valid=false;
                        if(loop.LoopType==BrepLoopType.Outer)outer=true;
                    }
                    if(!outer)region.Valid=false;
                }
            }
            catch{Dispose();throw;}
        }

        static bool Finite(double value)
        {return !Double.IsNaN(value)&&!Double.IsInfinity(value);}

        bool TrimRelation(int faceIndex,double u,double v,out PointContainment relation)
        {
            relation=PointContainment.Unset;
            if(faceIndex<0||faceIndex>=regions.Length||!Finite(u)||!Finite(v))return false;
            var region=regions[faceIndex];if(region==null||!region.Valid)return false;
            bool outerInside=false,outerBoundary=false,innerInside=false,innerBoundary=false;
            foreach(var loop in region.Loops)
            {
                var item=loop.Curve.Contains(new Point3d(u,v,0),Plane.WorldXY,UvTolerance);
                if(item==PointContainment.Unset)return false;
                if(loop.Type==BrepLoopType.Outer)
                {
                    if(item==PointContainment.Inside)outerInside=true;
                    if(item==PointContainment.Coincident)outerBoundary=true;
                }
                else
                {
                    if(item==PointContainment.Inside)innerInside=true;
                    if(item==PointContainment.Coincident)innerBoundary=true;
                }
            }
            if(innerInside){relation=PointContainment.Outside;return true;}
            if(outerInside&&!innerBoundary){relation=PointContainment.Inside;return true;}
            if((outerInside||outerBoundary)&&(outerBoundary||innerBoundary))
            {relation=PointContainment.Coincident;return true;}
            relation=PointContainment.Outside;return true;
        }

        bool FaceNormal(int faceIndex,double u,double v,out Vector3d normal)
        {
            normal=Vector3d.Unset;
            if(faceIndex<0||faceIndex>=container.Faces.Count)return false;
            var face=container.Faces[faceIndex];normal=face.UnderlyingSurface().NormalAt(u,v);
            // 面代理已处理方向；从底层曲面的自然法向开始，只按面方向反转一次。
            if(face.OrientationIsReversed)normal.Reverse();
            return normal.IsValid&&normal.Unitize()&&normal.IsValid;
        }

        bool TryNearest(Point3d p,double tolerance,out PointContainment relation)
        {
            relation=PointContainment.Unset;
            Point3d q;ComponentIndex component;double u,v;Vector3d unused;
            if(!container.ClosestPoint(p,out q,out component,out u,out v,0,out unused)||!q.IsValid)return false;
            double distance=p.DistanceTo(q);if(!Finite(distance))return false;
            // 这些更严格的数值条件只决定是否使用法向快速路径，不扩大三维容差。
            double precision=Math.Min(1e-10,tolerance*0.01);
            if(component.ComponentIndexType==ComponentIndexType.BrepEdge)
            {
                // 此分支 unused 实为边切向，不能用于判断内外。
                if(component.Index<0||component.Index>=container.Edges.Count||!Finite(u))return false;
                var edge=container.Edges[component.Index];
                if(u<edge.Domain.Min||u>edge.Domain.Max)return false;
                var actual=edge.PointAt(u);
                if(!actual.IsValid||actual.DistanceTo(q)>precision)return false;
                if(distance<=tolerance){relation=PointContainment.Coincident;return true;}
                return false;
            }
            if(component.ComponentIndexType!=ComponentIndexType.BrepFace)return false;
            PointContainment trim;
            if(!TrimRelation(component.Index,u,v,out trim)||trim==PointContainment.Outside)return false;
            var projected=container.Faces[component.Index].PointAt(u,v);
            if(!projected.IsValid||projected.DistanceTo(q)>precision)return false;
            // 已裁掉的底层面区域不能以距离接近零为由接受为边界。
            if(distance<=tolerance){relation=PointContainment.Coincident;return true;}
            if(trim!=PointContainment.Inside)return false;
            Vector3d normal;if(!FaceNormal(component.Index,u,v,out normal))return false;
            var offset=p-q;double signed=Vector3d.Multiply(offset,normal);
            if(!Finite(signed)||Math.Abs(signed)<=tolerance)return false;
            var tangential=offset-normal*signed;
            if(!tangential.IsValid||tangential.Length>precision)return false;
            relation=signed>0?PointContainment.Outside:PointContainment.Inside;return true;
        }

        bool TryBoundaryEdge(Point3d p,double tolerance,out PointContainment relation)
        {
            relation=PointContainment.Unset;
            if(disposed||!p.IsValid||!Finite(tolerance)||tolerance<=0||!bounds.IsValid)return false;
            // 最近实体查询可能选中已裁掉的底面；仅用原活动轮廓的三维边补充边界正见证。
            foreach(var edge in container.Edges)
            {
                bool boundary=false;
                foreach(int index in edge.TrimIndices())
                {
                    var trim=container.Trims[index];var loop=trim.Loop;var region=regions[trim.Face.FaceIndex];
                    if(region!=null&&region.Valid&&loop!=null
                        &&(loop.LoopType==BrepLoopType.Outer||loop.LoopType==BrepLoopType.Inner))
                    {boundary=true;break;}
                }
                if(!boundary)continue;
                double parameter;
                if(!edge.ClosestPoint(p,out parameter)||!Finite(parameter)
                    ||parameter<edge.Domain.Min||parameter>edge.Domain.Max)continue;
                // 查询只提供参数；读取原边实际点并加舍入余量，不扩大原三维归属容差。
                var actual=edge.PointAt(parameter);if(!actual.IsValid)continue;
                double distance=actual.DistanceTo(p);
                double magnitude=Math.Max(1,Math.Max(Math.Abs(p.X),Math.Max(Math.Abs(p.Y),Math.Abs(p.Z))));
                magnitude=Math.Max(magnitude,Math.Max(Math.Abs(actual.X),Math.Max(Math.Abs(actual.Y),Math.Abs(actual.Z))));
                double roundoff=64*2.2204460492503131e-16*magnitude+1e-12;
                if(Finite(distance)&&Finite(roundoff)&&distance+roundoff<=tolerance)
                {relation=PointContainment.Coincident;return true;}
            }
            return false;
        }

        bool TransverseHit(Point3d point,Vector3d direction,double tolerance,out double normalDot)
        {
            normalDot=0;Point3d q;ComponentIndex component;double u,v;Vector3d unused;
            if(!container.ClosestPoint(point,out q,out component,out u,out v,0,out unused)
                ||!q.IsValid||q.DistanceTo(point)>tolerance
                ||component.ComponentIndexType!=ComponentIndexType.BrepFace)return false;
            PointContainment trim;
            if(!TrimRelation(component.Index,u,v,out trim)||trim!=PointContainment.Inside)return false;
            var actual=container.Faces[component.Index].PointAt(u,v);
            if(!actual.IsValid||actual.DistanceTo(point)>tolerance)return false;
            // 几何边或顶点附近的交点不能按单一平滑面解释为一次横截。
            int[] faces,edges,vertices;
            container.FindCoincidentBrepComponents(point,tolerance,out faces,out edges,out vertices);
            if((edges!=null&&edges.Length>0)||(vertices!=null&&vertices.Length>0))return false;
            Vector3d normal;if(!FaceNormal(component.Index,u,v,out normal))return false;
            normalDot=Vector3d.Multiply(normal,direction);
            return Finite(normalDot)&&Math.Abs(normalDot)>1e-5;
        }

        bool TryRay(Point3d p,Vector3d direction,double length,double tolerance,out PointContainment relation)
        {
            relation=PointContainment.Unset;
            if(!direction.IsValid||!direction.Unitize())return false;
            var start=p-direction*length;var end=p+direction*length;
            if(!start.IsValid||!end.IsValid||bounds.Contains(start)||bounds.Contains(end))return false;
            double rayTolerance=Math.Min(1e-8,tolerance);
            Curve[] overlaps=null;Point3d[] points=null;
            try
            {
                using(var line=new LineCurve(start,end))
                {
                    // false 时仍可能带部分交点；不能把这些部分结果用于奇偶判定。
                    if(!Intersection.CurveBrep(line,container,rayTolerance,out overlaps,out points)
                        ||points==null||(overlaps!=null&&overlaps.Length>0))return false;
                }
                var hits=new List<Crossing>();
                foreach(var point in points)
                {
                    if(!point.IsValid)return false;
                    var offset=point-p;double parameter=Vector3d.Multiply(offset,direction);
                    if(!Finite(parameter)||parameter<=-length||parameter>=length
                        ||(offset-direction*parameter).Length>rayTolerance)return false;
                    double normalDot;
                    if(!TransverseHit(point,direction,rayTolerance,out normalDot))return false;
                    hits.Add(new Crossing{Parameter=parameter,Point=point,NormalDot=normalDot});
                }
                hits.Sort(delegate(Crossing a,Crossing b){return a.Parameter.CompareTo(b.Parameter);});
                var unique=new List<Crossing>();double duplicateTolerance=Math.Min(1e-10,rayTolerance*0.01);
                foreach(var hit in hits)
                {
                    if(unique.Count>0)
                    {
                        var previous=unique[unique.Count-1];double gap=hit.Parameter-previous.Parameter;
                        if(gap<=duplicateTolerance&&hit.Point.DistanceTo(previous.Point)<=duplicateTolerance)
                        {
                            if(hit.NormalDot*previous.NormalDot<=0)return false;
                            continue;
                        }
                        // 分不开的两个真实穿越事件是歧义，不能通过合并制造偶数结果。
                        if(gap<=2*rayTolerance)return false;
                    }
                    unique.Add(hit);
                }
                int positive=0,negative=0;bool near=false;
                foreach(var hit in unique)
                {
                    if(Math.Abs(hit.Parameter)<=tolerance)near=true;
                    else if(hit.Parameter>0)positive++;else negative++;
                }
                // 接近起点的穿越使半线奇偶不稳定；边界接受只走已核实的最近实体点。
                if(near)return false;
                if(positive%2!=negative%2)return false;
                relation=positive%2==1?PointContainment.Inside:PointContainment.Outside;return true;
            }
            finally{if(overlaps!=null)foreach(var curve in overlaps)if(curve!=null)curve.Dispose();}
        }

        public bool TryClassify(Point3d p,double tolerance,out PointContainment relation)
        {
            relation=PointContainment.Unset;
            if(disposed||!p.IsValid||!Finite(tolerance)||tolerance<=0||!bounds.IsValid)return false;
            if(TryNearest(p,tolerance,out relation))return true;
            if(TryBoundaryEdge(p,tolerance,out relation))return true;
            relation=PointContainment.Unset;
            double diagonal=bounds.Diagonal.Length;
            double length=p.DistanceTo(bounds.Center)+diagonal+Math.Max(1.0,diagonal*1e-6);
            if(!Finite(length)||length<=0)return false;
            // 非轴向方向避免固定的共面或接缝退化；至少两条独立有效线必须一致。
            var directions=new[]{new Vector3d(0.742,0.391,1),new Vector3d(1,0.537,0.283),
                new Vector3d(0.317,1,0.619),new Vector3d(1,-0.463,0.829),new Vector3d(-0.571,0.283,1)};
            PointContainment first=PointContainment.Unset;int valid=0;
            foreach(var direction in directions)
            {
                PointContainment answer;if(!TryRay(p,direction,length,tolerance,out answer))continue;
                if(valid>0&&answer!=first){relation=PointContainment.Unset;return false;}
                first=answer;valid++;
                if(valid>=2){relation=first;return true;}
            }
            relation=PointContainment.Unset;return false;
        }

        public void Dispose()
        {
            if(disposed)return;disposed=true;
            foreach(var region in regions)if(region!=null)
                foreach(var loop in region.Loops)if(loop.Curve!=null)loop.Curve.Dispose();
            // container 由调用方持有，本类只释放自己的二维轮廓缓存。
        }
    }
}
