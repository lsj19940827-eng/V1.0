// 恢复原生断面裁剪遗漏的原曲面分支；不改输入、不凭开口端点补线，按调用方几何容差验收。
using System;
using System.Collections.Generic;
using System.Linq;
using Rhino.Geometry;
using Rhino.Geometry.Intersect;

namespace QxEarthwork.Rhino8
{
    internal static class NativeSectionRecovery
    {
        sealed class Root
        {
            internal int Edge;
            internal double Parameter;
            internal Point3d Point;
        }
        static bool Finite(double value){return !Double.IsNaN(value)&&!Double.IsInfinity(value);}
        static bool Reject(string stage)
        {
            // 仅在已有断面诊断开关开启时记录拒绝位置，不增加几何查询或改变返回值。
            if(!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("QX_SECTION_DIAGNOSTICS")))
                Console.WriteLine("SECTION_RECOVERY_REJECT stage="+stage);
            return false;
        }
        static void TraceCurve(string role,int face,Curve curve)
        {
            if(String.IsNullOrEmpty(Environment.GetEnvironmentVariable("QX_SECTION_DIAGNOSTICS")))return;
            Console.WriteLine("SECTION_RECOVERY_CURVE "+Newtonsoft.Json.JsonConvert.SerializeObject(new{role=role,face=face,valid=curve.IsValid,closed=curve.IsClosed,length=curve.GetLength(),domain=new[]{curve.Domain.Min,curve.Domain.Max},start=new[]{curve.PointAtStart.X,curve.PointAtStart.Y,curve.PointAtStart.Z},end=new[]{curve.PointAtEnd.X,curve.PointAtEnd.Y,curve.PointAtEnd.Z},gap=curve.PointAtStart.DistanceTo(curve.PointAtEnd)}));
        }
        static void TraceRecovery(Brep exact,Plane plane,double tolerance,IEnumerable<Curve> fragments,IEnumerable<Curve> joined)
        {
            string directory=Environment.GetEnvironmentVariable("QX_SECTION_DIAGNOSTICS");if(String.IsNullOrEmpty(directory))return;
            try
            {
                System.IO.Directory.CreateDirectory(directory);string path=System.IO.Path.Combine(directory,"recovery-"+DateTime.UtcNow.Ticks+".3dm");
                using(var file=new Rhino.FileIO.File3dm())
                {
                    file.Objects.AddBrep(exact,new Rhino.DocObjects.ObjectAttributes{Name="section_source"});
                    foreach(var curve in fragments)file.Objects.AddCurve(curve,new Rhino.DocObjects.ObjectAttributes{Name="recovery_fragment"});
                    foreach(var curve in joined)file.Objects.AddCurve(curve,new Rhino.DocObjects.ObjectAttributes{Name="recovery_joined"});
                    var culture=System.Globalization.CultureInfo.InvariantCulture;
                    file.Strings.SetString("plane_origin",String.Format(culture,"{0:G17},{1:G17},{2:G17}",plane.Origin.X,plane.Origin.Y,plane.Origin.Z));
                    file.Strings.SetString("plane_normal",String.Format(culture,"{0:G17},{1:G17},{2:G17}",plane.Normal.X,plane.Normal.Y,plane.Normal.Z));file.Strings.SetString("tolerance",tolerance.ToString("R",culture));file.Write(path,8);
                }
                Console.WriteLine("SECTION_RECOVERY_EVIDENCE saved="+path);
            }
            catch(Exception error){Console.WriteLine("SECTION_RECOVERY_DIAGNOSTIC_EXCEPTION "+error.Message);}
        }
        static void Dispose(IEnumerable<Curve> curves){if(curves!=null)foreach(var curve in curves)if(curve!=null)curve.Dispose();}
        static bool Evaluate(Surface surface,double u,double v,out Point3d point,out Vector3d du,out Vector3d dv)
        {
            point=Point3d.Unset;du=dv=Vector3d.Unset;Vector3d[] derivatives;
            if(!Finite(u)||!Finite(v)||!surface.Domain(0).IncludesParameter(u)||!surface.Domain(1).IncludesParameter(v)
                ||!surface.Evaluate(u,v,1,out point,out derivatives)||derivatives==null||derivatives.Length<2||!point.IsValid)return Reject("Evaluate:31");
            du=derivatives[0];dv=derivatives[1];return du.IsValid&&dv.IsValid;
        }
        static bool Project(Surface surface,Point3d seed,out double distance)
        {
            distance=Double.NaN;double u,v;if(!seed.IsValid||!surface.ClosestPoint(seed,out u,out v))return Reject("Project:36");
            for(int i=0;i<30;i++)
            {
                Point3d p;Vector3d du,dv;if(!Evaluate(surface,u,v,out p,out du,out dv))return Reject("Project:39");var r=p-seed;
                double a=du*du,b=du*dv,d=dv*dv,scale=Math.Max(Math.Abs(a),Math.Max(Math.Abs(b),Math.Abs(d)));if(!Finite(scale)||scale<=1e-30)return Reject("Project:40");
                a/=scale;b/=scale;d/=scale;double x=-(r*du)/scale,y=-(r*dv)/scale,det=a*d-b*b;if(!Finite(det)||Math.Abs(det)<=1e-15)return Reject("Project:41");
                double su=(d*x-b*y)/det,sv=(a*y-b*x)/det;if(!Finite(su)||!Finite(sv))return Reject("Project:42");
                if((du*su+dv*sv).Length<=1e-12){distance=p.DistanceTo(seed);return Finite(distance);}
                bool accepted=false;for(int trial=0;trial<16;trial++)
                {
                    double f=Math.Pow(.5,trial);Point3d q;Vector3d qu,qv;
                    if(Evaluate(surface,u+f*su,v+f*sv,out q,out qu,out qv)&&q.DistanceToSquared(seed)<=r.SquareLength+1e-24){u+=f*su;v+=f*sv;accepted=true;break;}
                }
                if(!accepted){distance=p.DistanceTo(seed);return Finite(distance);}
            }
            Point3d last;Vector3d lu,lv;if(!Evaluate(surface,u,v,out last,out lu,out lv))return Reject("Project:51");distance=last.DistanceTo(seed);return Finite(distance);
        }
        const double EdgeRootTolerance=1e-10;
        const double EdgeQueryScale=1000;
        static bool PointRootIdentity(BrepEdge edge,Plane plane,IntersectionEvent item,double roundoff,out Point3d point)
        {
            // 原生 POINT 仍须在原边参数及原平面上读回；近切时事件类别不等于已达到请求精度。
            point=Point3d.Unset;
            if(edge==null||!edge.IsValid||!plane.IsValid||!Finite(roundoff)||roundoff<0
                ||!item.IsPoint||item.IsOverlap||!item.PointA.IsValid||!Finite(item.ParameterA)||!edge.Domain.IncludesParameter(item.ParameterA))return false;
            point=edge.PointAt(item.ParameterA);double height=plane.DistanceTo(point),eventHeight=plane.DistanceTo(item.PointA),distance=point.DistanceTo(item.PointA);
            return point.IsValid&&Finite(height)&&Finite(eventHeight)&&Finite(distance)
                &&Math.Abs(height)+roundoff<=EdgeRootTolerance&&Math.Abs(eventHeight)+roundoff<=EdgeRootTolerance&&distance+roundoff<=EdgeRootTolerance;
        }
        static bool NoncoincidentOverlap(BrepEdge edge,Plane plane,IntersectionEvent item,double roundoff)
        {
            // 只重查误分类的近切区间；真正或无法排除的共面解析分段仍然拒绝。
            var interval=item.OverlapA;
            if(!interval.IsValid||!Finite(interval.Min)||!Finite(interval.Max)||interval.Min>=interval.Max
                ||!edge.Domain.IncludesParameter(interval.Min)||!edge.Domain.IncludesParameter(interval.Max))return false;
            using(var part=edge.Trim(interval))using(var nurbs=part==null?null:part.ToNurbsCurve())
            {
                if(part==null||!part.IsValid||nurbs==null||!nurbs.IsValid||nurbs.SpanCount==0
                    ||part.Domain.Min!=interval.Min||part.Domain.Max!=interval.Max||nurbs.Domain.Min!=interval.Min||nurbs.Domain.Max!=interval.Max)return false;
                for(int span=0;span<nurbs.SpanCount;span++)
                {
                    var spanDomain=nurbs.SpanDomain(span);
                    using(var piece=nurbs.Trim(spanDomain))using(var single=piece==null?null:piece.ToNurbsCurve())
                    {
                    if(piece==null||!piece.IsValid||single==null||!single.IsValid||single.SpanCount!=1
                        ||piece.Domain.Min!=spanDomain.Min||piece.Domain.Max!=spanDomain.Max||single.Domain.Min!=spanDomain.Min||single.Domain.Max!=spanDomain.Max)return false;bool nonzero=false;
                    foreach(var cp in single.Points)
                    {
                        double height=plane.DistanceTo(cp.Location);
                        if(!cp.Location.IsValid||!Finite(cp.Weight)||cp.Weight<=0||!Finite(height))return false;
                        if(Math.Abs(height)>EdgeRootTolerance+roundoff)nonzero=true;
                    }
                    if(!nonzero)return false;bool witness=false;
                    // 凸包外的控制点不能单独证明实际曲线离面；必须有原边 PointAt 的真实离面正见证。
                    for(int sample=0;sample<=16;sample++)
                    {
                        double parameter=single.Domain.ParameterAt(sample/16.0);if(!edge.Domain.IncludesParameter(parameter))return false;
                        var point=edge.PointAt(parameter);var represented=single.PointAt(parameter);
                        if(!point.IsValid||!represented.IsValid)return false;
                        if(point.DistanceTo(represented)<=roundoff*.5&&Math.Abs(plane.DistanceTo(point))>EdgeRootTolerance+roundoff)witness=true;
                    }
                    if(!witness)return false;
                    }
                }
            }
            return true;
        }
        static bool QuerySpanPointRoots(BrepEdge edge,NurbsCurve sourceNurbs,Curve query,Plane plane,Plane queryPlane,Transform inverse,double roundoff,out List<Root> roots)
        {
            roots=new List<Root>();double covered=edge.Domain.Min;var rootSpans=new Dictionary<double,int>();
            if(sourceNurbs.Domain!=edge.Domain||sourceNurbs.SpanCount==0)return false;
            // 原整边误报重叠时，查询全部原参数分段；单侧正权凸包只能排除该完整分段，不能用粗重叠端点补根。
            for(int span=0;span<sourceNurbs.SpanCount;span++)
            {
                var interval=sourceNurbs.SpanDomain(span);
                if(!interval.IsValid||!Finite(interval.Min)||!Finite(interval.Max)||interval.Min!=covered||interval.Min>=interval.Max||interval.Max>edge.Domain.Max)return false;
                covered=interval.Max;
                using(var originalPiece=edge.Trim(interval))using(var piece=query.Trim(interval))
                using(var single=originalPiece==null?null:originalPiece.ToNurbsCurve())
                using(var queryNurbs=piece==null?null:piece.ToNurbsCurve())
                {
                    if(originalPiece==null||piece==null||single==null||queryNurbs==null||!originalPiece.IsValid||!piece.IsValid||!single.IsValid||!queryNurbs.IsValid
                        ||originalPiece.Domain!=interval||piece.Domain!=interval||single.Domain!=interval||queryNurbs.Domain!=interval||single.SpanCount!=1||queryNurbs.SpanCount!=1
                        ||single.Points.Count!=single.Degree+1||single.Knots.Count!=2*single.Degree||!CurveQueryPreserved(originalPiece,piece,inverse,roundoff))return false;
                    for(int knot=0;knot<single.Knots.Count;knot++)if(single.Knots[knot]!=(knot<single.Degree?interval.Min:interval.Max))return false;
                    bool positive=true,negative=true;
                    for(int index=0;index<single.Points.Count;index++)
                    {
                        var cp=single.Points[index];var queryCp=queryNurbs.Points[index];double height=plane.DistanceTo(cp.Location);
                        if(!cp.Location.IsValid||!Finite(cp.Weight)||cp.Weight<=0||!Finite(height)
                            ||Math.Abs(queryPlane.DistanceTo(queryCp.Location)/EdgeQueryScale-height)>roundoff*.5)return false;
                        positive&=height>EdgeRootTolerance+roundoff;negative&=height<-EdgeRootTolerance-roundoff;
                    }
                    if(positive||negative)continue;
                    var start=edge.PointAt(interval.Min);var end=edge.PointAt(interval.Max);
                    double startHeight=plane.DistanceTo(start),endHeight=plane.DistanceTo(end);
                    if(!start.IsValid||!end.IsValid||!Finite(startHeight)||!Finite(endHeight))return false;
                    bool crossing=(startHeight>roundoff&&endHeight<-roundoff)||(startHeight<-roundoff&&endHeight>roundoff);
                    using(var events=Intersection.CurvePlane(piece,queryPlane,EdgeRootTolerance*EdgeQueryScale))
                    {
                        // 原端点严格异号已证明有交点；空查询不能覆盖这一原几何正见证。
                        if(events==null||events.Count==0){if(crossing)return false;continue;}
                        foreach(var item in events)
                        {
                            double parameter=item.ParameterA;
                            if(!item.IsPoint||item.IsOverlap||!item.PointA.IsValid||!Finite(parameter)||!interval.IncludesParameter(parameter))return false;
                            var point=edge.PointAt(parameter);var represented=originalPiece.PointAt(parameter);var restored=item.PointA;restored.Transform(inverse);
                            if(!point.IsValid||!represented.IsValid||!restored.IsValid||point.DistanceTo(represented)>roundoff*.5||restored.DistanceTo(point)>roundoff
                                ||Math.Abs(plane.DistanceTo(point))+roundoff>EdgeRootTolerance)return false;
                            var duplicate=roots.Where(root=>root.Parameter==parameter).ToArray();
                            if(duplicate.Length>0)
                            {
                                // 相邻原分段只复用准确的共有结点参数；不同参数的近根不按空间距离合并。
                                if(duplicate.Length!=1||parameter!=interval.Min||duplicate[0].Point!=point||rootSpans[parameter]!=span-1)return false;
                                rootSpans[parameter]=span;
                                continue;
                            }
                            roots.Add(new Root{Edge=edge.EdgeIndex,Parameter=parameter,Point=point});
                            rootSpans.Add(parameter,span);
                        }
                    }
                }
            }
            return covered==edge.Domain.Max&&roots.Count>0;
        }
        static bool QueryPointRoots(BrepEdge edge,Plane plane,CurveIntersections original,out List<Root> roots)
        {
            roots=new List<Root>();
            using(var query=edge.DuplicateCurve())using(var sourceNurbs=edge.ToNurbsCurve())
            {
                if(query==null||sourceNurbs==null||!query.IsValid||!sourceNurbs.IsValid||!plane.IsValid)return false;
                var box=edge.GetBoundingBox(true);if(!box.IsValid)return false;var center=box.Center;double magnitude=Math.Max(1,plane.Origin.DistanceTo(Point3d.Origin));
                foreach(var cp in sourceNurbs.Points)
                {
                    if(!cp.Location.IsValid||!Finite(cp.Weight)||cp.Weight<=0)return false;
                    magnitude=Math.Max(magnitude,Math.Max(cp.Location.DistanceTo(plane.Origin),new[]{Math.Abs(cp.Location.X),Math.Abs(cp.Location.Y),Math.Abs(cp.Location.Z)}.Max()));
                }
                double roundoff=64*2.2204460492503131e-16*magnitude+1e-12;
                if(!Finite(roundoff)||roundoff>=EdgeRootTolerance)return false;
                foreach(var item in original)
                {
                    if(item.IsOverlap){if(item.IsPoint||!NoncoincidentOverlap(edge,plane,item,roundoff))return false;}
                    else
                    {
                        if(!item.IsPoint||!item.PointA.IsValid||!Finite(item.ParameterA)||!edge.Domain.IncludesParameter(item.ParameterA))return false;
                        // 仅原平面精度不足的有效边上点可重查询；无效或与原边不相符的事件仍是未知并拒绝。
                        var originalPoint=edge.PointAt(item.ParameterA);double separation=originalPoint.DistanceTo(item.PointA);
                        if(!originalPoint.IsValid||!Finite(separation)||!Finite(plane.DistanceTo(originalPoint))
                            ||!Finite(plane.DistanceTo(item.PointA))||separation>EdgeRootTolerance)return false;
                    }
                }
                var transform=Transform.Scale(Point3d.Origin,EdgeQueryScale)*Transform.Translation(-center.X,-center.Y,-center.Z);Transform inverse;
                // 正均匀缩放及平移保留平面的原方向；只变换原点，避免 Plane.Transform 重算单位轴的舍入漂移。
                var queryPlane=plane;var queryOrigin=plane.Origin;queryOrigin.Transform(transform);queryPlane.Origin=queryOrigin;
                if(!transform.TryGetInverse(out inverse)||!query.Transform(transform)||!query.IsValid||!queryPlane.IsValid
                    ||queryPlane.XAxis!=plane.XAxis||queryPlane.YAxis!=plane.YAxis||queryPlane.Normal!=plane.Normal
                    ||query.Domain.Min!=edge.Domain.Min||query.Domain.Max!=edge.Domain.Max)return false;
                var inversePlane=queryPlane;var inverseOrigin=queryOrigin;inverseOrigin.Transform(inverse);inversePlane.Origin=inverseOrigin;
                if(!inversePlane.IsValid||inversePlane.XAxis!=plane.XAxis||inversePlane.YAxis!=plane.YAxis||inversePlane.Normal!=plane.Normal
                    ||inversePlane.Origin.DistanceTo(plane.Origin)>roundoff*.5)return false;
                using(var queryNurbs=query.ToNurbsCurve())
                {
                    if(queryNurbs==null||!queryNurbs.IsValid||sourceNurbs.Domain.Min!=queryNurbs.Domain.Min||sourceNurbs.Domain.Max!=queryNurbs.Domain.Max
                        ||sourceNurbs.Degree!=queryNurbs.Degree||sourceNurbs.Points.Count!=queryNurbs.Points.Count||sourceNurbs.Knots.Count!=queryNurbs.Knots.Count)return false;
                    for(int i=0;i<sourceNurbs.Knots.Count;i++)if(sourceNurbs.Knots[i]!=queryNurbs.Knots[i])return false;
                    for(int i=0;i<sourceNurbs.Points.Count;i++)
                    {
                        var a=sourceNurbs.Points[i];var b=queryNurbs.Points[i];var restored=b.Location;restored.Transform(inverse);
                        if(a.Weight!=b.Weight||!b.Location.IsValid||!restored.IsValid||restored.DistanceTo(a.Location)>roundoff*.5
                            ||Math.Abs(queryPlane.DistanceTo(b.Location)/EdgeQueryScale-plane.DistanceTo(a.Location))>roundoff*.5
                            ||Math.Abs(inversePlane.DistanceTo(a.Location)-plane.DistanceTo(a.Location))>roundoff*.5)return false;
                    }
                }
                // 查询容差同步换算；只登记返回参数在原边上的点，副本不参与布尔、量算或保存。
                using(var events=Intersection.CurvePlane(query,queryPlane,EdgeRootTolerance*EdgeQueryScale))
                {
                    if(events==null||events.Count==0)return false;
                    foreach(var item in events)
                    {
                        double parameter=item.ParameterA;
                        if(!item.IsPoint||item.IsOverlap||!item.PointA.IsValid||!Finite(parameter)||!edge.Domain.IncludesParameter(parameter))return false;
                        var point=edge.PointAt(parameter);var restored=item.PointA;restored.Transform(inverse);
                        if(!point.IsValid||!restored.IsValid||restored.DistanceTo(point)>roundoff||Math.Abs(plane.DistanceTo(point))+roundoff>EdgeRootTolerance
                            ||roots.Any(root=>root.Parameter==parameter))return false;
                        roots.Add(new Root{Edge=edge.EdgeIndex,Parameter=parameter,Point=point});
                    }
                }
                if(original.Any(item=>item.IsOverlap))
                {
                    var wholeRoots=roots;List<Root> spanRoots;
                    if(!QuerySpanPointRoots(edge,sourceNurbs,query,plane,queryPlane,inverse,roundoff,out spanRoots))return false;
                    // 整边已返回的精密根也不能在分段查询中丢失；仍要求唯一原点身份，不能用失败查询的部分输出。
                    var wholeClaims=new HashSet<Root>();
                    foreach(var root in wholeRoots)
                    {
                        var matches=spanRoots.Where(candidate=>candidate.Point.DistanceTo(root.Point)+roundoff<=EdgeRootTolerance).ToArray();
                        // 不同原参数的已知整边根必须独占分段根，不能由空间近点合并吞掉原身份。
                        if(matches.Length!=1||!wholeClaims.Add(matches[0]))return false;
                    }
                    roots=spanRoots;
                }
                // 原已证精度的孤立点不能丢失；未在原平面达到根精度的 POINT 只是待查询候选。
                var claimed=new Dictionary<Root,double>();
                foreach(var item in original)if(item.IsPoint)
                {
                    Point3d point;if(!PointRootIdentity(edge,plane,item,0,out point))continue;
                    var matches=roots.Where(root=>root.Point.DistanceTo(point)+roundoff<=EdgeRootTolerance&&root.Point.DistanceTo(item.PointA)+roundoff<=EdgeRootTolerance).ToArray();
                    if(matches.Length!=1)return false;double prior;
                    if(claimed.TryGetValue(matches[0],out prior)&&prior!=item.ParameterA)return false;
                    claimed[matches[0]]=item.ParameterA;
                }
                return true;
            }
        }
        static bool EdgeRoots(BrepFace face,Plane plane,out List<Root> roots)
        {
            roots=new List<Root>();foreach(int index in face.AdjacentEdges().Distinct())
            {
                var edge=face.Brep.Edges[index];var events=Intersection.CurvePlane(edge,plane,EdgeRootTolerance);
                // Rhino 的 CurvePlane 契约以 null 表示没有记录交点，正常不相交的边继续检查。
                if(events==null)continue;
                bool needQuery=false;foreach(var item in events)
                {
                    Point3d point;if(item.IsOverlap||!PointRootIdentity(edge,plane,item,0,out point))needQuery=true;
                }
                if(needQuery)
                {
                    List<Root> points;if(!QueryPointRoots(edge,plane,events,out points))return Reject("EdgeRoots:precision_query");
                    roots.AddRange(points);continue;
                }
                foreach(var item in events)
                {
                    Point3d point;if(!PointRootIdentity(edge,plane,item,0,out point))return Reject("EdgeRoots:62");
                    roots.Add(new Root{Edge=index,Parameter=item.ParameterA,Point=point});
                }
            }
            return true;
        }
        static bool CoversOriginalEdges(BrepFace face,double tolerance)
        {
            foreach(var loop in face.Loops)
            {
                if(loop.LoopType!=BrepLoopType.Outer&&loop.LoopType!=BrepLoopType.Inner)return Reject("CoversOriginalEdges:72");
                using(var outline=loop.To2dCurve())if(outline==null||!outline.IsValid||!outline.IsClosed)return Reject("CoversOriginalEdges:73");
                foreach(var trim in loop.Trims)
                {
                    if(trim.Edge==null)return Reject("CoversOriginalEdges:76");using(var lifted=face.UnderlyingSurface().Pushup(trim,1e-10))
                    {
                        double max,ta,tb,min,sa,sb;if(lifted==null||!lifted.IsValid||!Curve.GetDistancesBetweenCurves(lifted,trim.Edge,1e-10,out max,out ta,out tb,out min,out sa,out sb)
                            ||!Finite(max)||max+1e-10>tolerance)return Reject("CoversOriginalEdges:79");
                    }
                }
            }
            return true;
        }
        static int Active(Surface surface,BrepFace face,Point3d uv)
        {
            if(!uv.IsValid||!Finite(uv.X)||!Finite(uv.Y)||!surface.Domain(0).IncludesParameter(uv.X)||!surface.Domain(1).IncludesParameter(uv.Y))return -2;
            bool outer=false,inner=false,boundary=false;int outerCount=0;foreach(var loop in face.Loops)
            {
                if(loop.LoopType!=BrepLoopType.Outer&&loop.LoopType!=BrepLoopType.Inner)return -2;if(loop.LoopType==BrepLoopType.Outer)outerCount++;
                using(var curve=loop.To2dCurve())
                {
                    if(curve==null||!curve.IsValid||!curve.IsClosed)return -2;var state=curve.Contains(new Point3d(uv.X,uv.Y,0),Plane.WorldXY,1e-10);if(state==PointContainment.Unset)return -2;
                    if(state==PointContainment.Coincident)boundary=true;if(loop.LoopType==BrepLoopType.Outer&&state!=PointContainment.Outside)outer=true;
                    if(loop.LoopType==BrepLoopType.Inner&&state==PointContainment.Inside)inner=true;
                }
            }
            return outerCount==0?-2:!outer||inner?-1:boundary?0:1;
        }
        static bool Coupled(Surface surface,Plane plane,Curve uv,Curve contour,double tolerance)
        {
            var times=new SortedSet<double>();for(int i=0;i<=1024;i++)times.Add(uv.Domain.ParameterAt(i/1024.0));for(int span=0;span<uv.SpanCount;span++)for(int i=0;i<=16;i++)times.Add(uv.SpanDomain(span).ParameterAt(i/16.0));
            foreach(double t in times)
            {
                var q=uv.PointAt(t);Point3d seed;Vector3d su,sv;if(!Evaluate(surface,q.X,q.Y,out seed,out su,out sv))return Reject("Coupled:105");double ct;if(!contour.ClosestPoint(seed,out ct)||contour.PointAt(ct).DistanceTo(seed)>tolerance)return Reject("Coupled:105");
                var tangent=contour.TangentAt(ct);if(!tangent.Unitize())return Reject("Coupled:106");double u=q.X,v=q.Y;bool solved=false;
                for(int i=0;i<40;i++)
                {
                    Point3d p;Vector3d du,dv;if(!Evaluate(surface,u,v,out p,out du,out dv))return Reject("Coupled:109");var normal=Vector3d.CrossProduct(du,dv);
                    if(!normal.Unitize()||Vector3d.CrossProduct(normal,plane.Normal).Length<1e-5)return Reject("Coupled:110");
                    double r=plane.DistanceTo(p),s=tangent*(p-seed),error=Math.Max(Math.Abs(r),Math.Abs(s));if(error<=1e-11){solved=p.DistanceTo(seed)<=tolerance;break;}
                    double a=plane.Normal*du,b=plane.Normal*dv,c=tangent*du,d=tangent*dv,scale=Math.Max(Math.Abs(a),Math.Max(Math.Abs(b),Math.Max(Math.Abs(c),Math.Abs(d))));if(!Finite(scale)||scale<=1e-30)return Reject("Coupled:112");
                    a/=scale;b/=scale;c/=scale;d/=scale;double x=-r/scale,y=-s/scale,det=a*d-b*c;if(!Finite(det)||Math.Abs(det)<=1e-15)return Reject("Coupled:113");
                    double stepU=(d*x-b*y)/det,stepV=(a*y-c*x)/det;if(!Finite(stepU)||!Finite(stepV))return Reject("Coupled:114");bool accepted=false;
                    for(int trial=0;trial<20;trial++)
                    {
                        double f=Math.Pow(.5,trial);Point3d n;Vector3d nu,nv;if(!Evaluate(surface,u+f*stepU,v+f*stepV,out n,out nu,out nv))continue;
                        if(Math.Max(Math.Abs(plane.DistanceTo(n)),Math.Abs(tangent*(n-seed)))<error){u+=f*stepU;v+=f*stepV;accepted=true;break;}
                    }
                    if(!accepted)return Reject("Coupled:120");
                }
                if(!solved)return Reject("Coupled:122");
            }
            return true;
        }
        static bool BoundaryEvent(BrepFace face,BrepTrim trim,IntersectionEvent item,Curve uv,List<Root> roots,double tolerance)
        {
            if(trim.Edge==null||!item.IsPoint&&!item.IsOverlap)return Reject("BoundaryEvent:128");var edge=trim.Edge;double b0=item.IsOverlap?item.OverlapB.T0:item.ParameterB,b1=item.IsOverlap?item.OverlapB.T1:item.ParameterB,t0,t1;
            if(!edge.GetEdgeParameter(trim.TrimIndex,b0,out t0)||!edge.GetEdgeParameter(trim.TrimIndex,b1,out t1)||!Finite(t0)||!Finite(t1)||!edge.Domain.IncludesParameter(t0)||!edge.Domain.IncludesParameter(t1))return Reject("BoundaryEvent:129");
            var surface=face.UnderlyingSurface();var a=trim.PointAt(b0);var b=trim.PointAt(b1);
            var pa=surface.PointAt(a.X,a.Y);var pb=surface.PointAt(b.X,b.Y);double da=pa.DistanceTo(edge.PointAt(t0)),db=pb.DistanceTo(edge.PointAt(t1));
            if(!a.IsValid||!b.IsValid||!pa.IsValid||!pb.IsValid||!Finite(da)||!Finite(db)||da>tolerance||db>tolerance)return Reject("BoundaryEvent:132");
            double low=Math.Min(t0,t1),high=Math.Max(t0,t1);var matches=roots.Where(r=>r.Edge==edge.EdgeIndex&&(r.Parameter>=low&&r.Parameter<=high||r.Point.DistanceTo(edge.PointAt(t0))<=tolerance||r.Point.DistanceTo(edge.PointAt(t1))<=tolerance)).GroupBy(r=>r.Parameter).Select(g=>g.First()).ToArray();
            if(matches.Length!=1)return Reject("BoundaryEvent:134");var root=matches[0];double trimParameter;if(!trim.GetTrimParameter(root.Parameter,out trimParameter)||!Finite(trimParameter)||!trim.Domain.IncludesParameter(trimParameter))return Reject("BoundaryEvent:134");
            var rootUv=trim.PointAt(trimParameter);var lifted=surface.PointAt(rootUv.X,rootUv.Y);double rootDistance=lifted.DistanceTo(root.Point);
            if(!rootUv.IsValid||!lifted.IsValid||!Finite(rootDistance)||rootDistance>tolerance)return Reject("BoundaryEvent:136");
            double a0=item.IsOverlap?Math.Min(item.OverlapA.T0,item.OverlapA.T1):item.ParameterA,a1=item.IsOverlap?Math.Max(item.OverlapA.T0,item.OverlapA.T1):item.ParameterA;int count=0;
            // 近切的二维交点可能略偏离真实根参数；只允许同一唯一原三维根在既有物理容差内证明身份。
            bool pointIdentity=false;if(item.IsPoint&&uv.Domain.IncludesParameter(item.ParameterA))
            {
                var eventUv=uv.PointAt(item.ParameterA);var eventPoint=surface.PointAt(eventUv.X,eventUv.Y);
                pointIdentity=eventUv.IsValid&&eventPoint.IsValid&&eventPoint.DistanceTo(root.Point)<=tolerance&&pa.DistanceTo(root.Point)<=tolerance;
            }
            foreach(double parameter in new[]{uv.Domain.Min,uv.Domain.Max})
            {
                // 仅比较浮点端点身份，不合并微米级重叠区间，也不使用重叠的粗起点作为新根。
                double machine=Math.Max(1,Math.Max(Math.Abs(parameter),Math.Max(Math.Abs(a0),Math.Abs(a1))))*2.2204460492503131e-16*32;
                var point=uv.PointAt(parameter);if((parameter>=a0-machine&&parameter<=a1+machine||pointIdentity)&&surface.PointAt(point.X,point.Y).DistanceTo(root.Point)<=tolerance)count++;
            }
            return count==1;
        }
        static bool RefineUvProjection(Curve curve,Point3d target,Interval domain,ref double parameter)
        {
            // 最近点只能细化同一原参数区间；不平移闭合曲面的参数，也不改变曲线控制点。
            for(int iteration=0;iteration<30;iteration++)
            {
                if(!Finite(parameter)||!domain.IncludesParameter(parameter))return Reject("RefineUvProjection:domain");var point=curve.PointAt(parameter);var derivatives=curve.DerivativeAt(parameter,2);
                if(!point.IsValid||derivatives==null||derivatives.Length<3||!derivatives[1].IsValid||!derivatives[2].IsValid)return Reject("RefineUvProjection:derivatives");
                var residual=point-target;double speed2=derivatives[1]*derivatives[1],gradient=residual*derivatives[1],hessian=speed2+residual*derivatives[2];
                if(!Finite(speed2)||!Finite(gradient)||!Finite(hessian)||speed2<=1e-30)return Reject("RefineUvProjection:singular");double step=-gradient/(hessian>speed2*1e-12?hessian:speed2);
                if(!Finite(step))return Reject("RefineUvProjection:step");if(Math.Abs(step)*Math.Sqrt(speed2)<=1e-12)return true;bool accepted=false;
                for(int trial=0;trial<30;trial++)
                {
                    double next=parameter+Math.Pow(.5,trial)*step;if(!domain.IncludesParameter(next))continue;var candidate=curve.PointAt(next);
                    if(candidate.IsValid&&candidate.DistanceToSquared(target)<residual.SquareLength){parameter=next;accepted=true;break;}
                }
                if(!accepted)return true;
            }
            return true;
        }
        static bool AddUvCut(Curve uv,Surface surface,Root root,double parameter,double tolerance,SortedSet<double> cuts,Dictionary<double,Root> identities,HashSet<Root> mapped)
        {
            if(!Finite(parameter)||!uv.Domain.IncludesParameter(parameter))return Reject("AddUvCut:domain");var point=uv.PointAt(parameter);var lifted=surface.PointAt(point.X,point.Y);
            if(!point.IsValid||!lifted.IsValid||!Finite(lifted.DistanceTo(root.Point))||lifted.DistanceTo(root.Point)>tolerance)return true;
            foreach(var existing in identities)
            {
                double machine=Math.Max(1,Math.Max(Math.Abs(parameter),Math.Abs(existing.Key)))*2.2204460492503131e-16*32;
                if(existing.Value==root&&Math.Abs(parameter-existing.Key)<=machine){parameter=existing.Key;break;}
            }
            Root occupied;if(identities.TryGetValue(parameter,out occupied)&&occupied!=root)return Reject("AddUvCut:distinct_roots");
            cuts.Add(parameter);identities[parameter]=root;mapped.Add(root);return true;
        }
        static bool TrueRootUvCuts(BrepFace face,Surface surface,Curve uv,List<Root> roots,double tolerance,HashSet<Root> mapped,out double[] ordered,out Dictionary<double,Root> identities)
        {
            ordered=null;var cuts=new SortedSet<double>{uv.Domain.Min,uv.Domain.Max};identities=new Dictionary<double,Root>();
            foreach(var root in roots)
            {
                bool atEndpoint=false;foreach(double parameter in new[]{uv.Domain.Min,uv.Domain.Max})
                {
                    var point=uv.PointAt(parameter);var lifted=surface.PointAt(point.X,point.Y);
                    if(!point.IsValid||!lifted.IsValid||lifted.DistanceTo(root.Point)>tolerance)continue;
                    // 同一原根已在图端点时复用该身份；不同真实根占同一参数必须拒绝，不能按距离合并。
                    if(!AddUvCut(uv,surface,root,parameter,tolerance,cuts,identities,mapped))return Reject("TrueRootUvCuts:endpoint");atEndpoint=true;
                }
                if(atEndpoint)continue;
                foreach(var loop in face.Loops)foreach(var trim in loop.Trims)
                {
                    if(trim.Edge==null||trim.Edge.EdgeIndex!=root.Edge)continue;double trimParameter;
                    if(!trim.GetTrimParameter(root.Parameter,out trimParameter)||!Finite(trimParameter)||!trim.Domain.IncludesParameter(trimParameter))return Reject("TrueRootUvCuts:trim_parameter");
                    var target=trim.PointAt(trimParameter);var lifted=surface.PointAt(target.X,target.Y);
                    if(!target.IsValid||!lifted.IsValid||lifted.DistanceTo(root.Point)>tolerance)return Reject("TrueRootUvCuts:trim_lift");
                    double parameter;if(uv.ClosestPoint(target,out parameter))
                    {
                        if(!RefineUvProjection(uv,target,uv.Domain,ref parameter)||!AddUvCut(uv,surface,root,parameter,tolerance,cuts,identities,mapped))return Reject("TrueRootUvCuts:global");
                    }
                    for(int span=0;span<uv.SpanCount;span++)using(var piece=uv.Trim(uv.SpanDomain(span)))
                    {
                        if(piece==null||!piece.IsValid)return Reject("TrueRootUvCuts:span");if(!piece.ClosestPoint(target,out parameter))continue;
                        if(!RefineUvProjection(uv,target,piece.Domain,ref parameter)||!AddUvCut(uv,surface,root,parameter,tolerance,cuts,identities,mapped))return Reject("TrueRootUvCuts:span_projection");
                    }
                }
            }
            ordered=cuts.ToArray();if(!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("QX_SECTION_DIAGNOSTICS")))
                Console.WriteLine("SECTION_RECOVERY_UV_CUTS "+Newtonsoft.Json.JsonConvert.SerializeObject(new{face=face.FaceIndex,domain=new[]{uv.Domain.Min,uv.Domain.Max},cuts=ordered,identities=identities.Select(item=>new{parameter=item.Key,edge=item.Value.Edge,edge_parameter=item.Value.Parameter,lift_distance=surface.PointAt(uv.PointAt(item.Key).X,uv.PointAt(item.Key).Y).DistanceTo(item.Value.Point)}).ToArray()}));
            return true;
        }
        static bool CoverRetainedRoots(Surface surface,Curve branch,Curve contour,Dictionary<double,Root> identities,double tolerance,HashSet<Root> accepted)
        {
            // 候选切点只负责分支裁剪；只有实际保留曲线的端点才能登记真实边界根覆盖。
            for(int side=0;side<2;side++)
            {
                double parameter=side==0?branch.Domain.Min:branch.Domain.Max;Root root;if(!identities.TryGetValue(parameter,out root))continue;
                var point=branch.PointAt(parameter);var lifted=surface.PointAt(point.X,point.Y);var endpoint=side==0?contour.PointAtStart:contour.PointAtEnd;
                if(!point.IsValid||!lifted.IsValid||!endpoint.IsValid||lifted.DistanceTo(root.Point)>tolerance||endpoint.DistanceTo(root.Point)>tolerance)return Reject("CoverRetainedRoots:physical_identity");
                accepted.Add(root);
            }
            return true;
        }
        static bool AddSeams(Surface surface,Plane plane,List<Root> anchors)
        {
            for(int axis=0;axis<2;axis++)if(surface.IsClosed(axis))for(int side=0;side<2;side++)
            using(var curve=surface.IsoCurve(1-axis,side==0?surface.Domain(axis).Min:surface.Domain(axis).Max))
            {
                if(curve==null||!curve.IsValid)return Reject("AddSeams:151");var events=Intersection.CurvePlane(curve,plane,1e-10);if(events==null)continue;
                foreach(var item in events){if(!item.IsPoint||item.IsOverlap)return Reject("AddSeams:152");anchors.Add(new Root{Edge=-1000-axis*2-side,Parameter=item.ParameterA,Point=item.PointA});}
            }
            return true;
        }
        static bool OriginalSeamRoot(BrepFace face,Root root)
        {
            // 同一原面上成对的 Seam 修剪才是自然接缝身份；普通边界根仍按原三维位置预切分。
            if(root.Edge<0)return false;
            var trims=face.Loops.SelectMany(loop=>loop.Trims).Where(trim=>trim.Edge!=null&&trim.Edge.EdgeIndex==root.Edge).ToArray();
            return trims.Length==2&&trims.All(trim=>trim.TrimType==BrepTrimType.Seam);
        }
        static double OriginalChartParameter(Curve curve,Root anchor,double parameter,double tolerance)
        {
            // 闭合 SSI 的自然接缝有首尾两个原参数身份；只消除同一身份的浮点重复，真实边界根不合并。
            if(anchor.Edge>=0||!curve.IsClosed||!curve.Domain.IsValid||!Finite(parameter)||!curve.Domain.IncludesParameter(parameter))return parameter;
            var projected=curve.PointAt(parameter);double result=parameter;int matches=0;
            foreach(double endpoint in new[]{curve.Domain.Min,curve.Domain.Max})
            {
                double machine=Math.Max(1,Math.Max(Math.Abs(parameter),Math.Max(Math.Abs(curve.Domain.Min),Math.Abs(curve.Domain.Max))))*2.2204460492503131e-16*32;
                if(Math.Abs(parameter-endpoint)>machine)continue;
                var point=curve.PointAt(endpoint);
                double coordinateScale=Math.Max(1,new[]{Math.Abs(point.X),Math.Abs(point.Y),Math.Abs(point.Z),Math.Abs(projected.X),Math.Abs(projected.Y),Math.Abs(projected.Z)}.Max());
                double physicalMachine=Math.Min(tolerance,coordinateScale*2.2204460492503131e-16*32);
                if(!point.IsValid||!projected.IsValid||!Finite(physicalMachine)||projected.DistanceTo(point)>physicalMachine||point.DistanceTo(anchor.Point)>tolerance)continue;
                // 短参数也可能包住回环；整段正权控制凸包都在同一端点的物理舍入范围才复用身份。
                if(parameter!=endpoint)
                {
                    var interval=new Interval(Math.Min(parameter,endpoint),Math.Max(parameter,endpoint));
                    using(var piece=curve.Trim(interval))
                    using(var nurbs=piece==null?null:piece.ToNurbsCurve())
                    {
                        if(piece==null||!piece.IsValid||nurbs==null||!nurbs.IsValid||nurbs.Points.Count==0
                            ||piece.Domain!=interval||nurbs.Domain!=interval
                            ||nurbs.Points.Any(cp=>!cp.Location.IsValid||!Finite(cp.Weight)||cp.Weight<=0||cp.Location.DistanceTo(point)>physicalMachine))continue;
                    }
                }
                result=endpoint;matches++;
            }
            return matches==1?result:parameter;
        }
        static bool SurfaceQueryPreserved(Surface original,NurbsSurface query,Transform inverse,double roundoff)
        {
            // 正权 NURBS 的整张查询面保持原参数及表示；副本往返误差另外计入预算。
            if(original==null||query==null||!original.IsValid||!query.IsValid||!Finite(roundoff)||roundoff<=0
                ||original.Domain(0)!=query.Domain(0)||original.Domain(1)!=query.Domain(1))return false;
            using(var source=original.ToNurbsSurface())
            {
                if(source==null||!source.IsValid||source.Domain(0)!=query.Domain(0)||source.Domain(1)!=query.Domain(1)
                    ||source.Degree(0)!=query.Degree(0)||source.Degree(1)!=query.Degree(1)
                    ||source.Points.CountU!=query.Points.CountU||source.Points.CountV!=query.Points.CountV
                    ||source.KnotsU.Count!=query.KnotsU.Count||source.KnotsV.Count!=query.KnotsV.Count)return false;
                for(int i=0;i<source.KnotsU.Count;i++)if(source.KnotsU[i]!=query.KnotsU[i])return false;
                for(int i=0;i<source.KnotsV.Count;i++)if(source.KnotsV[i]!=query.KnotsV[i])return false;
                for(int u=0;u<source.Points.CountU;u++)for(int v=0;v<source.Points.CountV;v++)
                {
                    var a=source.Points.GetControlPoint(u,v);var b=query.Points.GetControlPoint(u,v);var restored=b.Location;restored.Transform(inverse);
                    if(!a.Location.IsValid||!b.Location.IsValid||!Finite(a.Weight)||a.Weight<=0||a.Weight!=b.Weight
                        ||!restored.IsValid||restored.DistanceTo(a.Location)>roundoff*.5)return false;
                }
                // 原 Surface 参数不得被 NURBS 转换另行解释，实际原 UV 点也要读回原世界坐标。
                for(int u=0;u<=8;u++)for(int v=0;v<=8;v++)
                {
                    double a=original.Domain(0).ParameterAt(u/8.0),b=original.Domain(1).ParameterAt(v/8.0);
                    var point=original.PointAt(a,b);var restored=query.PointAt(a,b);restored.Transform(inverse);
                    if(!point.IsValid||!restored.IsValid||restored.DistanceTo(point)>roundoff*.5)return false;
                }
            }
            return true;
        }
        static bool CurveQueryPreserved(Curve original,Curve query,Transform inverse,double roundoff)
        {
            if(original==null||query==null||!original.IsValid||!query.IsValid||original.Domain!=query.Domain)return false;
            using(var a=original.ToNurbsCurve())using(var b=query.ToNurbsCurve())
            {
                if(a==null||b==null||!a.IsValid||!b.IsValid||a.Degree!=b.Degree||a.Points.Count!=b.Points.Count||a.Knots.Count!=b.Knots.Count)return false;
                for(int i=0;i<a.Knots.Count;i++)if(a.Knots[i]!=b.Knots[i])return false;
                for(int i=0;i<a.Points.Count;i++)
                {
                    var before=a.Points[i];var after=b.Points[i];var restored=after.Location;restored.Transform(inverse);
                    if(!before.Location.IsValid||!after.Location.IsValid||!Finite(before.Weight)||before.Weight<=0||before.Weight!=after.Weight
                        ||!restored.IsValid||restored.DistanceTo(before.Location)>roundoff*.5)return false;
                }
            }
            return true;
        }
        static bool AffinePlaneRectangle(PlaneSurface surface,Plane plane,double roundoff,out Point3d[] corners)
        {
            corners=new Point3d[4];
            if(surface==null||!surface.IsValid||!plane.IsValid||!Finite(roundoff)||roundoff<=0)return false;
            var u=surface.Domain(0);var v=surface.Domain(1);
            if(!u.IsValid||!v.IsValid||!Finite(u.Min)||!Finite(u.Max)||!Finite(v.Min)||!Finite(v.Max)||u.Min>=u.Max||v.Min>=v.Max)return false;
            using(var represented=surface.ToNurbsSurface())
            {
                // 同域、同正权的单段一次张量表示及四角原读回证明整域仿射关系，不能以取样代替。
                if(represented==null||!represented.IsValid||represented.Domain(0)!=u||represented.Domain(1)!=v
                    ||represented.Degree(0)!=1||represented.Degree(1)!=1||represented.Points.CountU!=2||represented.Points.CountV!=2
                    ||represented.KnotsU.Count!=2||represented.KnotsV.Count!=2||represented.KnotsU[0]!=u.Min||represented.KnotsU[1]!=u.Max
                    ||represented.KnotsV[0]!=v.Min||represented.KnotsV[1]!=v.Max)return false;
                double weight=represented.Points.GetControlPoint(0,0).Weight;
                for(int i=0;i<2;i++)for(int j=0;j<2;j++)
                {
                    var cp=represented.Points.GetControlPoint(i,j);var point=surface.PointAt(i==0?u.Min:u.Max,j==0?v.Min:v.Max);
                    if(!point.IsValid||!cp.Location.IsValid||!Finite(weight)||weight<=0||cp.Weight!=weight
                        ||point.DistanceTo(cp.Location)>roundoff*.5||Math.Abs(plane.DistanceTo(point))>roundoff*.5)return false;
                    corners[2*i+j]=point;
                }
            }
            return (corners[3]-corners[2]-(corners[1]-corners[0])).Length<=roundoff*.5;
        }
        static bool PlaneRectangleCoordinates(Point3d[] corners,Point3d point,double roundoff,out double u,out double v)
        {
            u=v=Double.NaN;if(corners==null||corners.Length!=4||!point.IsValid)return false;
            var du=corners[2]-corners[0];var dv=corners[1]-corners[0];var delta=point-corners[0];
            double a=du*du,b=du*dv,c=dv*dv,scale=Math.Max(a,c);
            if(!Finite(scale)||scale<=0)return false;a/=scale;b/=scale;c/=scale;
            double determinant=a*c-b*b;if(!Finite(determinant)||determinant<=1e-15)return false;
            double x=(du*delta)/scale,y=(dv*delta)/scale;u=(c*x-b*y)/determinant;v=(a*y-b*x)/determinant;
            return Finite(u)&&Finite(v)&&(corners[0]+du*u+dv*v).DistanceTo(point)<=roundoff;
        }
        static bool ClipPlaneRectangleCoordinate(double start,double end,ref double lower,ref double upper)
        {
            if(!Finite(start)||!Finite(end))return false;double slope=end-start;
            if(slope==0)return start>=0&&start<=1;
            double a=-start/slope,b=(1-start)/slope;if(!Finite(a)||!Finite(b))return false;
            lower=Math.Max(lower,Math.Min(a,b));upper=Math.Min(upper,Math.Max(a,b));return lower<upper;
        }
        static bool PlaneContours(PlaneSurface source,Plane plane,PlaneSurface cut,double tolerance,out Curve[] raw,out Curve[] rawUv,out double roundoff)
        {
            raw=null;rawUv=null;roundoff=0;
            if(source==null||cut==null||!source.IsValid||!cut.IsValid||!plane.IsValid||!Finite(tolerance)||tolerance<=0)return Reject("PlaneContours:input");
            double magnitude=1;
            foreach(var item in new[]{source,cut})for(int i=0;i<2;i++)for(int j=0;j<2;j++)
            {
                var point=item.PointAt(i==0?item.Domain(0).Min:item.Domain(0).Max,j==0?item.Domain(1).Min:item.Domain(1).Max);
                if(!point.IsValid)return Reject("PlaneContours:corner");
                magnitude=Math.Max(magnitude,new[]{Math.Abs(point.X),Math.Abs(point.Y),Math.Abs(point.Z)}.Max());
            }
            roundoff=64*2.2204460492503131e-16*magnitude+1e-12;Point3d[] original,cutCorners;
            if(!Finite(roundoff)||roundoff>=Math.Min(tolerance,EdgeRootTolerance)
                ||!AffinePlaneRectangle(source,source.Plane,roundoff,out original)||!AffinePlaneRectangle(cut,plane,roundoff,out cutCorners))return Reject("PlaneContours:affine_identity");
            Line nativeLine;
            // 原始两平面的原生交线须已知；平行、共面和退化情形不从开口端点生成候选。
            if(!Intersection.PlanePlane(source.Plane,plane,out nativeLine)||!nativeLine.IsValid||nativeLine.Length<=roundoff)return Reject("PlaneContours:plane_plane");
            var heights=original.Select(point=>plane.DistanceTo(point)).ToArray();double cornerBudget=EdgeRootTolerance+roundoff;
            if(heights.Any(height=>!Finite(height)||Math.Abs(height)<=cornerBudget)
                ||Math.Abs(heights[3]-heights[2]-heights[1]+heights[0])>roundoff*.5)return Reject("PlaneContours:corner_sign");
            var square=new[]{new Point2d(0,0),new Point2d(0,1),new Point2d(1,0),new Point2d(1,1)};
            var ends=new List<Point2d>();var sides=new[]{new[]{0,1},new[]{0,2},new[]{1,3},new[]{2,3}};
            // 原参数矩形四边的仿射高度零集给出完整交线，交点与原开口端点无关。
            foreach(var side in sides)
            {
                int a=side[0],b=side[1];if((heights[a]>0)==(heights[b]>0))continue;
                double ratio=heights[a]/(heights[a]-heights[b]);
                if(!Finite(ratio)||ratio<=0||ratio>=1)return Reject("PlaneContours:crossing");
                ends.Add(new Point2d(square[a].X+(square[b].X-square[a].X)*ratio,square[a].Y+(square[b].Y-square[a].Y)*ratio));
            }
            if(ends.Count!=2||ends[0]==ends[1])return Reject("PlaneContours:zero_set");
            var domainU=source.Domain(0);var domainV=source.Domain(1);
            var first=source.PointAt(domainU.ParameterAt(ends[0].X),domainV.ParameterAt(ends[0].Y));
            var last=source.PointAt(domainU.ParameterAt(ends[1].X),domainV.ParameterAt(ends[1].Y));
            double firstU,firstV,lastU,lastV;
            if(!PlaneRectangleCoordinates(cutCorners,first,roundoff,out firstU,out firstV)
                ||!PlaneRectangleCoordinates(cutCorners,last,roundoff,out lastU,out lastV))return Reject("PlaneContours:cut_coordinates");
            double lower=0,upper=1;
            // 同时裁剪原切平面的有限矩形，保留两原参数域交集而不是无限平面交线。
            if(!ClipPlaneRectangleCoordinate(firstU,lastU,ref lower,ref upper)||!ClipPlaneRectangleCoordinate(firstV,lastV,ref lower,ref upper))return Reject("PlaneContours:finite_intersection");
            var points=new Point3d[2];var uvPoints=new Point3d[2];
            for(int i=0;i<2;i++)
            {
                double t=i==0?lower:upper,s=ends[0].X+(ends[1].X-ends[0].X)*t,r=ends[0].Y+(ends[1].Y-ends[0].Y)*t;
                double u=domainU.ParameterAt(s),v=domainV.ParameterAt(r);
                if(!Finite(u)||!Finite(v)||!domainU.IncludesParameter(u)||!domainV.IncludesParameter(v))return Reject("PlaneContours:original_domain");
                var point=source.PointAt(u,v);double cutU,cutV;
                if(!point.IsValid||Math.Abs(source.Plane.DistanceTo(point))+roundoff>EdgeRootTolerance||Math.Abs(plane.DistanceTo(point))+roundoff>EdgeRootTolerance
                    ||!PlaneRectangleCoordinates(cutCorners,point,roundoff,out cutU,out cutV)
                    ||cutU<0||cutU>1||cutV<0||cutV>1||nativeLine.DistanceTo(point,false)+roundoff>EdgeRootTolerance)return Reject("PlaneContours:original_identity");
                points[i]=point;
                uvPoints[i]=new Point3d(u,v,0);
            }
            // 仿射矩形为凸域；两个端点的原坐标、原面及原平面证书覆盖整条一次交线。
            var contour=new LineCurve(points[0],points[1]);
            if(!contour.IsValid||contour.GetLength()<=roundoff){contour.Dispose();return Reject("PlaneContours:degenerate");}
            // 原平面参数随一次交线同参数仿射变化，保留求交时已证的原 UV，避免再次反投影产生域外舍入。
            using(var uvLine=new LineCurve(uvPoints[0],uvPoints[1]))
            {
                uvLine.Domain=contour.Domain;var uvContour=uvLine.ToNurbsCurve();
                // 使用已证同参数的原一次 NURBS 表示进入原二维求交，不能重新反投影或重新拟合参数。
                if(uvContour==null||!uvContour.ChangeDimension(2)||uvContour.Dimension!=2||!uvContour.IsValid||uvContour.Domain!=contour.Domain
                    ||!CurveQueryPreserved(uvLine,uvContour,Transform.Identity,roundoff))
                {contour.Dispose();if(uvContour!=null)uvContour.Dispose();return Reject("PlaneContours:uv_identity");}
                raw=new Curve[]{contour};rawUv=new Curve[]{uvContour};return true;
            }
        }
        static bool SurfaceContours(Surface surface,Plane plane,PlaneSurface planeSurface,Point3d center,double tolerance,
            out Curve[] raw,out NurbsSurface querySurface,out Transform transform,out Transform inverse,out double roundoff)
        {
            // 保留已有原生控制入口的原签名；正式恢复另外携带原 UV，原几何查询保持同一实现。
            Curve[] rawUv=null;
            try{return SurfaceContoursWithUv(surface,plane,planeSurface,center,tolerance,out raw,out rawUv,out querySurface,out transform,out inverse,out roundoff);}
            finally{Dispose(rawUv);}
        }
        static bool SurfaceContoursWithUv(Surface surface,Plane plane,PlaneSurface planeSurface,Point3d center,double tolerance,
            out Curve[] raw,out Curve[] rawUv,out NurbsSurface querySurface,out Transform transform,out Transform inverse,out double roundoff)
        {
            raw=null;rawUv=null;querySurface=null;transform=inverse=Transform.Identity;roundoff=0;Point3d[] points;
            if(surface is PlaneSurface)return PlaneContours((PlaneSurface)surface,plane,planeSurface,tolerance,out raw,out rawUv,out roundoff);
            // 原 NURBS 面核对同域正权表示；其他表示继续原查询。
            if(!(surface is NurbsSurface))return Intersection.SurfaceSurface(surface,planeSurface,Math.Min(tolerance,1e-10),out raw,out points)&&raw!=null&&raw.Length>0;
            bool success=false;
            try
            {
                using(var source=surface.ToNurbsSurface())using(var sourcePlane=planeSurface.ToNurbsSurface())
                using(var queryPlane=sourcePlane==null?null:new NurbsSurface(sourcePlane))
                {
                    if(source==null||sourcePlane==null||!source.IsValid||!sourcePlane.IsValid||queryPlane==null||!center.IsValid)return Reject("SurfaceContours:representation");
                    // PlaneSurface 到 NURBS 的同域转换必须仍为原仿射平面，不能只比较两张转换后的面。
                    if(!plane.IsValid||sourcePlane.Degree(0)!=1||sourcePlane.Degree(1)!=1||sourcePlane.Points.CountU!=2||sourcePlane.Points.CountV!=2
                        ||sourcePlane.Domain(0)!=planeSurface.Domain(0)||sourcePlane.Domain(1)!=planeSurface.Domain(1)
                        ||sourcePlane.KnotsU.Count!=2||sourcePlane.KnotsV.Count!=2
                        ||sourcePlane.KnotsU[0]!=sourcePlane.Domain(0).Min||sourcePlane.KnotsU[1]!=sourcePlane.Domain(0).Max
                        ||sourcePlane.KnotsV[0]!=sourcePlane.Domain(1).Min||sourcePlane.KnotsV[1]!=sourcePlane.Domain(1).Max)return Reject("SurfaceContours:plane_parameters");
                    double planeWeight=sourcePlane.Points.GetControlPoint(0,0).Weight;
                    double magnitude=1;
                    foreach(var item in new[]{source,sourcePlane})for(int u=0;u<item.Points.CountU;u++)for(int v=0;v<item.Points.CountV;v++)
                    {
                        var cp=item.Points.GetControlPoint(u,v);if(!cp.Location.IsValid||!Finite(cp.Weight)||cp.Weight<=0)return Reject("SurfaceContours:control_point");
                        magnitude=Math.Max(magnitude,Math.Max(cp.Location.DistanceTo(center),new[]{Math.Abs(cp.Location.X),Math.Abs(cp.Location.Y),Math.Abs(cp.Location.Z)}.Max()));
                    }
                    roundoff=64*2.2204460492503131e-16*magnitude+1e-12;
                    if(!Finite(roundoff)||roundoff>=Math.Min(tolerance,1e-10))return Reject("SurfaceContours:roundoff");
                    for(int u=0;u<2;u++)for(int v=0;v<2;v++)
                    {
                        var cp=sourcePlane.Points.GetControlPoint(u,v);
                        double a=u==0?planeSurface.Domain(0).Min:planeSurface.Domain(0).Max,b=v==0?planeSurface.Domain(1).Min:planeSurface.Domain(1).Max;
                        var corner=planeSurface.PointAt(a,b);
                        if(cp.Weight!=planeWeight||!corner.IsValid||cp.Location.DistanceTo(corner)>roundoff*.5
                            ||Math.Abs(plane.DistanceTo(cp.Location))>roundoff*.5)return Reject("SurfaceContours:plane_identity");
                    }
                    transform=Transform.Scale(Point3d.Origin,EdgeQueryScale)*Transform.Translation(-center.X,-center.Y,-center.Z);querySurface=new NurbsSurface(source);
                    if(!transform.TryGetInverse(out inverse)||!querySurface.Transform(transform)||!queryPlane.Transform(transform)
                        ||!SurfaceQueryPreserved(surface,querySurface,inverse,roundoff)||!SurfaceQueryPreserved(planeSurface,queryPlane,inverse,roundoff))return Reject("SurfaceContours:query_identity");
                    // 查询容差同步放大；返回曲线还须经原面、原平面、原边界根及原数量门禁验收。
                    if(!Intersection.SurfaceSurface(querySurface,queryPlane,Math.Min(tolerance,1e-10)*EdgeQueryScale,out raw,out points)
                        ||raw==null||raw.Length==0||raw.Any(c=>c==null||!c.IsValid))return Reject("SurfaceContours:native");
                    success=true;return true;
                }
            }
            finally{if(!success){Dispose(raw);raw=null;if(querySurface!=null)querySurface.Dispose();querySurface=null;}}
        }
        static bool RecoverFace(BrepFace face,Plane plane,PlaneSurface planeSurface,double tolerance,out List<Curve> recovered)
        {
            recovered=new List<Curve>();List<Root> roots;if(!EdgeRoots(face,plane,out roots)||!CoversOriginalEdges(face,tolerance))return Reject("RecoverFace:158");
            var surface=face.UnderlyingSurface();var anchors=new List<Root>(roots);if(!AddSeams(surface,plane,anchors))return Reject("RecoverFace:159");Curve[] raw,rawUv;NurbsSurface querySurface;Transform transform,inverse;double roundoff;
            var faceBox=face.GetBoundingBox(true);if(!faceBox.IsValid)return Reject("RecoverFace:query_center");
            if(!SurfaceContoursWithUv(surface,plane,planeSurface,faceBox.Center,tolerance,out raw,out rawUv,out querySurface,out transform,out inverse,out roundoff)){Dispose(raw);Dispose(rawUv);return Reject("RecoverFace:160");}
            var mapped=new HashSet<Root>();var accepted=new HashSet<Root>();bool success=false;
            try
            {
                for(int curveIndex=0;curveIndex<raw.Length;curveIndex++)using(var curve=raw[curveIndex].DuplicateCurve())
                {
                    var queryCurve=raw[curveIndex];
                    if(rawUv!=null&&(rawUv.Length!=raw.Length||rawUv[curveIndex]==null||!rawUv[curveIndex].IsValid||rawUv[curveIndex].Dimension!=2||rawUv[curveIndex].Domain!=queryCurve.Domain))return Reject("RecoverFace:plane_uv_identity");
                    if(curve==null||!curve.Transform(inverse)||!curve.IsValid||querySurface!=null&&!CurveQueryPreserved(curve,queryCurve,inverse,roundoff))return Reject("RecoverFace:166");var cuts=new SortedSet<double>{curve.Domain.Min,curve.Domain.Max};
                    foreach(var anchor in anchors)
                    {
                        // 自然接缝的真实根留在原 UV 图切分及保留端点账本，避免边曲线近似位差生成伪微图。
                        if(OriginalSeamRoot(face,anchor))continue;
                        var target=anchor.Point;target.Transform(transform);
                        double t;if(queryCurve.ClosestPoint(target,out t)&&Finite(t)&&curve.Domain.IncludesParameter(t)&&curve.PointAt(t).DistanceTo(anchor.Point)<=tolerance){cuts.Add(OriginalChartParameter(curve,anchor,t,tolerance));if(anchor.Edge<0)mapped.Add(anchor);}
                        for(int span=0;span<queryCurve.SpanCount;span++)using(var piece=queryCurve.Trim(queryCurve.SpanDomain(span)))
                        {if(piece!=null&&piece.ClosestPoint(target,out t)&&Finite(t)&&curve.Domain.IncludesParameter(t)&&curve.PointAt(t).DistanceTo(anchor.Point)<=tolerance){cuts.Add(OriginalChartParameter(curve,anchor,t,tolerance));if(anchor.Edge<0)mapped.Add(anchor);}}
                    }
                    var chartAnchors=new List<Root>(anchors);if(curve.IsClosed)chartAnchors.Add(new Root{Edge=-2000,Parameter=curve.Domain.Min,Point=curve.PointAtStart});var ordered=cuts.ToArray();
                    for(int i=0;i+1<ordered.Length;i++)
                    {
                        // 显式保留原相邻参数区间，避免 closed Split 自动跨越自然 seam 重接首尾。
                        using(var chart=curve.Trim(new Interval(ordered[i],ordered[i+1])))
                        using(var queryChart=queryCurve.Trim(new Interval(ordered[i],ordered[i+1])))
                        {
                            if(chart==null||!chart.IsValid||chart.Domain.Min!=ordered[i]||chart.Domain.Max!=ordered[i+1]
                                ||queryChart==null||!queryChart.IsValid||queryChart.Domain!=chart.Domain
                                ||querySurface!=null&&!CurveQueryPreserved(chart,queryChart,inverse,roundoff))return Reject("RecoverFace:179");
                            using(var uv=rawUv==null?(querySurface??surface).Pullback(queryChart,1e-10*(querySurface==null?1:EdgeQueryScale)):rawUv[curveIndex].Trim(chart.Domain))
                            {
                                if(uv==null||!uv.IsValid||rawUv!=null&&uv.Domain!=chart.Domain)return Reject("RecoverFace:182");var uvBox=uv.GetBoundingBox(true);
                                if(!uvBox.IsValid||uvBox.Min.X<surface.Domain(0).Min||uvBox.Max.X>surface.Domain(0).Max||uvBox.Min.Y<surface.Domain(1).Min||uvBox.Max.Y>surface.Domain(1).Max)return Reject("RecoverFace:183");
                                // Pullback 和 Pushup 即使参数域相同也可能重新参数化；只在原 UV 图上按原边根二次切分。
                                double[] uvCuts;Dictionary<double,Root> identities;if(!TrueRootUvCuts(face,surface,uv,roots,tolerance,mapped,out uvCuts,out identities))return Reject("RecoverFace:uv_root_cuts");
                                for(int part=0;part+1<uvCuts.Length;part++)using(var branch=uv.Trim(new Interval(uvCuts[part],uvCuts[part+1])))
                                {
                                    if(branch==null||!branch.IsValid||branch.Domain.Min!=uvCuts[part]||branch.Domain.Max!=uvCuts[part+1])return Reject("RecoverFace:uv_branch");
                                    using(var contour=surface.Pushup(branch,1e-10))
                                    {
                                        if(contour==null||!contour.IsValid)return Reject("RecoverFace:186");
                                        // 粗 SSI 仅定位分支；最终误差以原曲面、原平面与真实边根为准。
                                        var box=contour.GetBoundingBox(plane);if(!box.IsValid||Math.Max(Math.Abs(box.Min.Z),Math.Abs(box.Max.Z))>tolerance||!Coupled(surface,plane,branch,contour,tolerance))return Reject("RecoverFace:187");
                                        // 全部二维交次须关联原三维边界根；近切 Overlap 只查真实根身份，不新增粗切点。
                                        foreach(var loop in face.Loops)foreach(var trim in loop.Trims)
                                        {
                                            var events=Intersection.CurveCurve(branch,trim,1e-13,1e-13);if(events==null)return Reject("RecoverFace:191");foreach(var item in events)if(!BoundaryEvent(face,trim,item,branch,roots,tolerance))return Reject("RecoverFace:191");
                                        }
                                        int active=Active(surface,face,branch.PointAt(branch.Domain.Mid));if(active==-2||active==0)return Reject("RecoverFace:193");if(active==-1)continue;
                                        foreach(var endpoint in new[]{contour.PointAtStart,contour.PointAtEnd})if(!contour.IsClosed&&!chartAnchors.Any(a=>a.Point.DistanceTo(endpoint)<=tolerance))return Reject("RecoverFace:195");
                                        if(!CoverRetainedRoots(surface,branch,contour,identities,tolerance,accepted))return Reject("RecoverFace:accepted_root_identity");
                                        TraceCurve("recovered",face.FaceIndex,contour);recovered.Add(contour.DuplicateCurve());
                                    }
                                }
                            }
                        }
                    }
                }
                if(anchors.Any(a=>a.Edge<0&&!mapped.Contains(a))||roots.Any(r=>!accepted.Contains(r))||recovered.Count==0)return Reject("RecoverFace:202");success=true;return true;
            }
            finally{Dispose(raw);Dispose(rawUv);if(querySurface!=null)querySurface.Dispose();if(!success){Dispose(recovered);recovered.Clear();}}
        }
        static bool ClosedNativeSeamEndpoint(BrepFace face,Root root,List<Root> roots,Curve[] curves,Plane plane,double tolerance)
        {
            // 自然缝上的同一原根可对应原生闭环的两个端点；普通边界根不能使用这项覆盖证书。
            if(face==null||!face.IsValid||root==null||roots==null||curves==null||!plane.IsValid||!Finite(tolerance)||tolerance<=0
                ||!root.Point.IsValid||!Finite(root.Parameter)||roots.Any(r=>r==null||r.Edge<0||!r.Point.IsValid||!Finite(r.Parameter))
                ||!OriginalSeamRoot(face,root))return false;
            foreach(var curve in curves)
            {
                if(curve==null||!curve.IsValid||!curve.IsClosed||!curve.PointAtStart.IsValid||!curve.PointAtEnd.IsValid
                    ||curve.PointAtStart.DistanceTo(root.Point)>tolerance||curve.PointAtEnd.DistanceTo(root.Point)>tolerance)continue;
                // 闭环首尾必须只覆盖这一原根；近切双根或普通边界根同处调用方容差内时仍交给严格恢复。
                var matches=roots.Where(r=>curve.PointAtStart.DistanceTo(r.Point)<=tolerance&&curve.PointAtEnd.DistanceTo(r.Point)<=tolerance).ToArray();
                if(matches.Length!=1||!Object.ReferenceEquals(matches[0],root))continue;
                var box=curve.GetBoundingBox(plane);
                if(box.IsValid&&Finite(box.Min.Z)&&Finite(box.Max.Z)&&Math.Max(Math.Abs(box.Min.Z),Math.Abs(box.Max.Z))<=tolerance)return true;
            }
            return false;
        }
        internal static bool TrySection(Brep exact,Plane plane,double tolerance,Curve[] originalOpen,out Curve[] recovered)
        {
            recovered=null;if(exact==null||!exact.IsValid||!plane.IsValid||!Finite(tolerance)||tolerance<=0||originalOpen==null||!originalOpen.Any(c=>!c.IsClosed))return Reject("TrySection:208");
            uint crc=exact.DataCRC(0);var fragments=new List<Curve>();var nativeFaces=new Dictionary<int,Curve[]>();Curve[] joined=null;bool success=false;
            try
            {
                var candidates=new HashSet<int>();
                foreach(var face in exact.Faces)
                {
                    using(var single=face.DuplicateFace(false))
                    {
                        // 原根覆盖必须核对实际将参与拼合的同一批交线，不能先查调用方精度再重查更严精度。
                        Curve[] curves;Point3d[] points;bool native=Intersection.BrepPlane(single,plane,Math.Min(tolerance,1e-7),out curves,out points);if(!native){Dispose(curves);return Reject("TrySection:219");}
                        try
                        {
                            // 原生整例可同时漏掉相邻平面片和曲面片；全局开口端点不能证明其他原面没有漏片。
                            List<Root> roots;if(!EdgeRoots(face,plane,out roots))return Reject("TrySection:216");
                            if(curves==null)return Reject("TrySection:222");var ends=curves.Where(c=>!c.IsClosed).SelectMany(c=>new[]{c.PointAtStart,c.PointAtEnd}).ToArray();
                            if(ends.Any(p=>!roots.Any(r=>r.Point.DistanceTo(p)<=tolerance))||roots.Any(r=>!ends.Any(p=>r.Point.DistanceTo(p)<=tolerance)&&!ClosedNativeSeamEndpoint(face,r,roots,curves,plane,tolerance)))candidates.Add(face.FaceIndex);
                            // 缓存原生对象并转交其所有权，后续不再查询出未经这次覆盖检查的另一条交线。
                            nativeFaces.Add(face.FaceIndex,curves);curves=null;
                        }
                        finally{Dispose(curves);}
                    }
                }
                if(candidates.Count==0)return Reject("TrySection:228");var box=exact.GetBoundingBox(plane);using(var planeSurface=new PlaneSurface(plane,new Interval(box.Min.X-1,box.Max.X+1),new Interval(box.Min.Y-1,box.Max.Y+1)))
                foreach(var face in exact.Faces)
                {
                    if(candidates.Contains(face.FaceIndex)){List<Curve> parts;if(!RecoverFace(face,plane,planeSurface,tolerance,out parts))return Reject("TrySection:231");foreach(var curve in parts)TraceCurve("fragment_recovered",face.FaceIndex,curve);fragments.AddRange(parts);}
                    else
                    {
                        var curves=nativeFaces[face.FaceIndex];if(curves!=null){foreach(var curve in curves)TraceCurve("fragment_native",face.FaceIndex,curve);fragments.AddRange(curves);}nativeFaces.Remove(face.FaceIndex);
                    }
                }
                if(fragments.Count==0)return Reject("TrySection:237");joined=Curve.JoinCurves(fragments,tolerance);foreach(var curve in joined)if(!curve.IsClosed&&curve.PointAtStart.DistanceTo(curve.PointAtEnd)<=tolerance)curve.MakeClosed(tolerance);
                foreach(var curve in joined)TraceCurve("joined",-1,curve);if(joined.Length==0||joined.Any(c=>!c.IsValid||!c.IsClosed)||exact.DataCRC(0)!=crc){TraceRecovery(exact,plane,tolerance,fragments,joined);return Reject("TrySection:238");}recovered=joined;joined=null;success=true;return true;
            }
            catch(Exception error){if(!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("QX_SECTION_DIAGNOSTICS")))Console.WriteLine("SECTION_RECOVERY_EXCEPTION "+error);return Reject("TrySection:240");}
            finally{foreach(var curves in nativeFaces.Values)Dispose(curves);Dispose(fragments);Dispose(joined);if(!success)recovered=null;}
        }
    }
}
