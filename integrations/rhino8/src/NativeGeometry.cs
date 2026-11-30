// 所有三维构造、布尔及量算均调用 RhinoCommon，输入保持独立快照。
using System;
using System.Collections.Generic;
using System.Linq;
using Rhino;
using Rhino.Geometry;
using Rhino.Geometry.Intersect;
using Newtonsoft.Json.Linq;

namespace QxEarthwork.Rhino8
{
    public sealed class NativeGeometry
    {
        // 计量几何边界及断面使用共同的工程长度容差；求解精度与数量校核保持独立。
        internal const double MeasurementLengthTolerance=1e-5;
        public readonly double Tolerance;
        readonly Dictionary<Mesh,Brep> Breps=new Dictionary<Mesh,Brep>();
        readonly HashSet<Mesh> Validated=new HashSet<Mesh>();
        readonly Dictionary<Mesh,double> Volumes=new Dictionary<Mesh,double>();
        readonly Dictionary<Mesh,List<Tuple<Plane,int>>> ConvexPlanes=new Dictionary<Mesh,List<Tuple<Plane,int>>>();
        readonly Dictionary<Mesh,List<Tuple<Plane,int>>> SupportingPlanes=new Dictionary<Mesh,List<Tuple<Plane,int>>>();
        readonly Dictionary<Mesh,bool> ExactSectionMeshes=new Dictionary<Mesh,bool>();
        readonly Dictionary<Mesh,BoundingBox> BroadPhaseBounds=new Dictionary<Mesh,BoundingBox>();
        readonly object TerrainQueryIndexLock=new object();
        Mesh TerrainQueryMesh;
        RTree TerrainQueryIndex;
        int TerrainQueryVertexCount;
        int TerrainQueryFaceCount;
        Plane BroadPhaseFrame=Plane.Unset;
        int SplitDepth;
        public JObject LastTerrainBoundaryReport { get; private set; }
        public NativeGeometry(double tolerance)
        {
            if (Double.IsNaN(tolerance) || Double.IsInfinity(tolerance) || tolerance <= 0)
                throw new ArgumentException("几何容差必须为正有限值");
            Tolerance = tolerance;
        }

        public static double Number(JToken value, string name)
        {
            if (value == null) throw new ArgumentException("缺少 " + name);
            double n = (double)value;
            if (Double.IsNaN(n) || Double.IsInfinity(n)) throw new ArgumentException(name + " 不是有限值");
            return n;
        }

        public static Point3d Point(JToken value)
        {
            if (value == null || value.Count() != 3) throw new ArgumentException("坐标必须具有三个分量");
            return new Point3d(Number(value[0], "X"), Number(value[1], "Y"), Number(value[2], "Z"));
        }

        public static JArray PointJson(Point3d p) { return new JArray(p.X, p.Y, p.Z); }

        public Mesh ReadMesh(JObject data)
        {
            var mesh = new Mesh();
            mesh.Vertices.UseDoublePrecisionVertices = true;
            foreach (var p in (JArray)data["vertices"]) mesh.Vertices.Add(Point(p));
            foreach (var f in (JArray)(data["faces"] ?? data["triangles"]))
            {
                if (f.Count() != 3) throw new ArgumentException("计算网必须为三角面");
                int a=(int)f[0], b=(int)f[1], c=(int)f[2];
                if (a<0 || b<0 || c<0 || a>=mesh.Vertices.Count || b>=mesh.Vertices.Count || c>=mesh.Vertices.Count)
                    throw new ArgumentException("计算网面索引越界");
                mesh.Faces.AddFace(a,b,c);
            }
            mesh.Normals.ComputeNormals();
            if (!mesh.IsValid || mesh.Faces.Count==0) throw new ArgumentException("地形网格无效");
            return mesh;
        }

        public JObject MeshJson(Mesh mesh)
        {
            mesh.Faces.ConvertQuadsToTriangles();
            var vertices = new JArray();
            var faces = new JArray();
            for(int i=0;i<mesh.Vertices.Count;i++) vertices.Add(PointJson(mesh.Vertices.Point3dAt(i)));
            foreach(var f in mesh.Faces) faces.Add(new JArray(f.A,f.B,f.C));
            return new JObject(new JProperty("vertices",vertices),new JProperty("faces",faces));
        }

        public void WriteMesh(string path,Mesh mesh)
        {
            // 逐项写出完整网格，避免数百万顶点和面再次膨胀为 JSON 对象树。
            string target=System.IO.Path.GetFullPath(path);
            System.IO.Directory.CreateDirectory(System.IO.Path.GetDirectoryName(target));
            string temporary=target+".tmp-"+Guid.NewGuid().ToString("N");
            try
            {
                mesh.Faces.ConvertQuadsToTriangles();
                using(var stream=new System.IO.StreamWriter(temporary,false,new System.Text.UTF8Encoding(false)))
                using(var writer=new Newtonsoft.Json.JsonTextWriter(stream))
                {
                    writer.WriteStartObject();writer.WritePropertyName("vertices");writer.WriteStartArray();
                    for(int index=0;index<mesh.Vertices.Count;index++)
                    {
                        var point=mesh.Vertices.Point3dAt(index);writer.WriteStartArray();
                        writer.WriteValue(point.X);writer.WriteValue(point.Y);writer.WriteValue(point.Z);writer.WriteEndArray();
                    }
                    writer.WriteEndArray();writer.WritePropertyName("faces");writer.WriteStartArray();
                    foreach(var face in mesh.Faces)
                    {
                        writer.WriteStartArray();writer.WriteValue(face.A);writer.WriteValue(face.B);
                        writer.WriteValue(face.C);writer.WriteEndArray();
                    }
                    writer.WriteEndArray();writer.WriteEndObject();
                }
                if(System.IO.File.Exists(target))System.IO.File.Replace(temporary,target,null);else System.IO.File.Move(temporary,target);
            }
            finally{if(System.IO.File.Exists(temporary))System.IO.File.Delete(temporary);}
        }

        public Mesh BuildTerrain(IList<Point3d> worldPoints, IList<IList<Point3d>> fixedEdges,
                                 Polyline boundary, IList<Polyline> holes)
        { return BuildTerrainCore(worldPoints,fixedEdges,boundary,holes,false); }

        public Mesh BuildTerrainMeshPatch(IList<Point3d> worldPoints, IList<IList<Point3d>> fixedEdges,
                                          Polyline boundary, IList<Polyline> holes)
        { return BuildTerrainCore(worldPoints,fixedEdges,boundary,holes,true); }

        public Mesh BuildTerrain(IList<Point3d> worldPoints,IList<IList<Point3d>> fixedEdges,
                                 Polyline boundary,IList<Polyline> holes,bool automaticBoundary,double boundaryGapFactor)
        { return BuildTerrainWithRange(worldPoints,fixedEdges,boundary,holes,false,automaticBoundary,boundaryGapFactor,IndependentElevationPoints(worldPoints,fixedEdges)); }

        public Mesh BuildTerrainMeshPatch(IList<Point3d> worldPoints,IList<IList<Point3d>> fixedEdges,
                                          Polyline boundary,IList<Polyline> holes,bool automaticBoundary,double boundaryGapFactor)
        { return BuildTerrainWithRange(worldPoints,fixedEdges,boundary,holes,true,automaticBoundary,boundaryGapFactor,IndependentElevationPoints(worldPoints,fixedEdges)); }

        public Mesh BuildTerrainMeshPatch(IList<Point3d> worldPoints,IList<IList<Point3d>> fixedEdges,
                                          Polyline boundary,IList<Polyline> holes,bool automaticBoundary,double boundaryGapFactor,IList<Point3d> independentElevationPoints)
        { return BuildTerrainWithRange(worldPoints,fixedEdges,boundary,holes,true,automaticBoundary,boundaryGapFactor,independentElevationPoints); }

        public static List<Point3d> IndependentElevationPoints(IList<Point3d> points,IList<IList<Point3d>> contours)
        {
            var occurrences=new Dictionary<Point3d,int>();
            foreach(var line in contours)foreach(var point in line){int count;occurrences.TryGetValue(point,out count);occurrences[point]=count+1;}
            var result=new List<Point3d>();
            foreach(var point in points){int count;if(occurrences.TryGetValue(point,out count) && count>0)occurrences[point]=count-1;else result.Add(point);}
            if(occurrences.Values.Any(count=>count!=0))throw new ArgumentException("独立测点识别缺少完整等高线来源顶点");
            return result;
        }

        static bool TerrainScatterHasArea(IList<Point3d> points)
        {
            if(points==null || points.Count<3)return false;
            var a=points[0];int second=1;
            while(second<points.Count && points[second].X==a.X && points[second].Y==a.Y)second++;
            if(second==points.Count)return false;var b=points[second];
            return points.Any(c=>(b.X-a.X)*(c.Y-a.Y)-(b.Y-a.Y)*(c.X-a.X)!=0);
        }

        Mesh BuildTerrainWithRange(IList<Point3d> worldPoints,IList<IList<Point3d>> fixedEdges,
                                   Polyline boundary,IList<Polyline> holes,bool meshPatch,bool automaticBoundary,double boundaryGapFactor,IList<Point3d> independentElevationPoints)
        {
            LastTerrainBoundaryReport=null;
            if(Double.IsNaN(boundaryGapFactor) || Double.IsInfinity(boundaryGapFactor) || boundaryGapFactor<2)
                throw new ArgumentException("自动范围的邻接跨度倍数必须为不小于 2 的有限值");
            if(boundary==null && holes!=null && holes.Count>0)throw new ArgumentException("含孔洞地形必须提供闭合外边界");
            // 范围折线只有 XY 裁剪语义。先按源点建完整网，避免用户在 Z=0 画的边界改变源高程。
            var mesh=BuildTerrainCore(worldPoints,fixedEdges,null,null,meshPatch);
            try
            {
                LastTerrainBoundaryReport=new JObject(new JProperty("mode",boundary==null ? (automaticBoundary ? "automatic_local_spacing" : "source_hull") : "explicit_planar_boundary"),
                    new JProperty("input_vertex_count",mesh.Vertices.Count),new JProperty("input_face_count",mesh.Faces.Count),
                    new JProperty("boundary_gap_factor",boundaryGapFactor),new JProperty("source_elevations_preserved",true));
                if(boundary!=null)
                {
                    var clipped=ClipTerrainPlanarRange(mesh,boundary,holes??new List<Polyline>());
                    mesh.Dispose();mesh=clipped;
                }
                else if(automaticBoundary)
                {
                    Mesh support=null;
                    try
                    {
                        if(independentElevationPoints!=null && independentElevationPoints.Count<worldPoints.Count && TerrainScatterHasArea(independentElevationPoints))
                        {
                            support=BuildTerrainCore(independentElevationPoints,new List<IList<Point3d>>(),null,null,meshPatch);
                            TrimTerrainUnsupportedFaces(support,boundaryGapFactor,new JObject());
                        }
                        TrimTerrainUnsupportedFaces(mesh,boundaryGapFactor,LastTerrainBoundaryReport,support);
                    }
                    finally{if(support!=null)support.Dispose();}
                }
                if(mesh==null || !mesh.IsValid || mesh.Faces.Count==0)throw new InvalidOperationException("指定地形范围没有有效三角面，请核对闭合边界或点云覆盖范围");
                mesh.Normals.ComputeNormals();mesh.Compact();
                LastTerrainBoundaryReport["output_vertex_count"]=mesh.Vertices.Count;
                LastTerrainBoundaryReport["output_face_count"]=mesh.Faces.Count;
                LastTerrainBoundaryReport["explicit_boundary_xy_only"]=boundary!=null;
                LastTerrainBoundaryReport["hole_count"]=holes==null ? 0 : holes.Count;
                return mesh;
            }
            catch{mesh.Dispose();throw;}
        }

        static void TrimTerrainUnsupportedFaces(Mesh mesh,double gapFactor,JObject report,Mesh independentSupport=null)
        {
            mesh.Faces.ConvertQuadsToTriangles();
            var neighbors=new List<int>[mesh.Vertices.Count];
            for(int n=0;n<neighbors.Length;n++)neighbors[n]=new List<int>();
            var edges=new HashSet<long>(new TerrainEdgeComparer());
            foreach(var face in mesh.Faces)
            foreach(var pair in new[]{new[]{face.A,face.B},new[]{face.B,face.C},new[]{face.C,face.A}})
                if(edges.Add(TerrainEdgeKey(pair[0],pair[1])))
                {neighbors[pair[0]].Add(pair[1]);neighbors[pair[1]].Add(pair[0]);}
            var spacing=new double[neighbors.Length];
            for(int n=0;n<spacing.Length;n++)
            {
                var p=mesh.Vertices.Point3dAt(n);
                var distances=neighbors[n].Select(other=>TerrainXYDistance(p,mesh.Vertices.Point3dAt(other))).Where(distance=>distance>0).OrderBy(distance=>distance).Take(6).ToArray();
                if(distances.Length==0)continue;
                int middle=distances.Length/2;spacing[n]=distances.Length%2==0 ? (distances[middle-1]+distances[middle])/2 : distances[middle];
            }
            // 孤立域外点自身的邻边都很长，必须有相邻采样支持才接受较大的局部点距。
            // 采用邻点原始尺度作一次上限，真实稀疏区的邻点仍保持同样尺度。
            var initialSpacing=(double[])spacing.Clone();
            for(int n=0;n<spacing.Length;n++)
            {
                var nearby=neighbors[n].Select(other=>initialSpacing[other]).Where(value=>value>0).OrderBy(value=>value).ToArray();
                if(nearby.Length==0)continue;int middle=nearby.Length/2;
                double supported=nearby.Length%2==0 ? (nearby[middle-1]+nearby[middle])/2 : nearby[middle];
                spacing[n]=Math.Min(initialSpacing[n],2*supported);
            }
            var excluded=new List<int>();double removedArea=0;
            for(int n=0;n<mesh.Faces.Count;n++)
            {
                var face=mesh.Faces[n];bool unsupported=false;
                foreach(var pair in new[]{new[]{face.A,face.B},new[]{face.B,face.C},new[]{face.C,face.A}})
                {
                    double local=Math.Max(spacing[pair[0]],spacing[pair[1]]);
                    if(local>0 && TerrainXYDistance(mesh.Vertices.Point3dAt(pair[0]),mesh.Vertices.Point3dAt(pair[1]))>gapFactor*local)
                    {unsupported=true;break;}
                }
                if(unsupported)
                {
                    excluded.Add(n);var a=mesh.Vertices.Point3dAt(face.A);var b=mesh.Vertices.Point3dAt(face.B);var c=mesh.Vertices.Point3dAt(face.C);
                    removedArea+=Math.Abs((b.X-a.X)*(c.Y-a.Y)-(b.Y-a.Y)*(c.X-a.X))/2;
                }
            }
            // 自动范围只从现有外裸边剥除连续的无支持面；密闭等高线内部的扇形长边不能被挖成孔洞。
            // 显式孔洞由闭合范围裁剪负责。所有邻接均按实际双精度顶点索引，避免拓扑合并不同源点。
            int candidateCount=excluded.Count;var boundaryEdges=new HashSet<long>(new TerrainEdgeComparer());
            foreach(var face in mesh.Faces)
            foreach(var pair in new[]{new[]{face.A,face.B},new[]{face.B,face.C},new[]{face.C,face.A}})
            {long key=TerrainEdgeKey(pair[0],pair[1]);if(!boundaryEdges.Add(key))boundaryEdges.Remove(key);}
            var firstFace=new Dictionary<long,int>(new TerrainEdgeComparer());var adjacency=new Dictionary<int,List<int>>();
            var reached=new HashSet<int>();var pending=new Queue<int>();
            foreach(int index in excluded)
            {
                adjacency[index]=new List<int>();var face=mesh.Faces[index];
                foreach(var pair in new[]{new[]{face.A,face.B},new[]{face.B,face.C},new[]{face.C,face.A}})
                {
                    long key=TerrainEdgeKey(pair[0],pair[1]);int other;
                    if(firstFace.TryGetValue(key,out other)){adjacency[index].Add(other);adjacency[other].Add(index);}else firstFace.Add(key,index);
                    if(boundaryEdges.Contains(key) && reached.Add(index))pending.Enqueue(index);
                }
            }
            while(pending.Count>0)
                foreach(int other in adjacency[pending.Dequeue()])if(reached.Add(other))pending.Enqueue(other);
            excluded=excluded.Where(index=>reached.Contains(index)).ToList();removedArea=0;
            int supportedFaces=0;
            if(independentSupport!=null && excluded.Count>0)
            using(var support=new TerrainScatterSupport(independentSupport))
            {
                var unsupportedOuter=new List<int>();
                foreach(int index in excluded)
                {
                    var face=mesh.Faces[index];
                    if(support.Covers(mesh.Vertices.Point3dAt(face.A),mesh.Vertices.Point3dAt(face.B),mesh.Vertices.Point3dAt(face.C)))supportedFaces++;
                    else unsupportedOuter.Add(index);
                }
                excluded=unsupportedOuter;
            }
            foreach(int index in excluded)
            {var face=mesh.Faces[index];var a=mesh.Vertices.Point3dAt(face.A);var b=mesh.Vertices.Point3dAt(face.B);var c=mesh.Vertices.Point3dAt(face.C);removedArea+=Math.Abs((b.X-a.X)*(c.Y-a.Y)-(b.Y-a.Y)*(c.X-a.X))/2;}
            int oldVertices=mesh.Vertices.Count;mesh.Faces.DeleteFaces(excluded);mesh.Compact();
            report["unsupported_candidate_face_count"]=candidateCount;
            report["retained_internal_candidate_face_count"]=candidateCount-excluded.Count;
            report["removed_face_count"]=excluded.Count;report["removed_source_vertex_count"]=oldVertices-mesh.Vertices.Count;
            report["removed_xy_area"]=removedArea;report["local_spacing_rule"]="median_of_six_shortest_xy_adjacency_edges; capped_at_two_times_neighbor_median; larger_endpoint_spacing";
            report["automatic_boundary_rule"]="unsupported_faces_reachable_from_original_naked_edges";
            report["independent_scatter_support_rule"]="restore_only_original_faces_fully_covered_by_independently_trimmed_scatter_domain";
            report["independent_scatter_supported_face_count"]=supportedFaces;
            report["independent_scatter_support_face_count"]=independentSupport==null ? 0 : independentSupport.Faces.Count;
        }

        sealed class TerrainScatterSupport : IDisposable
        {
            readonly Mesh Mesh;readonly RTree Index=new RTree();
            public TerrainScatterSupport(Mesh mesh)
            {
                Mesh=mesh;
                for(int n=0;n<mesh.Faces.Count;n++)
                {
                    var face=mesh.Faces[n];var a=mesh.Vertices.Point3dAt(face.A);var b=mesh.Vertices.Point3dAt(face.B);var c=mesh.Vertices.Point3dAt(face.C);
                    Index.Insert(new BoundingBox(new Point3d(Math.Min(a.X,Math.Min(b.X,c.X)),Math.Min(a.Y,Math.Min(b.Y,c.Y)),0),new Point3d(Math.Max(a.X,Math.Max(b.X,c.X)),Math.Max(a.Y,Math.Max(b.Y,c.Y)),0)),n);
                }
            }
            public bool Covers(Point3d a,Point3d b,Point3d c)
            {
                var subject=new List<Point2d>{new Point2d(0,0),new Point2d(b.X-a.X,b.Y-a.Y),new Point2d(c.X-a.X,c.Y-a.Y)};
                double area=Area(subject);if(area<=0)return false;double covered=0;
                var box=new BoundingBox(new Point3d(Math.Min(a.X,Math.Min(b.X,c.X)),Math.Min(a.Y,Math.Min(b.Y,c.Y)),0),new Point3d(Math.Max(a.X,Math.Max(b.X,c.X)),Math.Max(a.Y,Math.Max(b.Y,c.Y)),0));
                Index.Search(box,(sender,args)=>
                {
                    var face=Mesh.Faces[args.Id];var vertices=new[]{Mesh.Vertices.Point3dAt(face.A),Mesh.Vertices.Point3dAt(face.B),Mesh.Vertices.Point3dAt(face.C)};
                    var clip=vertices.Select(p=>new Point2d(p.X-a.X,p.Y-a.Y)).ToArray();
                    double sign=Cross(clip[0],clip[1],clip[2])>=0 ? 1 : -1;
                    var polygon=new List<Point2d>(subject);
                    for(int edge=0;edge<3 && polygon.Count>0;edge++)
                    {
                        var first=clip[edge];var last=clip[(edge+1)%3];var output=new List<Point2d>();var previous=polygon[polygon.Count-1];double before=sign*Cross(first,last,previous);
                        foreach(var current in polygon)
                        {
                            double after=sign*Cross(first,last,current);
                            if((before>=0)!=(after>=0)){double t=before/(before-after);output.Add(new Point2d(previous.X+t*(current.X-previous.X),previous.Y+t*(current.Y-previous.Y)));}
                            if(after>=0)output.Add(current);previous=current;before=after;
                        }
                        polygon=output;
                    }
                    covered+=Area(polygon);
                });
                return area-covered<=2.2204460492503131e-16*Math.Max(1,area)*4096;
            }
            static double Cross(Point2d a,Point2d b,Point2d c){return (b.X-a.X)*(c.Y-a.Y)-(b.Y-a.Y)*(c.X-a.X);}
            static double Area(IList<Point2d> polygon){double sum=0;if(polygon.Count<3)return 0;var origin=polygon[0];for(int n=1;n+1<polygon.Count;n++)sum+=Cross(origin,polygon[n],polygon[n+1]);return Math.Abs(sum)/2;}
            public void Dispose(){Index.Dispose();}
        }

        static double TerrainXYDistance(Point3d a,Point3d b)
        {double x=a.X-b.X,y=a.Y-b.Y;return Math.Sqrt(x*x+y*y);}

        Mesh ClipTerrainPlanarRange(Mesh source,Polyline boundary,IList<Polyline> holes)
        {
            var anchor=source.Vertices.Point3dAt(0);anchor.Z=0;
            var sourceLocal=source.DuplicateMesh();sourceLocal.Transform(Transform.Translation(-anchor.X,-anchor.Y,0));
            var projected=sourceLocal.DuplicateMesh();
            for(int n=0;n<projected.Vertices.Count;n++){var p=projected.Vertices.Point3dAt(n);p.Z=0;projected.Vertices.SetVertex(n,p);}
            var curves=new List<PolylineCurve>();Mesh[] parts=null;
            try
            {
                foreach(var loop in new[]{boundary}.Concat(holes))
                {
                    if(loop==null || !loop.IsClosed || loop.Count<4)throw new ArgumentException("地形范围与孔洞必须为至少三个不同顶点的闭合折线");
                    var curve=new PolylineCurve(loop.Select(p=>new Point3d(p.X-anchor.X,p.Y-anchor.Y,0)));
                    using(var mass=AreaMassProperties.Compute(curve))
                        if(!curve.IsValid || mass==null || Math.Abs(mass.Area)<=0){curve.Dispose();throw new ArgumentException("地形范围折线没有有效平面面积");}
                    curves.Add(curve);
                }
                double splitTolerance=Math.Min(Tolerance,1e-7);
                // Rhino 的投影折线分割可能忽略落在面内部的共面线段，改以闭合范围的竖直原生网墙切分。
                using(var cutter=new Mesh())
                {
                    cutter.Vertices.UseDoublePrecisionVertices=true;
                    foreach(var curve in curves)
                    {
                        Polyline line;if(!curve.TryGetPolyline(out line))throw new InvalidOperationException("范围裁剪折线读取失败");
                        for(int n=0;n+1<line.Count;n++)
                        {
                            var a=line[n];var b=line[n+1];if(a==b)continue;int start=cutter.Vertices.Count;
                            cutter.Vertices.Add(a.X,a.Y,-1);cutter.Vertices.Add(b.X,b.Y,-1);cutter.Vertices.Add(b.X,b.Y,1);cutter.Vertices.Add(a.X,a.Y,1);cutter.Faces.AddFace(start,start+1,start+2,start+3);
                        }
                    }
                    cutter.Faces.ConvertQuadsToTriangles();cutter.Normals.ComputeNormals();
                    using(var log=new Rhino.FileIO.TextLog())parts=projected.Split(new[]{cutter},splitTolerance,false,log,System.Threading.CancellationToken.None,null);
                }
                if(parts==null || parts.Length==0)parts=new[]{projected.DuplicateMesh()};
                double oldArea=TerrainProjectedArea(projected),splitArea=parts.Sum(part=>TerrainProjectedArea(part));
                if(Math.Abs(oldArea-splitArea)>Math.Max(1e-8,oldArea*1e-9))throw new InvalidOperationException("地形范围原生分割前后平面面积不守恒");
                var result=new Mesh();result.Vertices.UseDoublePrecisionVertices=true;
                using(var facets=new RTree())
                using(var rangeVertices=new RTree())
                using(var sourceVertices=new RTree())
                {
                    var rangePoints=new List<Point3d>();
                    foreach(var curve in curves){Polyline line;curve.TryGetPolyline(out line);foreach(var point in line.Take(line.Count-1)){rangeVertices.Insert(point,rangePoints.Count);rangePoints.Add(point);}}
                    for(int n=0;n<projected.Faces.Count;n++)
                    {
                        var f=projected.Faces[n];var box=new BoundingBox(new[]{projected.Vertices.Point3dAt(f.A),projected.Vertices.Point3dAt(f.B),projected.Vertices.Point3dAt(f.C)});box.Inflate(splitTolerance);facets.Insert(box,n);
                    }
                    var originals=new Dictionary<Point2d,Point3d>();double coordinateScale=1;
                    for(int n=0;n<sourceLocal.Vertices.Count;n++)
                    {
                        var p=sourceLocal.Vertices.Point3dAt(n);originals[new Point2d(p.X,p.Y)]=p;
                        sourceVertices.Insert(new Point3d(p.X,p.Y,0),n);
                        coordinateScale=Math.Max(coordinateScale,Math.Max(Math.Abs(p.X),Math.Abs(p.Y)));
                    }
                    // 仅恢复原生分割的浮点舍入，不能用工程容差把真实裁剪交点吸附成测量点。
                    double identityTolerance=Math.Min(splitTolerance,Math.Min(1e-8,Math.Max(1e-10,64*2.2204460492503131e-16*coordinateScale)));
                    var exactResult=new Dictionary<Point3d,int>();int rejected=0;
                    foreach(var part in parts)
                    {
                        part.Faces.ConvertQuadsToTriangles();
                        foreach(var face in part.Faces)
                        {
                            var vertices=new[]{part.Vertices.Point3dAt(face.A),part.Vertices.Point3dAt(face.B),part.Vertices.Point3dAt(face.C)};
                            var center=(vertices[0]+vertices[1]+vertices[2])/3;
                            bool inside=TerrainRangeContains(center,curves,splitTolerance);
                            // 原生分割必须使每一非退化面完整位于同一侧；不能只靠面中心接受跨范围面。
                            bool crossed=vertices.Any(p=>TerrainRangeContainsStrictOpposite(p,curves,splitTolerance,inside));
                            foreach(var pair in new[]{new[]{0,1},new[]{1,2},new[]{2,0}})
                            {
                                if(crossed)break;
                                using(var edge=new LineCurve(vertices[pair[0]],vertices[pair[1]]))
                                {
                                    edge.Domain=new Interval(0,1);var cuts=new List<double>{0,1};
                                    foreach(var curve in curves)
                                    using(var intersections=Intersection.CurveCurve(edge,curve,splitTolerance,splitTolerance))
                                        if(intersections!=null)foreach(var item in intersections)
                                        {if(item.IsPoint)cuts.Add(item.ParameterA);else if(item.IsOverlap){cuts.Add(item.OverlapA.T0);cuts.Add(item.OverlapA.T1);}}
                                    cuts.Sort();for(int n=0;n+1<cuts.Count;n++)
                                        if(cuts[n+1]-cuts[n]>1e-12 && TerrainRangeContainsStrictOpposite(edge.PointAt((cuts[n]+cuts[n+1])/2),curves,splitTolerance,inside)){crossed=true;break;}
                                }
                            }
                            // 小孔洞完全落在一个三角面内时，三边与面中心可能均在域内，仍必须检出。
                            if(!crossed)
                            {
                                var box=new BoundingBox(vertices);box.Inflate(splitTolerance);
                                rangeVertices.Search(box,(sender,args)=>
                                {if(TerrainTriangleStrictlyContains(rangePoints[args.Id],vertices,splitTolerance))crossed=true;});
                            }
                            if(crossed)throw new InvalidOperationException("原生地形范围分割仍有三角面跨越闭合边界或孔洞");
                            if(!inside){rejected++;continue;}
                            var mapped=new int[3];
                            for(int n=0;n<3;n++)
                            {
                                var xy=vertices[n];Point3d point;
                                if(!originals.TryGetValue(new Point2d(xy.X,xy.Y),out point))
                                {
                                    int sourceId=-1,candidates=0;
                                    sourceVertices.Search(new Sphere(new Point3d(xy.X,xy.Y,0),identityTolerance),(sender,args)=>
                                    {if(TerrainXYDistance(xy,sourceLocal.Vertices.Point3dAt(args.Id))<=identityTolerance){sourceId=args.Id;candidates++;}});
                                    if(candidates>1)throw new InvalidOperationException("裁剪顶点在浮点舍入范围内对应多个真实源点，不能猜测来源");
                                    point=sourceId>=0 ? sourceLocal.Vertices.Point3dAt(sourceId) : TerrainFacetHeight(xy,sourceLocal,facets,splitTolerance);
                                }
                                int id;if(!exactResult.TryGetValue(point,out id)){id=result.Vertices.Add(point);exactResult.Add(point,id);}mapped[n]=id;
                            }
                            if(mapped[0]!=mapped[1] && mapped[1]!=mapped[2] && mapped[2]!=mapped[0])result.Faces.AddFace(mapped[0],mapped[1],mapped[2]);
                        }
                    }
                    var usedSources=new HashSet<Point3d>();
                    foreach(var face in result.Faces)
                    {usedSources.Add(result.Vertices.Point3dAt(face.A));usedSources.Add(result.Vertices.Point3dAt(face.B));usedSources.Add(result.Vertices.Point3dAt(face.C));}
                    int requiredSources=0,missingSources=0;
                    foreach(var point in originals.Values)
                    {
                        var xy=new Point3d(point.X,point.Y,0);if(!TerrainRangeContains(xy,curves,identityTolerance))continue;
                        requiredSources++;if(!usedSources.Contains(point))missingSources++;
                    }
                    if(missingSources>0)throw new InvalidOperationException("原生地形范围裁剪遗漏或改变有效域内源点："+missingSources+" 个原始 XYZ 未被实际三角面引用");
                    LastTerrainBoundaryReport["removed_face_count"]=rejected;
                    LastTerrainBoundaryReport["removed_xy_area"]=oldArea-TerrainProjectedArea(result);
                    LastTerrainBoundaryReport["generated_boundary_vertex_count"]=exactResult.Keys.Count(p=>!originals.ContainsKey(new Point2d(p.X,p.Y)));
                    LastTerrainBoundaryReport["boundary_elevation_source"]="linear_interpolation_on_original_triangle";
                    LastTerrainBoundaryReport["required_source_vertex_count"]=requiredSources;
                    LastTerrainBoundaryReport["required_source_xyz_exact_and_face_referenced"]=true;
                }
                result.Transform(Transform.Translation(anchor.X,anchor.Y,0));return result;
            }
            finally{sourceLocal.Dispose();projected.Dispose();foreach(var curve in curves)curve.Dispose();if(parts!=null)foreach(var part in parts)part.Dispose();}
        }

        static bool TerrainRangeContains(Point3d point,IList<PolylineCurve> loops,double tolerance)
        {return loops[0].Contains(point,Plane.WorldXY,tolerance)!=PointContainment.Outside && !loops.Skip(1).Any(loop=>loop.Contains(point,Plane.WorldXY,tolerance)==PointContainment.Inside);}

        static bool TerrainRangeContainsStrictOpposite(Point3d point,IList<PolylineCurve> loops,double tolerance,bool inside)
        {
            var outer=loops[0].Contains(point,Plane.WorldXY,tolerance);var holes=loops.Skip(1).Select(loop=>loop.Contains(point,Plane.WorldXY,tolerance)).ToArray();
            if(outer==PointContainment.Coincident || holes.Any(value=>value==PointContainment.Coincident))return false;
            return (outer!=PointContainment.Outside && !holes.Any(value=>value==PointContainment.Inside))!=inside;
        }

        static double TerrainProjectedArea(Mesh mesh)
        {
            double area=0;foreach(var face in mesh.Faces){var a=mesh.Vertices.Point3dAt(face.A);var b=mesh.Vertices.Point3dAt(face.B);var c=mesh.Vertices.Point3dAt(face.C);area+=Math.Abs((b.X-a.X)*(c.Y-a.Y)-(b.Y-a.Y)*(c.X-a.X))/2;}return area;
        }

        static bool TerrainTriangleStrictlyContains(Point3d p,Point3d[] triangle,double tolerance)
        {
            var a=triangle[0];var b=triangle[1];var c=triangle[2];double denominator=(b.Y-c.Y)*(a.X-c.X)+(c.X-b.X)*(a.Y-c.Y);if(denominator==0)return false;
            double u=((b.Y-c.Y)*(p.X-c.X)+(c.X-b.X)*(p.Y-c.Y))/denominator;
            double v=((c.Y-a.Y)*(p.X-c.X)+(a.X-c.X)*(p.Y-c.Y))/denominator;
            double epsilon=tolerance/Math.Max(tolerance,Math.Min(TerrainXYDistance(a,b),Math.Min(TerrainXYDistance(b,c),TerrainXYDistance(c,a))));
            return u>epsilon && v>epsilon && 1-u-v>epsilon;
        }

        static Point3d TerrainFacetHeight(Point3d xy,Mesh source,RTree facets,double tolerance)
        {
            double? height=null;facets.Search(new Sphere(new Point3d(xy.X,xy.Y,0),tolerance),(sender,args)=>
            {
                var face=source.Faces[args.Id];var a=source.Vertices.Point3dAt(face.A);var b=source.Vertices.Point3dAt(face.B);var c=source.Vertices.Point3dAt(face.C);
                double denominator=(b.Y-c.Y)*(a.X-c.X)+(c.X-b.X)*(a.Y-c.Y);if(denominator==0)return;
                double u=((b.Y-c.Y)*(xy.X-c.X)+(c.X-b.X)*(xy.Y-c.Y))/denominator;
                double v=((c.Y-a.Y)*(xy.X-c.X)+(a.X-c.X)*(xy.Y-c.Y))/denominator;double w=1-u-v;
                double baryTolerance=tolerance/Math.Max(tolerance,Math.Min(TerrainXYDistance(a,b),Math.Min(TerrainXYDistance(b,c),TerrainXYDistance(c,a))));
                if(u>=-baryTolerance && v>=-baryTolerance && w>=-baryTolerance)
                {
                    double z=u*a.Z+v*b.Z+w*c.Z;if(height.HasValue && Math.Abs(height.Value-z)>tolerance)throw new InvalidOperationException("裁剪新顶点在源三角面上具有矛盾高程");height=z;
                }
            });
            if(!height.HasValue)throw new InvalidOperationException("裁剪新增顶点不在原始地形三角面上，不能生成高程");return new Point3d(xy.X,xy.Y,height.Value);
        }

        Mesh BuildTerrainCore(IList<Point3d> worldPoints, IList<IList<Point3d>> fixedEdges,
                              Polyline boundary, IList<Polyline> holes,bool meshPatch)
        {
            if(worldPoints.Count<3) throw new ArgumentException("地形至少需要三个有效高程点");
            var terrainWatch=System.Diagnostics.Stopwatch.StartNew();
            bool traceTerrain=!String.IsNullOrEmpty(System.Environment.GetEnvironmentVariable("QX_TERRAIN_TIMING"));
            Action<string> trace=phase=>{if(traceTerrain)Console.WriteLine("TERRAIN_PHASE "+phase+" "+terrainWatch.Elapsed.TotalSeconds.ToString("F4",System.Globalization.CultureInfo.InvariantCulture));};
            var anchor=worldPoints[0];
            // 局部平移保护大地坐标下的网格精度，回传前完整还原。
            var points=worldPoints.Select(p=>new Point3d(p.X-anchor.X,p.Y-anchor.Y,p.Z-anchor.Z)).ToList();
            var edges=fixedEdges.Select(e=>e.Select(p=>new Point3d(p.X-anchor.X,p.Y-anchor.Y,p.Z-anchor.Z)).ToList()).ToList();
            foreach(var edge in edges)points.AddRange(edge);
            Mesh mesh;
            {
                if(boundary==null && holes!=null && holes.Count>0) throw new ArgumentException("含孔洞地形必须提供外边界");
                if(boundary!=null)
                    foreach(var loop in new[]{boundary}.Concat(holes??new List<Polyline>()))
                    {
                        if(!loop.IsClosed)throw new ArgumentException("地形边界和孔洞必须为闭合有高程折线");
                        var local=loop.Select(p=>new Point3d(p.X-anchor.X,p.Y-anchor.Y,p.Z-anchor.Z)).ToList();
                        points.AddRange(local);edges.Add(local);
                    }
                points=points.Distinct().ToList();
                var elevationByXY=new Dictionary<Point2d,double>();
                foreach(var point in points)
                {
                    var xy=new Point2d(point.X,point.Y);double oldZ;
                    if(elevationByXY.TryGetValue(xy,out oldZ) && oldZ!=point.Z)
                        throw new ArgumentException("同一平面位置具有不同源高程，不能生成单值地形");
                    elevationByXY[xy]=point.Z;
                }
                trace("source_validation");
                // 8.1 的固定边必须与投影平面一致；原生算法只决定 XY 拓扑，随后按原始点恢复 Z。
                var planar=points.Select(p=>new Point3d(p.X,p.Y,0)).ToList();
                var planarEdges=edges.Select(e=>(IEnumerable<Point3d>)e.Select(p=>new Point3d(p.X,p.Y,0)).ToList()).ToList();
                if(meshPatch)
                {
                    // MeshPatch 的两侧约束接收全部等高线，闭合等高线不被误作地形孔洞。
                    var bothSides=planarEdges.Select(line=>(Curve)new PolylineCurve(line)).ToArray();
                    var innerHoles=(holes??new List<Polyline>()).Select(loop=>(Curve)new PolylineCurve(loop.Select(p=>new Point3d(p.X-anchor.X,p.Y-anchor.Y,0)))).ToArray();
                    var outer=boundary==null ? TerrainOuterHull(planar) : new Polyline(boundary.Select(p=>new Point3d(p.X-anchor.X,p.Y-anchor.Y,0)));
                    // 约束曲线已经携带其全部顶点，同一坐标无需再作为散点重复送入原生算法。
                    // 只避免重复提交；完整源点、完整约束及建网后的逐点逐边核验均保留。
                    var constrainedPoints=new HashSet<Point3d>(planarEdges.SelectMany(line=>line));
                    var innerPoints=planar.Where(point=>!constrainedPoints.Contains(point)).ToList();
                    trace("native_input_prepared_"+planar.Count+"_unique_points_"+innerPoints.Count+"_extra_points");
                    try {mesh=Mesh.CreatePatch(outer,0.01,null,innerHoles,bothSides,innerPoints,true,1);}
                    finally {foreach(var curve in bothSides)curve.Dispose();foreach(var curve in innerHoles)curve.Dispose();}
                }
                else if(boundary==null && planarEdges.Count>0)
                {
                    // 固定线中含闭合等高线时，Rhino 8.1 可能只返回闭合线内的局部网。
                    // 无显式边界时始终先取全部输入点的原生外包，再连同固定线约束建网。
                    using(var envelope=Mesh.CreateFromTessellation(planar,null,Plane.WorldXY,false))
                    {
                        trace("native_outer_boundary");
                        if(envelope==null || !envelope.IsValid || envelope.Faces.Count==0)
                            throw new InvalidOperationException("Rhino 未能生成覆盖全部输入点的原生地形外边界");
                        var bounded=new List<IEnumerable<Point3d>>();bounded.AddRange(envelope.GetNakedEdges().Select(line=>(IEnumerable<Point3d>)line));bounded.AddRange(planarEdges);
                        mesh=Mesh.CreateFromTessellation(planar,bounded,Plane.WorldXY,false);
                    }
                }
                else mesh=Mesh.CreateFromTessellation(planar,planarEdges,Plane.WorldXY,false);
                trace("native_constrained_mesh");
                if(mesh!=null)
                {
                    mesh.Vertices.UseDoublePrecisionVertices=true;
                    var exactSources=new Dictionary<Point3d,int>();
                    for(int n=0;n<planar.Count;n++)exactSources.Add(planar[n],n);
                    using(var lookup=new RTree())
                    {
                        bool indexed=false;
                        for(int n=0;n<mesh.Vertices.Count;n++)
                        {
                            var point=mesh.Vertices.Point3dAt(n);int source;
                            if(!exactSources.TryGetValue(point,out source))
                            {
                                // 仅在原生网格坐标有舍入时，在声明容差内用原生空间索引找最近源点。
                                if(!indexed)
                                {
                                    for(int p=0;p<planar.Count;p++)if(!lookup.Insert(planar[p],p))throw new InvalidOperationException("地形源点空间索引失败");
                                    indexed=true;
                                }
                                source=-1;double distance=Tolerance;
                                lookup.Search(new Sphere(point,Tolerance),(sender,args)=>
                                {
                                    double current=planar[args.Id].DistanceTo(point);
                                    if(current<=distance && (source<0 || current<distance || args.Id<source)){distance=current;source=args.Id;}
                                });
                            }
                            if(source<0 || planar[source].DistanceTo(point)>Tolerance)throw new InvalidOperationException("原生约束建网生成了无来源顶点，拒绝猜测高程");
                            mesh.Vertices.SetVertex(n,points[source]);
                        }
                    }
                    trace("source_xyz_restored");
                    if(boundary!=null)
                    {
                        var loops=new[]{boundary}.Concat(holes??new List<Polyline>()).Select(loop=>new PolylineCurve(loop.Select(p=>new Point3d(p.X-anchor.X,p.Y-anchor.Y,0)))).ToArray();
                        var excluded=new List<int>();
                        for(int n=0;n<mesh.Faces.Count;n++)
                        {
                            var f=mesh.Faces[n];var center=(mesh.Vertices.Point3dAt(f.A)+mesh.Vertices.Point3dAt(f.B)+mesh.Vertices.Point3dAt(f.C))/3;center.Z=0;
                            if(loops[0].Contains(center,Plane.WorldXY,Tolerance)==PointContainment.Outside
                                || loops.Skip(1).Any(loop=>loop.Contains(center,Plane.WorldXY,Tolerance)!=PointContainment.Outside))excluded.Add(n);
                        }
                        mesh.Faces.DeleteFaces(excluded);mesh.Compact();foreach(var loop in loops)loop.Dispose();
                    }
                }
            }
            if(mesh==null || !mesh.IsValid || mesh.Faces.Count==0)
            {
                string reason="返回空网格";
                if(mesh!=null)mesh.IsValidWithLog(out reason);
                throw new InvalidOperationException("Rhino 原生地形建网失败："+reason);
            }
            CheckTerrainSourceIntegrity(mesh,points,edges,boundary,holes,anchor);
            trace("source_integrity");
            mesh.Vertices.UseDoublePrecisionVertices=true;
            mesh.Transform(Transform.Translation(anchor.X,anchor.Y,anchor.Z));
            mesh.Faces.ConvertQuadsToTriangles();
            // 上面的源点校验逐一确认完整 XYZ 被有效面引用，无需再在每个已知顶点作射线插值。
            return mesh;
        }

        static Polyline TerrainOuterHull(IList<Point3d> points)
        {
            // 明确外边界，避免 MeshPatch 的基础矩形裁剪误删位于外包上的源点。
            // 外包仅描述边界；完整点集仍送入建网，不抽稀内部或边界测量点。
            var ordered=points.ToList();ordered.Sort((a,b)=>{int x=a.X.CompareTo(b.X);return x!=0 ? x : a.Y.CompareTo(b.Y);});
            Func<Point3d,Point3d,Point3d,double> turn=(a,b,c)=>(b.X-a.X)*(c.Y-a.Y)-(b.Y-a.Y)*(c.X-a.X);
            var hull=new List<Point3d>();
            foreach(var p in ordered)
            {while(hull.Count>=2 && turn(hull[hull.Count-2],hull[hull.Count-1],p)<=0)hull.RemoveAt(hull.Count-1);hull.Add(p);}
            int lower=hull.Count;
            for(int index=ordered.Count-2;index>=0;index--)
            {var p=ordered[index];while(hull.Count>lower && turn(hull[hull.Count-2],hull[hull.Count-1],p)<=0)hull.RemoveAt(hull.Count-1);hull.Add(p);}
            if(hull.Count<4)throw new ArgumentException("地形点的平面投影共线，不能生成地形网格");
            return new Polyline(hull);
        }

        void CheckTerrainSourceIntegrity(Mesh mesh,IList<Point3d> points,IList<List<Point3d>> constraints,
                                         Polyline boundary,IList<Polyline> holes,Point3d anchor)
        {
            // 顶点表中存在源点不代表它参加了三角网，须检查实际面引用和每条有效域内固定边。
            var sourceIds=new Dictionary<Point3d,int>();
            var sources=new List<Point3d>();double coordinateScale=1;
            foreach(var point in points)if(!sourceIds.ContainsKey(point))
            {
                sourceIds.Add(point,sources.Count);sources.Add(point);
                coordinateScale=Math.Max(coordinateScale,Math.Max(Math.Abs(point.X),Math.Max(Math.Abs(point.Y),Math.Abs(point.Z))));
            }
            // 保边身份核验使用浮点舍入量级，不能把工程建模容差内的另一条折线当成原约束。
            double identityTolerance=Math.Min(Tolerance,Math.Min(1e-8,Math.Max(1e-10,64*2.2204460492503131e-16*coordinateScale)));
            var vertexSources=new int[mesh.Vertices.Count];
            for(int n=0;n<vertexSources.Length;n++)
                if(!sourceIds.TryGetValue(mesh.Vertices.Point3dAt(n),out vertexSources[n]))
                    throw new InvalidOperationException("地形顶点缺少可核对的原始高程来源");
            var used=new HashSet<int>();var actualEdges=new HashSet<long>(new TerrainEdgeComparer());
            foreach(var face in mesh.Faces)
            {
                int a=vertexSources[face.A],b=vertexSources[face.B],c=vertexSources[face.C];used.Add(a);used.Add(b);used.Add(c);
                actualEdges.Add(TerrainEdgeKey(a,b));actualEdges.Add(TerrainEdgeKey(b,c));actualEdges.Add(TerrainEdgeKey(c,a));
            }
            var loops=boundary==null ? new PolylineCurve[0] : new[]{boundary}.Concat(holes??new List<Polyline>())
                .Select(loop=>new PolylineCurve(loop.Select(p=>new Point3d(p.X-anchor.X,p.Y-anchor.Y,0)))).ToArray();
            try
            {
                Func<Point3d,bool> required=point=>
                {
                    if(loops.Length==0)return true;point.Z=0;
                    return loops[0].Contains(point,Plane.WorldXY,identityTolerance)!=PointContainment.Outside
                        && !loops.Skip(1).Any(loop=>loop.Contains(point,Plane.WorldXY,identityTolerance)==PointContainment.Inside);
                };
                int missingPoints=sourceIds.Count(pair=>required(pair.Key) && !used.Contains(pair.Value));
                if(missingPoints>0)throw new InvalidOperationException("Rhino 地形建网遗漏有效域内实测点："+missingPoints+" 个点未参加三角面");
                int missingEdges=0;bool indexed=false;Dictionary<int,List<int>> adjacency=null;
                using(var lookup=new RTree())
                foreach(var line in constraints)for(int n=0;n+1<line.Count;n++)
                {
                    var a=line[n];var b=line[n+1];if(a==b)continue;
                    int first=sourceIds[a],last=sourceIds[b];
                    // 无裁剪边界的完整直接边不建空间索引，不逐边扫描源点。
                    if(loops.Length==0 && actualEdges.Contains(TerrainEdgeKey(first,last)))continue;
                    var cuts=new List<double>{0,1};
                    if(loops.Length>0)
                    using(var segment=new LineCurve(new Point3d(a.X,a.Y,0),new Point3d(b.X,b.Y,0)))
                    {
                        segment.Domain=new Interval(0,1);
                        foreach(var loop in loops)
                        using(var intersections=Intersection.CurveCurve(segment,loop,identityTolerance,identityTolerance))
                        {
                            if(intersections==null)throw new InvalidOperationException("地形固定边与有效域边界求交失败");
                            foreach(var item in intersections)
                            {
                                if(item.IsPoint)cuts.Add(Math.Max(0,Math.Min(1,item.ParameterA)));
                                if(item.IsOverlap)
                                {
                                    cuts.Add(Math.Max(0,Math.Min(1,item.OverlapA.T0)));
                                    cuts.Add(Math.Max(0,Math.Min(1,item.OverlapA.T1)));
                                }
                            }
                        }
                    }
                    cuts.Sort();var divisions=new List<Tuple<double,int>>();
                    foreach(double t in cuts)
                    {
                        if(divisions.Count>0 && t==divisions[divisions.Count-1].Item1)continue;
                        int source=t==0 ? first : t==1 ? last :
                            TerrainConstraintSourceAt(a+(b-a)*t,sources,sourceIds,lookup,ref indexed,identityTolerance);
                        // 仅合并舍入到同一真实源点的重复交点；不同源点之间再短的区间仍逐段核验。
                        if(divisions.Count>0 && source==divisions[divisions.Count-1].Item2
                            && (t-divisions[divisions.Count-1].Item1)*a.DistanceTo(b)<=identityTolerance)continue;
                        divisions.Add(Tuple.Create(t,source));
                    }
                    for(int part=0;part+1<divisions.Count;part++)
                    {
                        var start=divisions[part];var end=divisions[part+1];
                        if(!required(a+(b-a)*((start.Item1+end.Item1)/2)))continue;
                        if(start.Item2==end.Item2)
                            throw new InvalidOperationException("不同有效域边界交点落在同一源点，不能猜测微小施工域");
                        if(actualEdges.Contains(TerrainEdgeKey(start.Item2,end.Item2)))continue;
                        if(!TerrainConstraintHasChain(a,b,start,end,sources,actualEdges,lookup,ref indexed,ref adjacency,identityTolerance))missingEdges++;
                    }
                }
                if(missingEdges>0)throw new InvalidOperationException("Rhino 地形建网遗漏有效域内固定边："+missingEdges);
            }
            finally{foreach(var loop in loops)loop.Dispose();}
        }

        static long TerrainEdgeKey(int a,int b){return ((long)Math.Min(a,b)<<32)|(uint)Math.Max(a,b);}

        sealed class TerrainEdgeComparer:IEqualityComparer<long>
        {
            public bool Equals(long first,long second){return first==second;}
            public int GetHashCode(long edge)
            {
                // long 默认高低位异或会让相邻点号大量碰撞；只混合哈希，边身份仍按原整数精确比较。
                unchecked
                {
                    ulong value=(ulong)edge;
                    value^=value>>33;value*=0xff51afd7ed558ccdUL;
                    value^=value>>33;value*=0xc4ceb9fe1a85ec53UL;
                    value^=value>>33;return (int)(value^(value>>32));
                }
            }
        }

        void IndexTerrainSources(RTree lookup,IList<Point3d> sources,ref bool indexed)
        {
            if(indexed)return;
            for(int n=0;n<sources.Count;n++)if(!lookup.Insert(sources[n],n))
                throw new InvalidOperationException("地形固定边源点空间索引失败");
            indexed=true;
        }

        int TerrainConstraintSourceAt(Point3d intersection,IList<Point3d> sources,Dictionary<Point3d,int> sourceIds,
                                      RTree lookup,ref bool indexed,double identityTolerance)
        {
            // 求交只确定待查位置，不把插值高程写入地形；交点必须有完整 XYZ 的真实源点。
            int exact;if(sourceIds.TryGetValue(intersection,out exact))return exact;
            IndexTerrainSources(lookup,sources,ref indexed);int found=-1;double nearest=identityTolerance;
            lookup.Search(new Sphere(intersection,identityTolerance),(sender,args)=>
            {
                double distance=sources[args.Id].DistanceTo(intersection);
                if(distance<=nearest && (found<0 || distance<nearest || args.Id<found)){found=args.Id;nearest=distance;}
            });
            if(found<0)throw new InvalidOperationException("固定边与有效域边界交点缺少带原始高程的源点，拒绝猜测高程");
            return found;
        }

        bool TerrainConstraintHasChain(Point3d a,Point3d b,Tuple<double,int> start,Tuple<double,int> end,
                                       IList<Point3d> sources,HashSet<long> actualEdges,RTree lookup,ref bool indexed,
                                       ref Dictionary<int,List<int>> adjacency,double identityTolerance)
        {
            IndexTerrainSources(lookup,sources,ref indexed);
            var delta=b-a;double lengthSquared=delta.X*delta.X+delta.Y*delta.Y+delta.Z*delta.Z;
            var first=a+delta*start.Item1;var last=a+delta*end.Item1;
            var box=new BoundingBox(new Point3d(Math.Min(first.X,last.X),Math.Min(first.Y,last.Y),Math.Min(first.Z,last.Z)),
                                    new Point3d(Math.Max(first.X,last.X),Math.Max(first.Y,last.Y),Math.Max(first.Z,last.Z)));
            box.Inflate(identityTolerance);var candidates=new Dictionary<int,double>();
            double parameterTolerance=identityTolerance/Math.Sqrt(lengthSquared);
            lookup.Search(box,(sender,args)=>
            {
                var offset=sources[args.Id]-a;
                double t=(offset.X*delta.X+offset.Y*delta.Y+offset.Z*delta.Z)/lengthSquared;
                if(t>=start.Item1-parameterTolerance && t<=end.Item1+parameterTolerance
                    && sources[args.Id].DistanceTo(a+delta*t)<=identityTolerance)candidates[args.Id]=t;
            });
            if(!candidates.ContainsKey(start.Item2) || !candidates.ContainsKey(end.Item2))return false;
            if(adjacency==null)
            {
                // 缺少直接边时才建立一次邻接表；沿真实网格边查连通性，不连接原网格中不存在的边。
                adjacency=new Dictionary<int,List<int>>();
                foreach(long edge in actualEdges)
                {
                    int u=(int)(edge>>32),v=(int)(uint)edge;
                    if(!adjacency.ContainsKey(u))adjacency.Add(u,new List<int>());
                    if(!adjacency.ContainsKey(v))adjacency.Add(v,new List<int>());
                    adjacency[u].Add(v);adjacency[v].Add(u);
                }
            }
            var pending=new Queue<int>();var visited=new HashSet<int>();pending.Enqueue(start.Item2);visited.Add(start.Item2);
            while(pending.Count>0)
            {
                int current=pending.Dequeue();List<int> next;if(!adjacency.TryGetValue(current,out next))continue;
                foreach(int other in next)
                {
                    double t;if(!candidates.TryGetValue(other,out t) || t<=candidates[current] || !visited.Add(other))continue;
                    if(other==end.Item2)return true;
                    pending.Enqueue(other);
                }
            }
            return false;
        }

        public double? TerrainHeight(Mesh mesh,double x,double y)
        {
            var bounds=mesh.GetBoundingBox(true);
            var origin=new Point3d(x,y,bounds.Max.Z+Math.Max(1,bounds.Diagonal.Length));
            double distance=Intersection.MeshRay(mesh,new Ray3d(origin,-Vector3d.ZAxis));
            return distance<0 ? (double?)null : origin.Z-distance;
        }

        public Mesh TerrainSolid(Mesh terrain,double baseZ)
        {
            var terrainBounds=terrain.GetBoundingBox(true);
            if(baseZ>=terrainBounds.Min.Z-Tolerance && baseZ<=terrainBounds.Max.Z+Tolerance)
                throw new ArgumentException("封闭辅助面必须完整位于地形下方或上方");
            var solid=new Mesh();solid.Vertices.UseDoublePrecisionVertices=true;
            var exactVertices=new Dictionary<Tuple<double,double,double>,int>();var remap=new int[terrain.Vertices.Count];
            // CombineIdentical/Weld会把单精度坐标相同的不同双精度点合并；细区间必须只合并完全相同的XYZ。
            for(int n=0;n<terrain.Vertices.Count;n++)
            {
                var point=terrain.Vertices.Point3dAt(n);var key=Tuple.Create(point.X,point.Y,point.Z);int mapped;
                if(!exactVertices.TryGetValue(key,out mapped)){mapped=solid.Vertices.Add(point);exactVertices.Add(key,mapped);}
                remap[n]=mapped;
            }
            foreach(var face in terrain.Faces)
                if(face.IsQuad)solid.Faces.AddFace(remap[face.A],remap[face.B],remap[face.C],remap[face.D]);
                else solid.Faces.AddFace(remap[face.A],remap[face.B],remap[face.C]);
            solid.UnifyNormals();solid.Compact();
            solid.Faces.ConvertQuadsToTriangles();
            int count=solid.Vertices.Count;
            var faces=solid.Faces.ToArray();
            for(int i=0;i<count;i++)
            {
                var p=solid.Vertices.Point3dAt(i);
                solid.Vertices.Add(p.X,p.Y,baseZ);
            }
            foreach(var f in faces) solid.Faces.AddFace(f.C+count,f.B+count,f.A+count);
            // 只沿已有网格裸边拉侧壁，保留原生三角网拓扑及孔洞。
            var edges=new Dictionary<string,int[]>();
            foreach(var f in faces)
                foreach(var pair in new int[][] {new int[]{f.A,f.B},new int[]{f.B,f.C},new int[]{f.C,f.A}})
                {
                    string key=Math.Min(pair[0],pair[1])+":"+Math.Max(pair[0],pair[1]);
                    if(edges.ContainsKey(key)) edges.Remove(key); else edges.Add(key,pair);
                }
            foreach(var edge in edges.Values) solid.Faces.AddFace(edge[1],edge[0],edge[0]+count,edge[1]+count);
            solid.UnifyNormals(); solid.Normals.ComputeNormals(); solid.Compact();
            // 完整执行通用实体守卫的全部条件，再缓存校验；不能让后续量算再次按单精度合并顶点。
            if(!solid.IsValid || !solid.IsClosed)throw new InvalidOperationException("原状土封闭体未形成有效闭合实体");
            CheckTerrainSolidEdges(solid);
            int orientation=solid.SolidOrientation();if(orientation<0)solid.Flip(true,true,true);
            if(orientation==0)throw new InvalidOperationException("原状土封闭体无法确认实体方向；顶点="+solid.Vertices.Count+"，面="+solid.Faces.Count);
            bool oriented,hasBoundary;
            // 相同双精度XYZ已统一索引；按实际索引核验，避免拓扑模式再次按单精度把不同点视作重合。
            if(!solid.IsManifold(false,out oriented,out hasBoundary) || !oriented || hasBoundary)
                throw new InvalidOperationException("原状土封闭体非有向闭合流形");
            Validated.Add(solid);
            if(solid.Faces.Count<100)using(var preserved=BrepFor(solid)){}
            return solid;
        }

        static void CheckTerrainSolidEdges(Mesh solid)
        {
            var incidence=new Dictionary<long,int[]>(new TerrainEdgeComparer());
            foreach(var face in solid.Faces)
            {
                var vertices=face.IsQuad ? new[]{face.A,face.B,face.C,face.D} : new[]{face.A,face.B,face.C};
                for(int n=0;n<vertices.Length;n++)
                {
                    int a=vertices[n],b=vertices[(n+1)%vertices.Length];
                    if(a==b)throw new InvalidOperationException("原状土封闭体存在重复索引边");
                    long key=TerrainEdgeKey(a,b);int[] counts;
                    if(!incidence.TryGetValue(key,out counts)){counts=new int[2];incidence.Add(key,counts);}
                    counts[0]++;counts[1]+=a<b ? 1 : -1;
                }
            }
            // 每条精确索引边必须恰邻接两面且走向相反；不接受漏面、三面共边或局部反面。
            if(incidence.Count==0 || incidence.Values.Any(counts=>counts[0]!=2 || counts[1]!=0))
                throw new InvalidOperationException("原状土封闭体精确边邻接或方向不满足闭合流形");
        }

        public static Curve[] CutGeometry(GeometryBase geometry,Plane plane,double tolerance)
        {
            var mesh=geometry as Mesh;
            if(mesh!=null)return (Intersection.MeshPlane(mesh,plane)??new Polyline[0]).Select(line=>(Curve)new PolylineCurve(line)).ToArray();
            var brep=geometry as Brep;
            if(brep!=null)
            {
                Curve[] curves;Point3d[] points;Intersection.BrepPlane(brep,plane,tolerance,out curves,out points);
                return curves==null ? new Curve[0] : Curve.JoinCurves(curves,tolerance);
            }
            throw new ArgumentException("成果对象不是可量算的 Brep 或 Mesh");
        }

        public List<Mesh> TerrainCoverage(Mesh terrain,double baseZ,double topZ)
        {
            var loops=terrain.GetNakedEdges();
            if(loops==null || loops.Length==0)throw new InvalidOperationException("地形缺少可验证的有效边界");
            var curves=loops.Select(loop=>(Curve)new PolylineCurve(loop.Select(p=>new Point3d(p.X,p.Y,baseZ)))).ToArray();
            try
            {
                var regions=Brep.CreatePlanarBreps(curves,Tolerance);
                if(regions==null)throw new InvalidOperationException("地形外边界或孔洞无效");
                var result=new List<Mesh>();
                using(var rail=new LineCurve(Point3d.Origin,new Point3d(0,0,topZ-baseZ)))
                foreach(var region in regions)using(region)
                {
                    foreach(var face in region.Faces)using(var solid=face.CreateExtrusion(rail,true))result.Add(MeshBrep(solid,"地形有效覆盖域",false));
                }
                return result;
            }
            finally {foreach(var curve in curves)curve.Dispose();}
        }

        // 同一原网的多轮局部高程查询共用原生索引；替换地形或关闭会话时释放。
        public void ClearTerrainQueryIndex()
        {
            lock(TerrainQueryIndexLock)
            {
                if(TerrainQueryIndex!=null)TerrainQueryIndex.Dispose();
                TerrainQueryIndex=null;TerrainQueryMesh=null;
                TerrainQueryVertexCount=0;TerrainQueryFaceCount=0;
            }
        }

        void EnsureTerrainQueryIndex(Mesh terrain)
        {
            // 调用方必须持有 TerrainQueryIndexLock，避免清理与查询交错使用已释放的树。
            if(TerrainQueryIndex!=null && Object.ReferenceEquals(TerrainQueryMesh,terrain) &&
                TerrainQueryVertexCount==terrain.Vertices.Count && TerrainQueryFaceCount==terrain.Faces.Count)return;
            ClearTerrainQueryIndex();
            var index=new RTree();
            try
            {
                for(int face=0;face<terrain.Faces.Count;face++)
                {
                    var f=terrain.Faces[face];
                    if(!f.IsTriangle)throw new ArgumentException("局部高程查询要求原地形为三角网");
                    var a=terrain.Vertices.Point3dAt(f.A);var b=terrain.Vertices.Point3dAt(f.B);var c=terrain.Vertices.Point3dAt(f.C);
                    if(!a.IsValid || !b.IsValid || !c.IsValid)throw new ArgumentException("原地形三角面含无效坐标");
                    var box=new BoundingBox(new Point3d(Math.Min(a.X,Math.Min(b.X,c.X)),Math.Min(a.Y,Math.Min(b.Y,c.Y)),0),
                        new Point3d(Math.Max(a.X,Math.Max(b.X,c.X)),Math.Max(a.Y,Math.Max(b.Y,c.Y)),0));
                    if(!index.Insert(box,face))throw new InvalidOperationException("局部高程原地形XY索引建立失败");
                }
                TerrainQueryMesh=terrain;TerrainQueryVertexCount=terrain.Vertices.Count;
                TerrainQueryFaceCount=terrain.Faces.Count;TerrainQueryIndex=index;
            }
            catch{index.Dispose();throw;}
        }

        public JArray TerrainBoxBounds(Mesh terrain,JArray boxes_xy)
        {
            if(terrain==null || terrain.Vertices.Count==0 || terrain.Faces.Count==0)
                throw new ArgumentException("局部高程查询缺少有效原地形");
            if(boxes_xy==null)throw new ArgumentException("局部高程查询缺少 boxes_xy");
            var boxes=new List<double[]>();
            foreach(var value in boxes_xy)
            {
                var array=value as JArray;
                if(array==null || array.Count!=4)throw new ArgumentException("每个局部范围必须为 [min_x,min_y,max_x,max_y]");
                var box=new[]{Number(array[0],"min_x"),Number(array[1],"min_y"),Number(array[2],"max_x"),Number(array[3],"max_y")};
                if(box[2]<box[0] || box[3]<box[1])throw new ArgumentException("局部范围最大坐标不得小于最小坐标");
                boxes.Add(box);
            }
            var result=new JArray();if(boxes.Count==0)return result;
            lock(TerrainQueryIndexLock)
            {
                EnsureTerrainQueryIndex(terrain);
                foreach(var box in boxes)
                {
                    // 包围界仅筛候选；高程必须来自原面与精确矩形的交集，不能取候选整面的域外高点。
                    double scale=Math.Max(1,box.Select(Math.Abs).Max());
                    double padding=64*2.2204460492503131e-16*scale;
                    var query=new BoundingBox(new Point3d(box[0]-padding,box[1]-padding,-1),
                        new Point3d(box[2]+padding,box[3]+padding,1));
                    var candidates=new List<int>();TerrainQueryIndex.Search(query,(sender,args)=>candidates.Add(args.Id));candidates.Sort();
                    double minimum=Double.PositiveInfinity,maximum=Double.NegativeInfinity;int triangles=0;
                    var first=new Point3d[16];var second=new Point3d[16];
                    foreach(int selected in candidates)
                    {
                        var face=terrain.Faces[selected];
                        first[0]=terrain.Vertices.Point3dAt(face.A);first[1]=terrain.Vertices.Point3dAt(face.B);first[2]=terrain.Vertices.Point3dAt(face.C);
                        int count=3;var input=first;var output=second;
                        for(int side=0;side<4 && count>0;side++)
                        {
                            int axis=side%2;bool keepGreater=side<2;double boundary=box[side];
                            count=ClipTerrainQueryPolygon(input,count,output,axis,boundary,keepGreater);
                            var swap=input;input=output;output=swap;
                        }
                        if(count==0)continue;
                        triangles++;
                        for(int n=0;n<count;n++){minimum=Math.Min(minimum,input[n].Z);maximum=Math.Max(maximum,input[n].Z);}
                    }
                    if(triangles==0)result.Add(JValue.CreateNull());
                    else result.Add(new JObject(new JProperty("min_z",minimum),new JProperty("max_z",maximum),new JProperty("triangle_count",triangles)));
                }
            }
            return result;
        }

        static int ClipTerrainQueryPolygon(Point3d[] input,int count,Point3d[] output,int axis,double boundary,bool keepGreater)
        {
            int written=0;var previous=input[count-1];double previousCoordinate=axis==0 ? previous.X : previous.Y;
            bool previousInside=keepGreater ? previousCoordinate>=boundary : previousCoordinate<=boundary;
            for(int n=0;n<count;n++)
            {
                var current=input[n];double currentCoordinate=axis==0 ? current.X : current.Y;
                bool currentInside=keepGreater ? currentCoordinate>=boundary : currentCoordinate<=boundary;
                if(currentInside!=previousInside)
                {
                    double fraction=(boundary-previousCoordinate)/(currentCoordinate-previousCoordinate);
                    fraction=Math.Max(0,Math.Min(1,fraction));
                    var intersection=new Point3d(previous.X+fraction*(current.X-previous.X),previous.Y+fraction*(current.Y-previous.Y),
                        previous.Z+fraction*(current.Z-previous.Z));
                    if(axis==0)intersection.X=boundary;else intersection.Y=boundary;
                    output[written++]=intersection;
                }
                if(currentInside)output[written++]=current;
                previous=current;previousCoordinate=currentCoordinate;previousInside=currentInside;
            }
            return written;
        }

        sealed class DomainProjectionRecord
        {
            public Plane Plane;
            public Polyline Footprint;
            public uint SourceCrc;
        }
        readonly Dictionary<Mesh,DomainProjectionRecord> DomainProjectionRecords=new Dictionary<Mesh,DomainProjectionRecord>();

        bool NativeDomainVerticalWalls(Brep original,Polyline footprint,double z)
        {
            uint crc=original.DataCRC(0);double volume=NativeBrepVolume(original),precision=Math.Min(1e-8,Tolerance);
            var matches=new int[footprint.Count-1];
            using(var prepared=original.DuplicateBrep())
            {
                // 只在临时副本拆分原C0侧面，原域拓扑及表示网格不变。
                prepared.Faces.SplitKinkyFaces(0.01,true);
                if(!prepared.IsValid || !prepared.IsSolid || Math.Abs(NativeBrepVolume(prepared)-volume)>Math.Max(1e-7,volume*1e-7))return false;
                foreach(var face in prepared.Faces)
                using(var exactFace=face.DuplicateFace(false))
                {
                    var bounds=exactFace.GetBoundingBox(true);
                    if(bounds.Max.Z<z-Tolerance || bounds.Min.Z>z+Tolerance)continue;
                    Plane planar;
                    if(!face.TryGetPlane(out planar,precision) || Math.Abs(planar.Normal.Z)>1e-10)return false;
                    int matched=-1;
                    for(int edge=0;edge<footprint.Count-1;edge++)
                    {
                        var a=footprint[edge];var b=footprint[edge+1];a.Z=b.Z=0;
                        var normal=Vector3d.CrossProduct(b-a,Vector3d.ZAxis);if(!normal.Unitize())return false;
                        var wall=new Plane(a,normal);var projected=exactFace.GetBoundingBox(wall);
                        if(!projected.IsValid || projected.Min.Z < -precision || projected.Max.Z > precision)continue;
                        if(matched>=0)return false;matched=edge;
                    }
                    if(matched<0 || ++matches[matched]!=1)return false;
                }
            }
            if(original.DataCRC(0)!=crc || NativeBrepVolume(original)!=volume)throw new InvalidOperationException("域竖壁证实改变原体");
            return matches.All(n=>n==1);
        }

        static bool DomainRectangle(JObject section,JToken ring,out double low,out double high,out double bottom,out double top)
        {
            low=high=bottom=top=0;
            var points=ring as JArray;
            if((string)section["coordinate_mode"]!="offset_absolute_elevation" || points==null || points.Count!=5
                || Point(section["lateral"]).Z!=0)return false;
            if(points.Any(p=>p.Count()!=2))return false;
            var offsets=points.Take(4).Select(p=>Number(p[0],"域偏距")).Distinct().OrderBy(x=>x).ToArray();
            var elevations=points.Take(4).Select(p=>Number(p[1],"域高程")).Distinct().OrderBy(x=>x).ToArray();
            if(offsets.Length!=2 || elevations.Length!=2 || offsets[0]>=offsets[1] || elevations[0]>=elevations[1]
                || Number(points[0][0],"域闭合偏距")!=Number(points[4][0],"域闭合偏距")
                || Number(points[0][1],"域闭合高程")!=Number(points[4][1],"域闭合高程")
                || points.Take(4).Select(p=>Tuple.Create((double)p[0],(double)p[1])).Distinct().Count()!=4)return false;
            for(int i=0;i<4;i++)
                if(((double)points[i][0]==(double)points[i+1][0])==((double)points[i][1]==(double)points[i+1][1]))return false;
            low=offsets[0];high=offsets[1];bottom=elevations[0];top=elevations[1];return true;
        }

        void RegisterDomainProjection(Mesh mesh,JObject first,JObject last,JToken firstRing,JToken lastRing)
        {
            double a0,a1,az0,az1,b0,b1,bz0,bz1;
            if(!DomainRectangle(first,firstRing,out a0,out a1,out az0,out az1)
                || !DomainRectangle(last,lastRing,out b0,out b1,out bz0,out bz1))return;
            // 对应的四个原角必须保持相同矩形位置；直纹放样的四个侧栏因此各为竖直平面。
            for(int i=0;i<4;i++)
                if(((double)firstRing[i][0]==a0)!=((double)lastRing[i][0]==b0)
                    || ((double)firstRing[i][1]==az0)!=((double)lastRing[i][1]==bz0))return;
            double lower=Math.Max(az0,bz0),upper=Math.Min(az1,bz1);
            if(upper-lower<=2*Tolerance)return;
            var originA=Point(first["origin"]);var originB=Point(last["origin"]);
            var sideA=Point(first["lateral"]);var sideB=Point(last["lateral"]);
            double z=lower+(upper-lower)/2;
            var aLeft=new Point3d(originA.X+sideA.X*a0,originA.Y+sideA.Y*a0,z);
            var aRight=new Point3d(originA.X+sideA.X*a1,originA.Y+sideA.Y*a1,z);
            var bLeft=new Point3d(originB.X+sideB.X*b0,originB.Y+sideB.Y*b0,z);
            var bRight=new Point3d(originB.X+sideB.X*b1,originB.Y+sideB.Y*b1,z);
            Brep exact;
            if(!Breps.TryGetValue(mesh,out exact) || !exact.IsValid || !exact.IsSolid)return;
            var footprint=new Polyline(new[]{aLeft,aRight,bRight,bLeft,aLeft});
            if(!NativeDomainVerticalWalls(exact,footprint,z))return;
            DomainProjectionRecords[mesh]=new DomainProjectionRecord{Plane=new Plane(new Point3d(0,0,z),Vector3d.ZAxis),
                Footprint=footprint,SourceCrc=exact.DataCRC(0)};
        }

        static double DomainSegmentDistance(Point3d point,Point3d a,Point3d b)
        {
            var direction=b-a;double square=direction.SquareLength;
            if(square==0)return point.DistanceTo(a);
            double t=Math.Max(0,Math.Min(1,Vector3d.Multiply(point-a,direction)/square));return point.DistanceTo(a+t*direction);
        }

        static bool DomainOutlineMatches(Polyline polygon,Polyline footprint,double precision)
        {
            var intervals=Enumerable.Range(0,footprint.Count-1).Select(n=>new List<Tuple<double,double>>()).ToArray();int direction=0;
            for(int segment=0;segment<polygon.Count-1;segment++)
            {
                var a=polygon[segment];var b=polygon[segment+1];if(a==b)continue;int matched=-1;
                for(int edge=0;edge<footprint.Count-1;edge++)
                    if(DomainSegmentDistance(a,footprint[edge],footprint[edge+1])<=precision
                        && DomainSegmentDistance(b,footprint[edge],footprint[edge+1])<=precision){matched=edge;break;}
                if(matched<0)return false;
                var v=footprint[matched+1]-footprint[matched];if(v.SquareLength==0)return false;
                double start=Vector3d.Multiply(a-footprint[matched],v)/v.SquareLength,end=Vector3d.Multiply(b-footprint[matched],v)/v.SquareLength;
                int sign=Math.Sign(end-start);if(sign==0)return false;if(direction==0)direction=sign;else if(direction!=sign)return false;
                intervals[matched].Add(Tuple.Create(Math.Min(start,end),Math.Max(start,end)));
            }
            for(int edge=0;edge<intervals.Length;edge++)
            {
                double tolerance=precision/footprint[edge].DistanceTo(footprint[edge+1]),covered=0;
                foreach(var interval in intervals[edge].OrderBy(x=>x.Item1))
                {if(interval.Item1>covered+tolerance)return false;covered=Math.Max(covered,interval.Item2);}
                if(covered<1-tolerance)return false;
            }
            return direction!=0;
        }

        bool TryDomainProjectionOutlines(Mesh domain,out Curve[] outlines)
        {
            outlines=null;DomainProjectionRecord record;Brep exact;
            if(!DomainProjectionRecords.TryGetValue(domain,out record) || !Breps.TryGetValue(domain,out exact)
                || record.SourceCrc!=exact.DataCRC(0))return false;
            var curves=SectionCurves(domain,record.Plane);Polyline polygon;
            bool valid=curves.Length==1 && curves[0].IsValid && curves[0].IsClosed && curves[0].TryGetPolyline(out polygon);
            if(valid)
            {
                curves[0].TryGetPolyline(out polygon);double precision=Math.Min(1e-8,Tolerance);
                valid=polygon.Count>=4 && DomainOutlineMatches(polygon,record.Footprint,precision);
            }
            if(valid){outlines=curves;return true;}
            foreach(var curve in curves)curve.Dispose();return false;
        }

        List<Mesh> ClipTerrainDomainExact(Mesh terrain,IList<Point3d> points,MeshFace[] faces,RTree index,Mesh domain,double baseZ)
        {
            // 无共同内截面或不是已证明的竖直矩形侧栏时，包围界只选择原面；
            // 真实原生闭合地形体与原域BRep的交集决定施工范围，绝不用包围盒替代域。
            BoundingBox bounds;using(var exact=MeasurementGeometry(domain))bounds=exact.GetBoundingBox(true);
            double scale=Math.Max(1,Math.Max(MaxAbsoluteCoordinate(bounds.Min),MaxAbsoluteCoordinate(bounds.Max)));
            double padding=2*(Tolerance+64*2.2204460492503131e-16*scale);
            var query=new BoundingBox(new Point3d(bounds.Min.X-padding,bounds.Min.Y-padding,-1),
                new Point3d(bounds.Max.X+padding,bounds.Max.Y+padding,1));
            var candidates=new List<int>();index.Search(query,(sender,args)=>candidates.Add(args.Id));candidates.Sort();
            if(candidates.Count==0)throw new InvalidOperationException("TERRAIN_MISSING：原域包围界没有原地形面");
            using(var subset=new Mesh())
            {
                subset.Vertices.UseDoublePrecisionVertices=true;var remap=new Dictionary<int,int>();
                foreach(int selected in candidates)
                {
                    var face=faces[selected];foreach(int vertex in new[]{face.A,face.B,face.C})
                        if(!remap.ContainsKey(vertex))remap[vertex]=subset.Vertices.Add(points[vertex]);
                    subset.Faces.AddFace(remap[face.A],remap[face.B],remap[face.C]);
                }
                Mesh slab=TerrainSolid(subset,baseZ);List<Mesh> clipped=null;
                try
                {
                    clipped=Intersect(new[]{slab},new[]{domain});
                    foreach(var solid in clipped)CheckSolid(solid,"原域真实地形交集");return clipped;
                }
                finally{if(slab!=null && (clipped==null || !clipped.Contains(slab)))slab.Dispose();}
            }
        }

        public List<Mesh> ClipTerrainSolids(Mesh terrain,List<Mesh> domains,double baseZ)
        {
            var result=new List<Mesh>();
            var previous=new List<Tuple<Mesh,List<Mesh>>>();
            var terrainPoints=Enumerable.Range(0,terrain.Vertices.Count).Select(terrain.Vertices.Point3dAt).ToArray();
            var terrainFaces=terrain.Faces.ToArray();
            var firstFace=terrainFaces[0];
            var terrainPlane=new Plane(terrainPoints[firstFace.A],terrainPoints[firstFace.B],terrainPoints[firstFace.C]);
            if(terrainPlane.IsValid && terrainPoints.All(p=>Math.Abs(terrainPlane.DistanceTo(p))<=1e-8))
            {
                // 共面地形直接与施工域做原生闭合体求交，保留其真实外边界及孔洞。
                var slab=TerrainSolid(terrain,baseZ);
                foreach(var domain in domains)
                {
                    var local=Intersect(new[]{slab},new[]{domain});var owned=local;
                    foreach(var earlier in previous)
                        if(Volume(Intersect(new[]{domain},new[]{earlier.Item1}))>1e-8)owned=Difference(owned,earlier.Item2);
                    result.AddRange(owned);previous.Add(Tuple.Create(domain,local));
                }
                return result;
            }
            // 只为原三角面建立XY包围界索引；索引不重建网格，也不改变原面索引。
            // 使用双精度Point3d，避免大地坐标下单精度顶点压缩使薄三角面漏选。
            using(var terrainFaceIndex=new RTree())
            {
            for(int face=0;face<terrainFaces.Length;face++)
            {
                var f=terrainFaces[face];var a=terrainPoints[f.A];var b=terrainPoints[f.B];var c=terrainPoints[f.C];
                var faceBox=new BoundingBox(new Point3d(Math.Min(a.X,Math.Min(b.X,c.X)),Math.Min(a.Y,Math.Min(b.Y,c.Y)),0),
                    new Point3d(Math.Max(a.X,Math.Max(b.X,c.X)),Math.Max(a.Y,Math.Max(b.Y,c.Y)),0));
                if(!terrainFaceIndex.Insert(faceBox,face))throw new InvalidOperationException("原地形三角面XY索引建立失败");
            }
            foreach(var domain in domains)
            {
                var local=new List<Mesh>();
                BoundingBox box;using(var exact=MeasurementGeometry(domain))box=exact.GetBoundingBox(true);
                Curve[] outlines;
                if(TryDomainProjectionOutlines(domain,out outlines))
                {
                try
                {
                    if(outlines.Length!=1)throw new InvalidOperationException("施工域必须为无孔洞的独立走廊段");
                    foreach(var curve in outlines)
                    {
                        Polyline polygon;
                        if(!curve.TryGetPolyline(out polygon))throw new InvalidOperationException("计算域投影边界不是明确折线");
                        var center=new Point3d(polygon.Take(polygon.Count-1).Average(p=>p.X),polygon.Take(polygon.Count-1).Average(p=>p.Y),0);
                        var walls=new List<Plane>();
                        for(int edge=0;edge<polygon.Count-1;edge++)
                        {
                            var a=polygon[edge];var b=polygon[edge+1];a.Z=0;b.Z=0;if(a.DistanceTo(b)<=Tolerance)continue;
                            var normal=Vector3d.CrossProduct(b-a,Vector3d.ZAxis);normal.Unitize();var wall=new Plane(a,normal);if(wall.DistanceTo(center)<0)wall.Flip();walls.Add(wall);
                        }
                        // XY包围界仅排除明确远离走廊的原面片，其余继续原半空间筛选。
                        // RTree回调无顺序保证，先按原面索引排序，保持原源面及顶点构造顺序。
                        var nearbyFaces=TerrainClipCandidateFaces(terrainFaceIndex,box,walls,terrainFaces.Length);
                        var candidates=new List<int>();
                        foreach(int face in nearbyFaces)
                        {
                            var f=terrainFaces[face];bool excluded=false;
                            foreach(var wall in walls)if(wall.DistanceTo(terrainPoints[f.A])<-Tolerance && wall.DistanceTo(terrainPoints[f.B])<-Tolerance && wall.DistanceTo(terrainPoints[f.C])<-Tolerance){excluded=true;break;}
                            if(!excluded)candidates.Add(face);
                        }
                        var subset=new Mesh();subset.Vertices.UseDoublePrecisionVertices=true;var remap=new Dictionary<int,int>();
                        foreach(int selected in candidates)
                        {
                            var face=terrainFaces[selected];
                            foreach(int vertex in new[]{face.A,face.B,face.C})if(!remap.ContainsKey(vertex))remap[vertex]=subset.Vertices.Add(terrainPoints[vertex]);
                            subset.Faces.AddFace(remap[face.A],remap[face.B],remap[face.C]);
                        }
                        foreach(var wall in walls)
                            if(polygon.Any(p=>wall.DistanceTo(p)<-Tolerance))throw new InvalidOperationException("施工走廊必须在折点处分段后裁切");
                        var failures=new List<string>();bool completed=false;
                        // 原生薄片分割可能依赖切面顺序；同一组半空间反序重试，仍须通过全部最终闭合守卫。
                        try
                        {
                            foreach(var order in new[]{walls.ToArray(),walls.AsEnumerable().Reverse().ToArray()})
                            {
                                var pieces=new List<Mesh>{subset.DuplicateMesh()};var trial=new List<Mesh>();
                                try
                                {
                                    foreach(var wall in order)
                                    {
                                        var next=new List<Mesh>();
                                        try {foreach(var part in pieces)next.AddRange(NativeTerrainClip.KeepPositive(part,wall,Tolerance));}
                                        catch {foreach(var part in next)part.Dispose();throw;}
                                        foreach(var part in pieces)part.Dispose();pieces=next;
                                    }
                                    if(pieces.Count==0)throw new InvalidOperationException("TERRAIN_MISSING：裁切没有得到施工域内地形");
                                    foreach(var part in pieces)trial.Add(TerrainSolid(part,baseZ));
                                    local.AddRange(trial);trial.Clear();completed=true;break;
                                }
                                catch(InvalidOperationException error){failures.Add(error.Message);}
                                finally {foreach(var part in pieces)part.Dispose();foreach(var solid in trial)solid.Dispose();}
                            }
                            if(!completed)
                            {
                                Mesh slab=null;
                                try
                                {
                                    // 薄区间原生分面仍可能产生非流形枝片；回到完整候选源三角封闭体与原施工域求交。
                                    // 不使用失败中间网，不省去任何施工边界，也不手工补洞或修改高程。
                                    slab=TerrainSolid(subset,baseZ);var clipped=Intersect(new[]{slab},new[]{domain});
                                    if(clipped.Count==0)throw new InvalidOperationException("原生局部地形实体交集为空");
                                    foreach(var solid in clipped)CheckSolid(solid,"原生局部地形交集");
                                    local.AddRange(clipped);completed=true;
                                }
                                catch(InvalidOperationException error){failures.Add("原始候选封闭体求交："+error.Message);}
                                finally {if(slab!=null && !local.Contains(slab))slab.Dispose();}
                            }
                        }
                        finally {subset.Dispose();}
                        if(!completed)throw new InvalidOperationException("地形各原生裁切入口均未形成有效闭合体："+String.Join("；",failures));
                    }
                }
                finally {foreach(var curve in outlines)curve.Dispose();}
                }
                else local.AddRange(ClipTerrainDomainExact(terrain,terrainPoints,terrainFaces,terrainFaceIndex,domain,baseZ));
                // 先以简单施工域判断真正的体积交叠，接触断面不送入复杂地形并集。
                var owned=local;
                foreach(var earlier in previous)
                    if(Volume(Intersect(new[]{domain},new[]{earlier.Item1}))>1e-8)owned=Difference(owned,earlier.Item2);
                result.AddRange(owned);previous.Add(Tuple.Create(domain,local));
            }
            }
            return result;
        }

        List<int> TerrainClipCandidateFaces(RTree index,BoundingBox domainBox,IList<Plane> walls,int faceCount)
        {
            // 半空间距离容差在斜交角处的外伸可能大于单一轴向Tolerance。
            // 采用相邻单位法向夹角的保守斜接上界，触边和容差内近边三角面继续进入原生裁切。
            if(!domainBox.IsValid || walls.Count<3)return Enumerable.Range(0,faceCount).ToList();
            double sine=1;
            for(int n=0;n<walls.Count;n++)
            {
                var a=walls[n].Normal;var b=walls[(n+1)%walls.Count].Normal;
                sine=Math.Min(sine,Math.Abs(a.X*b.Y-a.Y*b.X));
            }
            // 无法安全界定近乎平行的角点时保留全扫描，不能用不可靠包围界造成漏面。
            if(sine<1e-10)return Enumerable.Range(0,faceCount).ToList();
            double scale=Math.Max(1,Math.Max(MaxAbsoluteCoordinate(domainBox.Min),MaxAbsoluteCoordinate(domainBox.Max)));
            double padding=2*(Tolerance+64*2.2204460492503131e-16*scale)/sine;
            var query=new BoundingBox(new Point3d(domainBox.Min.X-padding,domainBox.Min.Y-padding,-1),
                new Point3d(domainBox.Max.X+padding,domainBox.Max.Y+padding,1));
            var faces=new List<int>();
            index.Search(query,(sender,args)=>faces.Add(args.Id));faces.Sort();return faces;
        }

        public Mesh CheckSolid(Mesh mesh,string label)
        {
            if(mesh!=null && Validated.Contains(mesh))return mesh;
            Brep exact;
            if(mesh!=null && Breps.TryGetValue(mesh,out exact))
            {
                if(!exact.IsValid || !exact.IsSolid)throw new InvalidOperationException(label+"原生 Brep 不是有效闭合体");
                if(exact.SolidOrientation==BrepSolidOrientation.Inward)exact.Flip();
                Validated.Add(mesh);return mesh;
            }
            if(mesh!=null) {mesh.Vertices.CombineIdentical(true,true);mesh.Weld(Math.PI);mesh.UnifyNormals();mesh.Normals.ComputeNormals();mesh.Compact();}
            if(mesh==null || !mesh.IsValid || !mesh.IsClosed) throw new InvalidOperationException(label+"未形成有效闭合实体");
            int orientation=mesh.SolidOrientation();
            if(orientation<0) mesh.Flip(true,true,true);
            if(orientation==0) throw new InvalidOperationException(label+"无法确认实体方向；顶点="+mesh.Vertices.Count+"，面="+mesh.Faces.Count);
            bool oriented,hasBoundary;
            if(!mesh.IsManifold(true,out oriented,out hasBoundary) || !oriented || hasBoundary)throw new InvalidOperationException(label+"非有向闭合流形");
            Validated.Add(mesh);
            return mesh;
        }

        public Mesh MeshBrep(Brep brep,string label) {return MeshBrep(brep,label,true);}

        public Mesh MeshBrep(Brep brep,string label,bool normalizePlanar)
        {
            if(brep==null || !brep.IsValid || !brep.IsSolid) throw new InvalidOperationException(label+"原生放样/封盖失败");
            double originalVolume=NativeBrepVolume(brep);
            // 原生分面/合面只改变表示拓扑；不能让可选规整破坏已经有效闭合的计量Brep。
            // 分步在独立副本尝试，每步沿用有效、闭合及体积守恒门槛，失败立即丢弃该副本。
            // 含曲面的有效原体保留其原生拓扑；把C0管面拆成许多修剪面会使原生mesher退化。
            // 表示网格仍使用同一完整Brep及同一精度参数，不拟合轨迹，也不更换计量几何。
            bool planar=brep.Faces.All(face=>face.IsPlanar(Math.Min(1e-8,Tolerance)));
            using(var normalized=planar && normalizePlanar ? NormalizeBrepCopy(brep,originalVolume,label) : brep.DuplicateBrep())
            {
            var settings=new MeshingParameters();
            // 近切曲面按建模容差生成的粗网格会产生薄片重叠；加严表示精度，原自交门槛保持不变。
            settings.Tolerance=Math.Min(Tolerance,1e-4); settings.RelativeTolerance=0; settings.MinimumEdgeLength=Tolerance;
            settings.SimplePlanes=true;settings.DoublePrecision=true;settings.JaggedSeams=false;settings.ClosedObjectPostProcess=true;
            var meshes=Mesh.CreateFromBrep(normalized,settings);
            if(meshes==null || meshes.Length==0) throw new InvalidOperationException(label+"原生实体网格化失败");
            var result=new Mesh(); result.Vertices.UseDoublePrecisionVertices=true;
            foreach(var m in meshes) {result.Append(m);m.Dispose();}
            result.Vertices.CombineIdentical(true,true);result.Faces.CullDegenerateFaces();result.Weld(Math.PI);result.UnifyNormals();
            result.Normals.ComputeNormals(); result.Compact();
            // 原生闭合 Brep 网格化后只允许在声明容差内合并配对裸边，不补洞或扩大构造体。
            if(!result.IsClosed)result.HealNakedEdges(Tolerance);
            // Brep 是此分支的计量实体；网格只服务空间筛选，不替代精确体积和断面。
            if(result.Vertices.Count<3)throw new InvalidOperationException(label+"空间索引网格为空");
            Breps[result]=normalized.DuplicateBrep();CheckSolid(result,label);return result;
            }
        }

        Brep NormalizeBrepCopy(Brep original,double volume,string label)
        {
            var accepted=original.DuplicateBrep();
            try
            {
                foreach(string step in new[]{"split_kinky","merge_coplanar"})
                {
                    Brep candidate=accepted.DuplicateBrep();
                    try
                    {
                        if(step=="split_kinky")candidate.Faces.SplitKinkyFaces(0.01,true);
                        else candidate.MergeCoplanarFaces(Math.Min(1e-8,Tolerance),1e-10);
                        string reason;
                        bool valid=candidate.IsValid && candidate.IsSolid && candidate.IsValidWithLog(out reason);
                        if(valid)
                        {
                            try
                            {
                                double measured=NativeBrepVolume(candidate);
                                valid=Math.Abs(measured-volume)<=Math.Max(1e-7,volume*1e-7);
                            }
                            catch(InvalidOperationException){valid=false;}
                        }
                        if(valid){accepted.Dispose();accepted=candidate;candidate=null;}
                        else if(!String.IsNullOrEmpty(System.Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS")))
                            Console.WriteLine("BREP_NORMALIZATION_REJECTED "+label+" "+step+"; preserved valid native Brep");
                    }
                    catch(ArgumentException)
                    {if(!String.IsNullOrEmpty(System.Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS")))Console.WriteLine("BREP_NORMALIZATION_REJECTED "+label+" "+step+" argument failure; preserved valid native Brep");}
                    catch(InvalidOperationException)
                    {if(!String.IsNullOrEmpty(System.Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS")))Console.WriteLine("BREP_NORMALIZATION_REJECTED "+label+" "+step+" operation failure; preserved valid native Brep");}
                    finally {if(candidate!=null)candidate.Dispose();}
                }
                var result=accepted;accepted=null;return result;
            }
            finally {if(accepted!=null)accepted.Dispose();}
        }

        public List<Mesh> LoftRegions(JArray sections,string role)
        {
            if(sections==null || sections.Count<2) throw new ArgumentException("每条构造体至少需要两个断面");
            int count=((JArray)sections[0][role]).Count;
            foreach(var s in sections)
                if(s[role]==null || ((JArray)s[role]).Count!=count) throw new ArgumentException(role+"断面拓扑变化必须显式分段");
            RegisterBroadPhaseFrame(sections);
            // 同框架常值断面沿直线平移时，中间端盖没有几何意义。
            // 只省去这些端盖，不修改原断面集合；控制桩号仍用于后续公共单元划分。
            var loftSections=sections;
            if(count>0 && sections.Count>2 && LoftSectionsAreLinear(sections,role))
                loftSections=new JArray(sections[0].DeepClone(),sections[sections.Count-1].DeepClone());
            var solids=new List<Mesh>();
            // 按相邻断面逐段直纹放样，保持控制桩号，不以自由光顺更改施工边界。
            for(int n=0;n<loftSections.Count-1;n++)
                for(int ring=0;ring<count;ring++)
                {
                    using(var first=SectionCurve((JObject)loftSections[n],loftSections[n][role][ring]))
                    using(var last=SectionCurve((JObject)loftSections[n+1],loftSections[n+1][role][ring]))
                    {
                        var lofts=Brep.CreateFromLoft(new Curve[]{first,last},Point3d.Unset,Point3d.Unset,LoftType.Straight,false);
                        if(lofts==null || lofts.Length!=1) throw new InvalidOperationException(role+"原生放样未产生唯一实体");
                        using(var loft=lofts[0])
                        using(var capped=loft.CapPlanarHoles(Tolerance))
                        {
                            var solid=MeshBrep(capped,role);
                            if(role=="domain" && count==1)RegisterDomainProjection(solid,(JObject)loftSections[n],(JObject)loftSections[n+1],loftSections[n][role][ring],loftSections[n+1][role][ring]);
                            solids.Add(solid);
                        }
                    }
                }
            return Union(solids);
        }

        static bool LoftSectionsAreLinear(JArray sections,string role)
        {
            var first=sections[0];var last=sections[sections.Count-1];
            if((string)first["coordinate_mode"]!="offset_absolute_elevation")return false;
            foreach(string frame in new[]{"origin","tangent","lateral","up"})
                if(first[frame]==null || first[frame].Count()!=3 || last[frame]==null || last[frame].Count()!=3)return false;
            double dx=Number(last["origin"][0],"X")-Number(first["origin"][0],"X");
            double dy=Number(last["origin"][1],"Y")-Number(first["origin"][1],"Y");
            double tx=Number(first["tangent"][0],"tangent X"),ty=Number(first["tangent"][1],"tangent Y");
            if(dx==0 && dy==0 || dx*tx+dy*ty<=0)return false;
            if(!LoftRoundoffEqual(dx*ty,dy*tx))return false;
            if(Number(first["tangent"][2],"tangent Z")!=0 || Number(first["lateral"][2],"lateral Z")!=0)return false;
            if(first["station"]==null || last["station"]==null)return false;
            double firstStation=Number(first["station"],"首桩号"),lastStation=Number(last["station"],"末桩号");
            if(lastStation<=firstStation)return false;
            double previous=-1,previousStation=Double.NegativeInfinity;
            for(int n=0;n<sections.Count;n++)
            {
                var section=sections[n];
                if((string)section["coordinate_mode"]!=(string)first["coordinate_mode"])return false;
                foreach(string frame in new[]{"tangent","lateral","up"})
                {
                    if(section[frame]==null || section[frame].Count()!=3)return false;
                    for(int k=0;k<3;k++)if(Number(section[frame][k],frame)!=Number(first[frame][k],frame))return false;
                }
                if(section["origin"]==null || section["origin"].Count()!=3 || section["station"]==null)return false;
                double station=Number(section["station"],"桩号");if(station<=previousStation)return false;previousStation=station;
                double ratio=(station-firstStation)/(lastStation-firstStation);
                if(ratio<0 || ratio>1 || ratio<=previous)return false;previous=ratio;
                for(int k=0;k<3;k++)
                    if(!LoftAffineCoordinate(first["origin"][k],last["origin"][k],section["origin"][k],ratio))return false;
                if(section[role]==null || section[role].Count()!=first[role].Count())return false;
                for(int ring=0;ring<first[role].Count();ring++)
                {
                    var start=first[role][ring];var end=last[role][ring];var current=section[role][ring];
                    if(start.Count()<4 || end.Count()!=start.Count() || current.Count()!=start.Count())return false;
                    // 闭合和顶点次序必须由输入明确给出，不能靠工程容差补接或重配拓扑。
                    foreach(var loop in new[]{start,end,current})
                        if(loop[0].Count()!=2 || loop[loop.Count()-1].Count()!=2
                            || Number(loop[0][0],"偏距")!=Number(loop[loop.Count()-1][0],"偏距")
                            || Number(loop[0][1],"高程")!=Number(loop[loop.Count()-1][1],"高程"))return false;
                    for(int vertex=0;vertex<start.Count();vertex++)
                    {
                        if(start[vertex].Count()!=2 || end[vertex].Count()!=2 || current[vertex].Count()!=2)return false;
                        // 先只合并常值断面；逐顶点完全相等同时保证索引、绕向和拓扑未变。
                        for(int k=0;k<2;k++)
                            if(Number(start[vertex][k],"首断面顶点")!=Number(end[vertex][k],"末断面顶点")
                                || Number(start[vertex][k],"首断面顶点")!=Number(current[vertex][k],"中间断面顶点"))return false;
                    }
                }
            }
            return true;
        }

        static bool LoftAffineCoordinate(JToken first,JToken last,JToken actual,double ratio)
        {
            double a=Number(first,"线性放样坐标"),b=Number(last,"线性放样坐标"),value=Number(actual,"线性放样坐标");
            return LoftRoundoffEqual(a+(b-a)*ratio,value);
        }

        static bool LoftRoundoffEqual(double first,double second)
        {
            // 仅容许双精度加减乘除的舍入误差，绝不使用或放宽用户的几何容差。
            return Math.Abs(first-second)<=64*2.2204460492503131e-16*Math.Max(1,Math.Max(Math.Abs(first),Math.Abs(second)));
        }

        public Curve SectionCurve(JObject section,JToken ring)
        {
            var origin=Point(section["origin"]); var side=Point(section["lateral"]);
            if(Math.Abs(side.Z)>Tolerance || Math.Abs(Math.Sqrt(side.X*side.X+side.Y*side.Y)-1)>1e-6)
                throw new ArgumentException("施工断面 lateral 必须为水平单位向量");
            var points=new List<Point3d>();
            foreach(var p in (JArray)ring)
            {
                double offset=Number(p[0],"偏距"), z=Number(p[1],"高程");
                points.Add(new Point3d(origin.X+side.X*offset,origin.Y+side.Y*offset,z));
            }
            if(points.Count<3) throw new ArgumentException("施工区域不足三个顶点");
            if(points[0].DistanceTo(points[points.Count-1])>Tolerance) points.Add(points[0]);
            return new PolylineCurve(points);
        }

        public List<Mesh> PipeSolids(JObject asset,string resourceRoot,Transform toLocal)
        {
            double radius=Number(asset["outer_diameter"],"管外径")/2;
            if(radius<=0) throw new ArgumentException("管外径必须大于零");
            var result=new List<Mesh>();
            var rails=new List<Curve>();var alignment=(JObject)asset["alignment"];
            if(alignment["native_curve_path"]!=null)
            {
                var individual=alignment["native_pipe_curves"] as JArray;
                if(individual!=null && individual.Count>0)
                    foreach(var item in individual)rails.Add(NativeAlignment.Read(resourceRoot,(string)item["path"],(string)item["sha256"],(string)item["curve_id"]));
                else rails.Add(NativeAlignment.Read(resourceRoot,(string)alignment["native_curve_path"],(string)alignment["native_curve_sha256"],(string)alignment["native_curve_id"]));
                foreach(var rail in rails)
                {
                    double shift=(double?)(asset["geometry_elevation_transform"]==null ? null : asset["geometry_elevation_transform"]["shift_m"])??0;
                    rail.Transform(Transform.Translation(0,0,shift));rail.Transform(toLocal);
                }
            }
            else foreach(var axis in (JArray)asset["pipe_axes"])rails.Add(new PolylineCurve(((JArray)axis).Select(Point)));
            foreach(var rail in rails)using(rail)
            {
                var pipes=Brep.CreatePipe(rail,radius,false,PipeCapMode.Flat,true,Tolerance,0.01);
                if(pipes==null || pipes.Length==0) throw new InvalidOperationException("原生管外包扫掠失败");
                foreach(var pipe in pipes) using(pipe) result.Add(MeshBrep(pipe,"管外包占位"));
            }
            return Union(result);
        }

        public List<Mesh> Union(IEnumerable<Mesh> source)
        {
            var items=new List<Mesh>();
            foreach(var item in source)if(!items.Any(old=>SameSolid(old,item)))items.Add(item);
            if(items.Count<2) return items;
            // 仅接触而无体积交叠的实体分别保留，可避免相切边生成非流形并集。
            var pending=new HashSet<int>(Enumerable.Range(0,items.Count));var groups=new List<List<Mesh>>();
            while(pending.Count>0)
            {
                int seed=pending.First();pending.Remove(seed);var queue=new Queue<int>();queue.Enqueue(seed);var group=new List<Mesh>();
                while(queue.Count>0)
                {
                    int current=queue.Dequeue();group.Add(items[current]);
                    foreach(int other in pending.ToArray())if(Overlaps(items[current],items[other])
                        && !ConvexSeparated(items[current],items[other]) && !ConvexSeparated(items[other],items[current]))
                    {pending.Remove(other);queue.Enqueue(other);}
                }
                groups.Add(group);
            }
            if(groups.Count>1)return groups.SelectMany(Union).ToList();
            return BrepBoolean(items,new List<Mesh>(),"union");
        }

        sealed class BoundaryWitnesses
        {
            public readonly List<Point3d> Points=new List<Point3d>();
            public int FaceCount;
            public uint Crc;
        }
        readonly Dictionary<Brep,BoundaryWitnesses> BoundaryWitnessCache=new Dictionary<Brep,BoundaryWitnesses>();
        readonly Dictionary<Tuple<Brep,Brep>,Tuple<uint,uint,bool>> NativeContainmentCache=new Dictionary<Tuple<Brep,Brep>,Tuple<uint,uint,bool>>();

        BoundaryWitnesses NativeBoundaryWitnesses(Brep brep)
        {
            BoundaryWitnesses cached;
            if(brep==null)return null;
            uint crc=brep.DataCRC(0);
            if(BoundaryWitnessCache.TryGetValue(brep,out cached) && cached.Crc==crc)return cached;
            string log;
            if(brep==null || !brep.IsValid || !brep.IsSolid || !brep.IsValidWithLog(out log)
                || brep.Faces.Count==0 || brep.Vertices.Count==0 || NativeBrepVolume(brep)<=0)return null;
            var result=new BoundaryWitnesses();var visited=new bool[brep.Faces.Count];
            for(int seed=0;seed<visited.Length;seed++)
            {
                if(visited[seed])continue;
                var queue=new Queue<int>();queue.Enqueue(seed);visited[seed]=true;
                Point3d representative=Point3d.Unset;
                while(queue.Count>0)
                {
                    int current=queue.Dequeue();result.FaceCount++;
                    var edges=brep.Faces[current].AdjacentEdges();
                    if(edges==null || edges.Length==0)return null;
                    foreach(int index in edges)
                    {
                        if(index<0 || index>=brep.Edges.Count)return null;
                        var edge=brep.Edges[index];var adjacent=edge.AdjacentFaces();
                        if(adjacent==null || adjacent.Length==0 || adjacent.Length>2 || !adjacent.Contains(current))return null;
                        foreach(int neighbor in adjacent)
                        {
                            if(neighbor<0 || neighbor>=visited.Length)return null;
                            if(!visited[neighbor]){visited[neighbor]=true;queue.Enqueue(neighbor);}
                        }
                        foreach(var vertex in new[]{edge.StartVertex,edge.EndVertex})
                            if(vertex!=null && vertex.VertexIndex>=0 && vertex.VertexIndex<brep.Vertices.Count && vertex.Location.IsValid
                                && !representative.IsValid)representative=vertex.Location;
                    }
                }
                // 没有可靠原顶点的闭合曲面分量不能用任意参数点猜测归属。
                if(!representative.IsValid)return null;
                result.Points.Add(representative);
            }
            if(result.FaceCount!=brep.Faces.Count || result.Points.Count==0)return null;
            result.Crc=crc;BoundaryWitnessCache[brep]=result;return result;
        }

        bool NativeBrepContains(Brep container,Brep other)
        {
            var outside=NativeBoundaryWitnesses(container);var inside=NativeBoundaryWitnesses(other);
            if(outside==null || inside==null)return false;
            Curve[] curves;Point3d[] points;
            bool complete=Intersection.BrepBrep(container,other,Tolerance,out curves,out points);
            bool noCrossing=complete && (curves==null || curves.Length==0) && (points==null || points.Length==0);
            if(curves!=null)foreach(var curve in curves)curve.Dispose();
            if(!noCrossing)return false;
            // 完整边界无交，每个连通分量的内外归属恒定。反向检查每个容器
            // 边界分量，防止被减体包住容器的独立内孔或嵌套空腔。
            foreach(var point in inside.Points)
            {
                var nearest=container.ClosestPoint(point);
                if(!nearest.IsValid || nearest.DistanceTo(point)<=Tolerance
                    || !container.IsPointInside(point,Tolerance,true))return false;
            }
            foreach(var point in outside.Points)
            {
                var nearest=other.ClosestPoint(point);
                if(!nearest.IsValid || nearest.DistanceTo(point)<=Tolerance
                    || other.IsPointInside(point,Tolerance,false))return false;
            }
            return true;
        }

        bool NativeSolidContains(Mesh container,Mesh other)
        {
            Brep a,b;
            if(!Breps.TryGetValue(container,out a) || !Breps.TryGetValue(other,out b))return false;
            // 计量BRep注册后不就地编辑；同一原pair的完整边界证据可复用。
            var key=Tuple.Create(a,b);uint crcA=a.DataCRC(0),crcB=b.DataCRC(0);Tuple<uint,uint,bool> cached;
            if(NativeContainmentCache.TryGetValue(key,out cached) && cached.Item1==crcA && cached.Item2==crcB)return cached.Item3;
            bool contained=NativeBrepContains(a,b);NativeContainmentCache[key]=Tuple.Create(crcA,crcB,contained);return contained;
        }

        public List<Mesh> Difference(IEnumerable<Mesh> source,IEnumerable<Mesh> subtract)
        {
            var a=source.ToList(); var b=subtract.ToList();
            if(a.Count==0 || b.Count==0) return a;
            // 完全同一实体的差集为空，避免原生网格布尔的共面退化。
            a=a.Where(m=>!b.Any(n=>SameSolid(m,n))).ToList();
            if(a.Count==0) return a;
            if(a.Count>1)return a.SelectMany(m=>Difference(new[]{m},b)).ToList();
            // 仅排除完整原生计量界之间的明确正间隙；接触及容差内候选保留。
            b=b.Where(n=>!SeparatedInBroadPhase(a[0],n)).ToList();
            if(b.Count==0)return a;
            if(b.Count>1)
            {
                Brep exact;
                if(Breps.TryGetValue(a[0],out exact) && exact.Faces.Any(face=>!face.IsPlanar(1e-8)))
                {
                    // 曲体减连续施工域时先合并完整公共端面，减少原生曲面反复修剪。
                    List<Mesh> combined=null;
                    try{combined=BrepBoolean(b,new List<Mesh>(),"union");}catch(InvalidOperationException){}
                    if(combined!=null && combined.Count==1)return Difference(a,combined);
                }
                foreach(var cutter in b)a=Difference(a,new[]{cutter});return a;
            }
            if(!Overlaps(a[0],b[0]))return a;
            if(NativeSolidContains(b[0],a[0]))return new List<Mesh>();
            if(ConvexSeparated(a[0],b[0]) || ConvexSeparated(b[0],a[0]))return a;
            if(ConvexContains(b[0],a[0]))return new List<Mesh>();
            if(!a.Any(m=>b.Any(n=>Overlaps(m,n))))return a;
            try{return BrepBoolean(a,b,"difference");}
            catch(InvalidOperationException){return SplitDifference(a,b);}
        }

        public List<Mesh> Intersect(IEnumerable<Mesh> source,IEnumerable<Mesh> other)
        {
            var a=source.ToList(); var b=other.ToList();
            if(a.Count==0 || b.Count==0) return new List<Mesh>();
            if(a.Count>1 || b.Count>1)return a.SelectMany(m=>b.SelectMany(n=>Intersect(new[]{m},new[]{n}))).ToList();
            if(!Overlaps(a[0],b[0]))return new List<Mesh>();
            if(NativeSolidContains(b[0],a[0]))return a;
            if(NativeSolidContains(a[0],b[0]))return b;
            if(ConvexSeparated(a[0],b[0]) || ConvexSeparated(b[0],a[0]))return new List<Mesh>();
            if(ConvexContains(b[0],a[0]))return a;
            if(ConvexContains(a[0],b[0]))return b;
            if(a.All(m=>b.Any(n=>SameSolid(m,n))))return a;
            if(b.All(m=>a.Any(n=>SameSolid(m,n))))return b;
            if(!a.Any(m=>b.Any(n=>Overlaps(m,n))))return new List<Mesh>();
            return BrepBoolean(a,b,"intersection");
        }

        List<Mesh> BrepBoolean(List<Mesh> a,List<Mesh> b,string operation)
        {
            // 共面网格边在早期 Rhino 8 内核中可能返回非流形体，退回原生 Brep 运算。
            var ba=a.Select(BrepFor).ToList();
            var bb=b.Select(BrepFor).ToList();
            try
            {
                foreach(var brep in ba.Concat(bb))if(brep!=null){if(brep.SolidOrientation==BrepSolidOrientation.Inward)brep.Flip();}
                Brep[] result=null;
                // 共面交线必要时使用更严格的内部求交容差，始终不放宽用户声明容差。
                foreach(double factor in new[]{1.0,0.1,0.01,0.001,0.0001})
                {
                    var candidate=operation=="union" ? Brep.CreateBooleanUnion(ba,Tolerance*factor)
                        : operation=="difference" ? Brep.CreateBooleanDifference(ba,bb,Tolerance*factor)
                        : Brep.CreateBooleanIntersection(ba,bb,Tolerance*factor);
                    try
                    {
                    if(candidate!=null && candidate.Length>0 && operation=="difference" && candidate.All(x=>x.IsValid) && candidate.Any(x=>!x.IsSolid))
                    {
                        // 相切圆管的原生差集可能只缺共面端盖；只在交差体积守恒时接受原生封盖。
                        var capped=candidate.Select(x=>x.IsSolid ? x.DuplicateBrep() : x.CapPlanarHoles(Tolerance*factor)).ToArray();
                        if(capped.All(x=>x!=null && x.IsValid && x.IsSolid))
                        {
                            var common=Brep.CreateBooleanIntersection(ba,bb,Tolerance*factor);
                            if(common!=null && common.Length>0 && common.All(x=>x.IsValid && x.IsSolid))
                            {
                                double original=ba.Sum(x=>NativeBrepVolume(x));
                                if(Math.Abs(capped.Sum(x=>NativeBrepVolume(x))+common.Sum(x=>NativeBrepVolume(x))-original)<=Math.Max(1e-7,original*1e-7))
                                {foreach(var part in candidate)part.Dispose();candidate=capped;capped=null;}
                            }
                            if(common!=null)foreach(var part in common)part.Dispose();
                        }
                        if(capped!=null)foreach(var part in capped)if(part!=null)part.Dispose();
                    }
                    bool valid=candidate!=null && candidate.Length>0 && candidate.All(x=>x.IsValid && x.IsSolid);
                    if(valid && operation=="union")
                    {
                        double total=ba.Sum(x=>NativeBrepVolume(x)),largest=ba.Max(x=>NativeBrepVolume(x));
                        double combined=candidate.Sum(x=>NativeBrepVolume(x));
                        valid=combined<=total+Math.Max(1e-7,total*1e-7) && combined>=largest-Math.Max(1e-7,largest*1e-7);
                    }
                    if(valid && operation=="intersection")
                    {
                        double limit=Math.Min(ba.Sum(x=>NativeBrepVolume(x)),bb.Sum(x=>NativeBrepVolume(x)));
                        valid=candidate.Sum(x=>NativeBrepVolume(x))<=limit+Math.Max(1e-7,limit*1e-7);
                        // 闭合与体积上限不足以证明交集：早期内核会在漏交线时误返整个小输入。
                        // 每个候选的边界顶点必须位于两个原实体内或其真实边界上。
                        if(valid && ba.Count==1 && bb.Count==1)
                            valid=IntersectionBoundaryWithin(candidate,ba[0]) && IntersectionBoundaryWithin(candidate,bb[0]);
                        if(valid && ba.Count==1 && bb.Count==1 && NativeBooleanRecovery.RequiresTrimPrecision(ba[0],bb[0]))
                        {
                            var paired=Brep.CreateBooleanDifference(ba,bb,Tolerance*factor);
                            try
                            {
                                if(paired!=null && paired.Length>0)
                                    valid=NativeBooleanRecovery.AcceptPositiveCandidates(ba[0],bb[0],paired,candidate,Tolerance,Tolerance*factor);
                            }
                            finally{if(paired!=null)foreach(var part in paired)part.Dispose();}
                        }
                    }
                    if(valid && operation=="difference")
                    {
                        var common=Brep.CreateBooleanIntersection(ba,bb,Tolerance*factor);
                        try
                        {
                            double original=ba.Sum(x=>NativeBrepVolume(x));
                            valid=common!=null && common.All(x=>x.IsValid && x.IsSolid)
                                && Math.Abs(candidate.Sum(x=>NativeBrepVolume(x))+common.Sum(x=>NativeBrepVolume(x))-original)<=Math.Max(1e-7,original*1e-7)
                                && NativeBooleanRecovery.CurvedBoundaryConsistent(common,Tolerance);
                            if(valid && common.Length>0 && ba.Count==1 && bb.Count==1 && NativeBooleanRecovery.RequiresTrimPrecision(ba[0],bb[0]))
                                valid=NativeBooleanRecovery.AcceptPositiveCandidates(ba[0],bb[0],candidate,common,Tolerance,Tolerance*factor);
                        }
                        finally{if(common!=null)foreach(var part in common)part.Dispose();}
                    }
                    if(valid)valid=NativeBooleanRecovery.CurvedBoundaryConsistent(candidate,Tolerance);
                    if(valid){result=candidate;candidate=null;break;}
                    }
                    finally{if(candidate!=null)foreach(var part in candidate)part.Dispose();}
                }
                if(result==null && operation!="union" && ba.Count==1 && bb.Count==1)
                {
                    // 保留原面和修剪边，只插入周期曲面的精确结点以恢复求交搜索。
                    // 差交必须成对闭合、守恒并通过内部面/修剪边归属复核。
                    Brep[] recoveredDifference,recoveredCommon;
                    if(NativeBooleanRecovery.TryPair(ba[0],bb[0],Tolerance,out recoveredDifference,out recoveredCommon))
                    {
                        result=operation=="difference"?recoveredDifference:recoveredCommon;
                        foreach(var unused in operation=="difference"?recoveredCommon:recoveredDifference)unused.Dispose();
                    }
                }
                if(result==null && operation=="difference")
                {
                    // Rhino 8.1 对完全包含的共面差集可返回 null；用独立原生交集量证实为空。
                    var intersection=Brep.CreateBooleanIntersection(ba,bb,Tolerance);
                    if(intersection!=null && intersection.Length>0 && intersection.All(x=>x.IsValid && x.IsSolid))
                    {
                        double original=ba.Sum(x=>NativeBrepVolume(x)),common=intersection.Sum(x=>NativeBrepVolume(x));
                        foreach(var part in intersection)part.Dispose();
                        if(Math.Abs(original-common)<=Math.Max(Tolerance*Tolerance*Tolerance,Math.Abs(original)*1e-9))return new List<Mesh>();
                    }
                }
                if(result==null && operation=="intersection")
                {
                    // 仅面/边接触时交集可返回 null；差集保持完整原体积才能确认零体积交集。
                    var remainder=Brep.CreateBooleanDifference(ba,bb,Tolerance*0.01);
                    if(remainder!=null && remainder.Length>0 && remainder.All(x=>x.IsValid && x.IsSolid))
                    {
                        double original=ba.Sum(x=>NativeBrepVolume(x)),rest=remainder.Sum(x=>NativeBrepVolume(x));
                        foreach(var part in remainder)part.Dispose();
                        if(Math.Abs(original-rest)<=Math.Max(Tolerance*Tolerance*Tolerance,Math.Abs(original)*1e-9))return new List<Mesh>();
                    }
                }
                if(result==null)
                {
                    if(operation!="union" && ba.Count==1 && bb.Count==1 && NativeSurfacesSeparated(ba[0],bb[0]))
                        return operation=="difference" ? a : new List<Mesh>();
                    string debug=Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS");
                    if(!String.IsNullOrEmpty(debug))
                    {
                        System.IO.Directory.CreateDirectory(debug);
                        using(var file=new Rhino.FileIO.File3dm())
                        {
                            foreach(var br in ba)file.Objects.AddBrep(br,new Rhino.DocObjects.ObjectAttributes{Name="source"});
                            foreach(var br in bb)file.Objects.AddBrep(br,new Rhino.DocObjects.ObjectAttributes{Name="subtract"});
                            file.Write(System.IO.Path.Combine(debug,operation+"-"+DateTime.UtcNow.Ticks+".3dm"),8);
                        }
                    }
                    throw new InvalidOperationException("原生 Brep "+operation+" 失败");
                }
                var meshes=new List<Mesh>();
                foreach(var brep in result)using(brep)
                {
                    if(brep.IsSolid)meshes.Add(MeshBrep(brep,"Brep "+operation));
                    else using(var capped=brep.CapPlanarHoles(Tolerance))meshes.Add(MeshBrep(capped,"Brep "+operation));
                }
                return meshes;
            }
            finally {foreach(var brep in ba.Concat(bb)) if(brep!=null) brep.Dispose();}
        }

        static double NativeBrepVolume(Brep brep)
        {using(var properties=VolumeMassProperties.Compute(brep,true,false,false,false,1e-9,1e-9)){if(properties==null)throw new InvalidOperationException("原生Brep体积失败");return Math.Abs(properties.Volume);}}

        bool IntersectionBoundaryWithin(IEnumerable<Brep> candidates,Brep container)
        {
            double tolerance=Math.Min(Tolerance,MeasurementLengthTolerance);
            var bounds=container.GetBoundingBox(true);bounds.Inflate(tolerance);
            foreach(var candidate in candidates)
            {
                var box=candidate.GetBoundingBox(true);
                if(!bounds.Contains(box))return false;
                foreach(var vertex in candidate.Vertices)
                {
                    var point=vertex.Location;
                    if(!container.IsPointInside(point,tolerance,false)
                        && container.ClosestPoint(point).DistanceTo(point)>tolerance)return false;
                }
            }
            return true;
        }

        bool NativeSurfacesSeparated(Brep a,Brep b)
        {
            // 无边界相交，且各闭合边界分量位于另一实体外部，才能证明实体分离。
            // 不用少量内部采样点或包围盒重叠来猜测零工程量。
            if(a.Vertices.Count==0 || b.Vertices.Count==0 || a.Faces.Concat(b.Faces).Any(face=>face.AdjacentEdges().Length==0))return false;
            Curve[] curves;Point3d[] points;double tolerance=Math.Min(1e-7,Tolerance);
            bool complete=Intersection.BrepBrep(a,b,tolerance,out curves,out points);
            bool noCrossing=complete && (curves==null || curves.Length==0) && (points==null || points.Length==0);
            if(curves!=null)foreach(var curve in curves)curve.Dispose();
            if(!noCrossing)return false;
            return a.Vertices.All(v=>!b.IsPointInside(v.Location,tolerance,false) && b.ClosestPoint(v.Location).DistanceTo(v.Location)>tolerance)
                && b.Vertices.All(v=>!a.IsPointInside(v.Location,tolerance,false) && a.ClosestPoint(v.Location).DistanceTo(v.Location)>tolerance);
        }

        List<Mesh> SplitDifference(List<Mesh> source,List<Mesh> subtract)
        {
            if(SplitDepth>=3)throw new InvalidOperationException("相切实体分区后原生差集仍失败");
            SplitDepth++;
            try
            {
                var clip=subtract[0].GetBoundingBox(true);
                Vector3d normal=clip.Max.X-clip.Min.X>clip.Max.Y-clip.Min.Y ? Vector3d.YAxis : Vector3d.XAxis;
                Plane? pipePlane=null;
                using(var cutter=BrepFor(subtract[0]))foreach(var face in cutter.Faces)
                {
                    Cylinder cylinder;
                    if(face.TryGetCylinder(out cylinder,Tolerance))
                    {
                        var lateral=Vector3d.CrossProduct(cylinder.Axis,Vector3d.ZAxis);
                        if(lateral.Unitize())pipePlane=new Plane(cylinder.Center,lateral);
                        break;
                    }
                }
                var pieces=new List<Mesh>();
                foreach(var mesh in source)
                using(var brep=BrepFor(mesh))
                {
                    // 切平面须穿过本次被减体；全局切割体的中心可能位于该片段之外。
                    var center=brep.GetBoundingBox(true).Center;
                    var plane=pipePlane??new Plane(center,normal);var opposite=new Plane(plane.Origin,-plane.Normal);
                    var first=brep.Trim(plane,Tolerance);var second=brep.Trim(opposite,Tolerance);
                    if(first==null || second==null)throw new InvalidOperationException("原生相切分区失败");
                    var split=new List<Mesh>();
                    foreach(var fragment in first.Concat(second))using(fragment)using(var capped=fragment.CapPlanarHoles(Tolerance))split.Add(MeshBrep(capped,"相切土体分区"));
                    if(Math.Abs(Volume(split)-Volume(new[]{mesh}))>Math.Max(0.001,Volume(new[]{mesh})*0.0001))throw new InvalidOperationException("相切分区体积不守恒："+Volume(split)+"/"+Volume(new[]{mesh})+"，Brep="+NativeBrepVolume(brep)+"，片数="+split.Count);
                    foreach(var part in split)
                    {
                        var partBounds=part.GetBoundingBox(true);var cutters=new List<Mesh>();
                        // 被减体与切割体使用同一分区平面，避免完整圆柱跨越半体边界再次形成相切退化。
                        foreach(var cutter in subtract)
                        using(var cutterBrep=BrepFor(cutter))
                        {
                            var piecesA=cutterBrep.Trim(plane,Tolerance);var piecesB=cutterBrep.Trim(opposite,Tolerance);
                            if(piecesA==null || piecesB==null){cutters.Add(cutter);continue;}
                            foreach(var piece in piecesA.Concat(piecesB))using(piece)using(var capped=piece.CapPlanarHoles(Tolerance))
                            {
                                var made=MeshBrep(capped,"相切占位体分区");if(Overlaps(part,made))cutters.Add(made);
                            }
                        }
                        pieces.AddRange(Difference(new[]{part},cutters));
                    }
                }
                return pieces;
            }
            finally {SplitDepth--;}
        }

        Brep BrepFor(Mesh mesh)
        {
            Brep brep;
            if(Breps.TryGetValue(mesh,out brep))return brep.DuplicateBrep();
            bool trace=!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS"));
            if(trace)Console.WriteLine("BREP_CONVERT faces="+mesh.Faces.Count);
            brep=mesh.Faces.Count>100 ? CompactPlanarBrep(mesh) : null;
            if(brep!=null){Breps[mesh]=brep.DuplicateBrep();return brep;}
            brep=Brep.CreateFromMesh(mesh,true);
            if(brep==null || !brep.IsValid || !brep.IsSolid)
            {if(brep!=null)brep.Dispose();throw new InvalidOperationException("原生网格转换未形成有效闭合Brep");}
            if(trace)Console.WriteLine("BREP_MERGE faces="+brep.Faces.Count);
            using(var original=brep)brep=NormalizeBrepCopy(original,NativeBrepVolume(original),"网格转Brep");
            if(trace)Console.WriteLine("BREP_READY faces="+brep.Faces.Count);
            Breps[mesh]=brep.DuplicateBrep();return brep;
        }

        public Brep CompactPlanarBrep(Mesh source)
        {
            // 原生共面分组后逐组建面，避免把共面底面的大量三角片逐对合并。
            // 只处理数值精度内共面的面片，最后以原始闭合网格核对体积。
            using(var grouped=source.DuplicateMesh())
            {
                grouped.MergeAllCoplanarFaces(1e-8,1e-10);
                var pieces=new List<Brep>();var used=new HashSet<uint>();
                try
                {
                    foreach(var ngon in grouped.Ngons)
                    {
                        using(var patch=new Mesh())
                        {
                            patch.Vertices.UseDoublePrecisionVertices=true;var mapping=new Dictionary<int,int>();
                            foreach(uint faceId in ngon.FaceIndexList())
                            {
                                used.Add(faceId);var face=grouped.Faces[(int)faceId];var ids=new[]{face.A,face.B,face.C,face.D};
                                foreach(int v in ids)if(!mapping.ContainsKey(v))mapping[v]=patch.Vertices.Add(grouped.Vertices.Point3dAt(v));
                                if(face.IsQuad)patch.Faces.AddFace(mapping[face.A],mapping[face.B],mapping[face.C],mapping[face.D]);
                                else patch.Faces.AddFace(mapping[face.A],mapping[face.B],mapping[face.C]);
                            }
                            var boundaries=patch.GetNakedEdges();if(boundaries==null)return null;
                            var curves=boundaries.Select(line=>{line.ReduceSegments(1e-10);return (Curve)new PolylineCurve(line);}).ToArray();
                            var made=Brep.CreatePlanarBreps(curves,1e-8);foreach(var curve in curves)curve.Dispose();
                            if(made==null)return null;pieces.AddRange(made);
                        }
                    }
                    for(int n=0;n<grouped.Faces.Count;n++)if(!used.Contains((uint)n))
                    {
                        var f=grouped.Faces[n];
                        var face=f.IsTriangle ? Brep.CreateFromCornerPoints(grouped.Vertices.Point3dAt(f.A),grouped.Vertices.Point3dAt(f.B),grouped.Vertices.Point3dAt(f.C),1e-8)
                            : Brep.CreateFromCornerPoints(grouped.Vertices.Point3dAt(f.A),grouped.Vertices.Point3dAt(f.B),grouped.Vertices.Point3dAt(f.C),grouped.Vertices.Point3dAt(f.D),1e-8);
                        if(face==null)return null;pieces.Add(face);
                    }
                    var joined=Brep.JoinBreps(pieces,1e-7);
                    if(joined==null)return null;
                    if(joined.Length!=1 || !joined[0].IsSolid || !joined[0].IsValid){foreach(var b in joined)b.Dispose();return null;}
                    using(var a=VolumeMassProperties.Compute(source))using(var b=VolumeMassProperties.Compute(joined[0]))
                        if(a==null || b==null || Math.Abs(Math.Abs(a.Volume)-Math.Abs(b.Volume))>Math.Max(1e-7,Math.Abs(a.Volume)*1e-10)){joined[0].Dispose();return null;}
                    return joined[0];
                }
                finally{foreach(var piece in pieces)piece.Dispose();}
            }
        }

        bool SameSolid(Mesh a,Mesh b)
        {
            if(Object.ReferenceEquals(a,b))return true;
            if(SeparatedInBroadPhase(a,b))return false;
            if(GeometryBase.GeometryEquals(a,b))return true;
            Brep ba,bb;
            return Breps.TryGetValue(a,out ba) && Breps.TryGetValue(b,out bb) && ba.IsDuplicate(bb,Tolerance*0.1);
        }

        static bool BooleanMeshValid(Mesh mesh)
        {
            bool oriented,boundary;
            return mesh.IsValid && mesh.IsClosed && mesh.IsManifold(true,out oriented,out boundary) && oriented && !boundary;
        }

        bool ExactBooleanMesh(Mesh mesh)
        {
            bool exact;
            if(ExactSectionMeshes.TryGetValue(mesh,out exact))return exact;
            exact=CheckExactSectionMesh(mesh);ExactSectionMeshes[mesh]=exact;
            if(!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("QX_GEOMETRY_DIAGNOSTICS")))
                Console.WriteLine("SECTION_PROXY exact="+exact+" faces="+mesh.Faces.Count);
            return exact;
        }

        bool CheckExactSectionMesh(Mesh mesh)
        {
            if(!BooleanMeshValid(mesh))return false;
            Brep brep;
            if(!Breps.TryGetValue(mesh,out brep))return true;
            if(brep.Faces.Any(face=>!face.IsPlanar(1e-8)))return false;
            using(var mass=VolumeMassProperties.Compute(mesh))
            {
                double exact=NativeBrepVolume(brep);
                return mass!=null && Math.Abs(Math.Abs(mass.Volume)-exact)<=Math.Max(1e-7,exact*1e-9);
            }
        }

        bool Overlaps(Mesh a,Mesh b)
        {
            if(SeparatedInBroadPhase(a,b))return false;
            var x=a.GetBoundingBox(true);var y=b.GetBoundingBox(true);
            return Math.Min(x.Max.X,y.Max.X)-Math.Max(x.Min.X,y.Min.X)>Tolerance
                && Math.Min(x.Max.Y,y.Max.Y)-Math.Max(x.Min.Y,y.Min.Y)>Tolerance
                && Math.Min(x.Max.Z,y.Max.Z)-Math.Max(x.Min.Z,y.Min.Z)>Tolerance;
        }

        void RegisterBroadPhaseFrame(JArray sections)
        {
            if(BroadPhaseFrame.IsValid || sections==null || sections.Count==0)return;
            var tangent=sections[0]["tangent"] as JArray;
            if(tangent==null || tangent.Count!=3 || tangent.Any(value=>value.Type!=Newtonsoft.Json.Linq.JTokenType.Float && value.Type!=Newtonsoft.Json.Linq.JTokenType.Integer))return;
            var direction=new Vector3d((double)tangent[0],(double)tangent[1],(double)tangent[2]);
            if(!direction.IsValid || !direction.Unitize())return;
            var plane=new Plane(Point3d.Origin,direction);
            if(plane.IsValid)BroadPhaseFrame=plane;
        }

        BoundingBox BroadPhaseBox(Mesh mesh)
        {
            BoundingBox bounds;
            if(BroadPhaseBounds.TryGetValue(mesh,out bounds))return bounds;
            Brep exact;
            // 使用完整计量几何的原生包围界，曲面不能用显示网格顶点代替。
            GeometryBase shape=Breps.TryGetValue(mesh,out exact) ? (GeometryBase)exact : mesh;
            bounds=shape.GetBoundingBox(BroadPhaseFrame);
            BroadPhaseBounds[mesh]=bounds;
            return bounds;
        }

        bool SeparatedInBroadPhase(Mesh a,Mesh b)
        {
            if(!BroadPhaseFrame.IsValid)return false;
            var x=BroadPhaseBox(a);var y=BroadPhaseBox(b);
            if(!x.IsValid || !y.IsValid)return false;
            // 接触和容差内近距继续走原有精确检查；此处只排除明确分离的候选。
            double scale=Math.Max(1,Math.Max(Math.Max(MaxAbsoluteCoordinate(x.Min),MaxAbsoluteCoordinate(x.Max)),Math.Max(MaxAbsoluteCoordinate(y.Min),MaxAbsoluteCoordinate(y.Max))));
            double padding=Tolerance+64*2.2204460492503131e-16*scale;
            return y.Min.X-x.Max.X>padding || x.Min.X-y.Max.X>padding
                || y.Min.Y-x.Max.Y>padding || x.Min.Y-y.Max.Y>padding
                || y.Min.Z-x.Max.Z>padding || x.Min.Z-y.Max.Z>padding;
        }

        static double MaxAbsoluteCoordinate(Point3d point)
        {
            return Math.Max(Math.Abs(point.X),Math.Max(Math.Abs(point.Y),Math.Abs(point.Z)));
        }

        bool ConvexContains(Mesh container,Mesh other)
        {
            var planes=GetConvexPlanes(container);
            if(planes==null)return false;
            using(var shape=MeasurementGeometry(other))foreach(var item in planes)
            {
                var bounds=shape.GetBoundingBox(item.Item1);
                if(!bounds.IsValid)return false;
                if(item.Item2<0 ? bounds.Max.Z>Tolerance*0.1 : bounds.Min.Z < -Tolerance*0.1)return false;
            }
            return true;
        }

        bool ConvexSeparated(Mesh container,Mesh other)
        {
            var planes=GetSupportingPlanes(container);
            if(planes==null)return false;
            // 非凸土体也可用包住整个实体的支撑面证明分离，不能只看世界坐标包围盒。
            using(var shape=MeasurementGeometry(other))foreach(var item in planes)
            {
                var bounds=shape.GetBoundingBox(item.Item1);
                if(item.Item2<0 ? bounds.Min.Z>=-1e-9 : bounds.Max.Z<=1e-9)return true;
            }
            return false;
        }

        List<Tuple<Plane,int>> GetSupportingPlanes(Mesh container)
        {
            if(!Breps.ContainsKey(container) && container.Faces.Count>12)return null;
            List<Tuple<Plane,int>> planes;
            if(SupportingPlanes.TryGetValue(container,out planes))return planes;
            planes=new List<Tuple<Plane,int>>();
            using(var brep=BrepFor(container))
            {
                var vertices=brep.Vertices.Select(v=>v.Location).ToArray();
                foreach(var face in brep.Faces)
                {
                    Plane plane;
                    if(!face.TryGetPlane(out plane,1e-8))continue;
                    double min=vertices.Min(p=>plane.DistanceTo(p)),max=vertices.Max(p=>plane.DistanceTo(p));
                    if(min < -1e-8 && max > 1e-8)continue;
                    var bounds=brep.GetBoundingBox(plane);
                    if(bounds.Min.Z < -1e-8 && bounds.Max.Z > 1e-8)continue;
                    int side=bounds.Max.Z<=1e-8 ? -1 : 1;
                    if(!planes.Any(p=>Math.Abs(Vector3d.Multiply(p.Item1.Normal,plane.Normal))>1-1e-10 && Math.Abs(p.Item1.DistanceTo(plane.Origin))<1e-8))
                        planes.Add(Tuple.Create(plane,side));
                }
            }
            SupportingPlanes[container]=planes;return planes;
        }

        List<Tuple<Plane,int>> GetConvexPlanes(Mesh container)
        {
            if(!Breps.ContainsKey(container) && container.Faces.Count>12)return null;
            List<Tuple<Plane,int>> planes;
            if(!ConvexPlanes.TryGetValue(container,out planes))
            {
                planes=new List<Tuple<Plane,int>>();
                using(var brep=BrepFor(container))
                {
                    var vertices=brep.Vertices.Select(v=>v.Location).ToArray();
                    foreach(var face in brep.Faces)
                    {
                        Plane plane;
                        if(!face.TryGetPlane(out plane,Tolerance)){planes=null;break;}
                        double min=vertices.Min(p=>plane.DistanceTo(p)),max=vertices.Max(p=>plane.DistanceTo(p));
                        if(min < -Tolerance && max > Tolerance){planes=null;break;}
                        planes.Add(Tuple.Create(plane,max<=Tolerance ? -1 : 1));
                    }
                }
                ConvexPlanes[container]=planes;
            }
            return planes==null || planes.Count<4 ? null : planes;
        }

        List<Mesh> BooleanResult(Mesh[] result,Rhino.Commands.Result status,string label)
        {
            if(result==null || result.Length==0 || status!=Rhino.Commands.Result.Success)
                throw new InvalidOperationException(label+"失败，Rhino状态="+status);
            return result.Where(m=>m!=null && m.Faces.Count>0).Select(m=>CheckSolid(m,label)).ToList();
        }

        public double Volume(IEnumerable<Mesh> meshes)
        {
            double volume=0;
            foreach(var mesh in meshes)
            {
                double cached;if(Volumes.TryGetValue(mesh,out cached)){volume+=cached;continue;}
                CheckSolid(mesh,"待量算实体");
                Brep exact;
                if(Breps.TryGetValue(mesh,out exact)){cached=NativeBrepVolume(exact);Volumes[mesh]=cached;volume+=cached;continue;}
                using(var properties=VolumeMassProperties.Compute(mesh))
                {
                    if(properties==null || Double.IsNaN(properties.Volume) || properties.Volume < -Tolerance)
                        throw new InvalidOperationException("Rhino 原生实体体积无效");
                    cached=Math.Max(0,properties.Volume);Volumes[mesh]=cached;volume+=cached;
                }
            }
            return volume;
        }

        public GeometryBase MeasurementGeometry(Mesh proxy)
        {
            Brep exact;
            return Breps.TryGetValue(proxy,out exact) ? (GeometryBase)exact.DuplicateBrep() : proxy.DuplicateMesh();
        }

        internal static bool PlanarContactCertificate(Curve intersection,BrepFace planar,BrepFace other,double tolerance)
        {
            if(intersection==null||!intersection.IsValid||tolerance<=0)return false;
            double recognitionTolerance=Math.Min(tolerance,1e-8);
            Plane plane;if(!planar.TryGetPlane(out plane,recognitionTolerance)||!plane.IsValid)return false;
            var surface=other.UnderlyingSurface();Cylinder cylinder;
            // 只接受可确认的圆柱，避免通用曲面的局部共面片被误当作线接触。
            if(surface==null||!surface.IsValid||!surface.TryGetCylinder(out cylinder,recognitionTolerance)
                ||!cylinder.IsValid||!cylinder.Center.IsValid||!cylinder.Axis.IsValid
                ||Double.IsNaN(cylinder.Radius)||Double.IsInfinity(cylinder.Radius)||cylinder.Radius<=0)return false;
            var axis=cylinder.Axis;if(!axis.Unitize()||Math.Abs(axis*plane.Normal)>1e-10)return false;
            if(Math.Abs(Math.Abs(plane.DistanceTo(cylinder.Center))-cylinder.Radius)>recognitionTolerance)return false;
            var planarSurface=planar.UnderlyingSurface();if(planarSurface==null||!planarSurface.IsValid)return false;
            var planarBox=planarSurface.GetBoundingBox(plane);var surfaceBox=surface.GetBoundingBox(plane);
            var curveBox=intersection.GetBoundingBox(plane);
            if(!planarBox.IsValid||!surfaceBox.IsValid||!curveBox.IsValid)return false;
            var coordinates=new[]{planarBox.Min.X,planarBox.Min.Y,planarBox.Min.Z,planarBox.Max.X,planarBox.Max.Y,planarBox.Max.Z,
                surfaceBox.Min.X,surfaceBox.Min.Y,surfaceBox.Min.Z,surfaceBox.Max.X,surfaceBox.Max.Y,surfaceBox.Max.Z,
                curveBox.Min.X,curveBox.Min.Y,curveBox.Min.Z,curveBox.Max.X,curveBox.Max.Y,curveBox.Max.Z};
            if(coordinates.Any(value=>Double.IsNaN(value)||Double.IsInfinity(value)))return false;
            double roundoff=Math.Min(tolerance,Math.Min(1e-9,32*2.2204460492503131e-16*Math.Max(1,coordinates.Max(value=>Math.Abs(value)))));
            // 整个原曲面必须严格同侧；反侧只给舍入余量，工程长度容差不能掩盖真实穿面。
            if(Math.Max(Math.Abs(planarBox.Min.Z),Math.Abs(planarBox.Max.Z))>roundoff)return false;
            bool oneSide=surfaceBox.Min.Z>=-roundoff&&surfaceBox.Max.Z>tolerance
                ||surfaceBox.Max.Z<=roundoff&&surfaceBox.Min.Z<-tolerance;
            if(!oneSide)return false;
            return Math.Max(Math.Abs(curveBox.Min.Z),Math.Abs(curveBox.Max.Z))<=tolerance;
        }

        public void CheckIntersections(Mesh proxy)
        {
            Polyline[] perforations,overlaps;Mesh overlapMesh;
            using(var log=new Rhino.FileIO.TextLog())
            {
                bool completed=proxy.GetSelfIntersections(1e-7,out perforations,true,out overlaps,true,out overlapMesh,log,System.Threading.CancellationToken.None,null);
                try
                {
                    if(!completed)throw new InvalidOperationException("原生实体自交检查失败："+log.ToString());
                    double area=0;if(overlapMesh!=null&&overlapMesh.Faces.Count>0)using(var mass=AreaMassProperties.Compute(overlapMesh))
                    {
                        if(mass==null||Double.IsNaN(mass.Area)||Double.IsInfinity(mass.Area))throw new InvalidOperationException("原生重叠面面积检查失败");
                        area=Math.Abs(mass.Area);
                    }
                    double length=perforations==null || perforations.Length==0 ? 0 : perforations.Max(line=>line.Length);
                    if(length>Tolerance || area>Tolerance*Tolerance)
                    {
                        if(area>Tolerance*Tolerance)throw new InvalidOperationException("量算实体存在重叠面，面积="+area);
                        Brep exact;
                        if(!Breps.TryGetValue(proxy,out exact))throw new InvalidOperationException("量算网格存在自交或重叠面：交线最大长度="+length+"，重叠面积="+area);
                        // 接触点附近的显示网格可能穿过解析曲面，须回到计量 Brep 核对实际面交线。
                        for(int a=0;a<exact.Faces.Count;a++)for(int b=a+1;b<exact.Faces.Count;b++)
                        {
                            var edgesA=exact.Faces[a].AdjacentEdges().Select(n=>exact.Edges[n]).ToArray();
                            var edgesB=exact.Faces[b].AdjacentEdges().Select(n=>exact.Edges[n]).ToArray();
                            using(var first=exact.Faces[a].DuplicateFace(false))using(var second=exact.Faces[b].DuplicateFace(false))
                            {
                                Curve[] curves;Point3d[] points;
                                double exactTolerance=Math.Min(Tolerance,1e-7);
                                double boundaryTolerance=Math.Min(Tolerance,MeasurementLengthTolerance);
                                if(!Intersection.BrepBrep(first,second,exactTolerance,out curves,out points))throw new InvalidOperationException("计量 Brep 面自交复核失败");
                                foreach(var curve in curves??new Curve[0])using(curve)
                                {
                                    if(curve.GetLength()<=Tolerance)continue;
                                    // 面内相切也可形成接触线；仅完整曲面同侧证明通过时接受，真实穿面仍拒绝。
                                    if(PlanarContactCertificate(curve,exact.Faces[a],exact.Faces[b],boundaryTolerance)
                                        ||PlanarContactCertificate(curve,exact.Faces[b],exact.Faces[a],boundaryTolerance))continue;
                                    foreach(double fraction in new[]{0.1,0.3,0.5,0.7,0.9})
                                    {
                                        var point=curve.PointAtNormalizedLength(fraction);
                                        Func<BrepEdge,bool> onEdge=edge=>{double t;return edge.ClosestPoint(point,out t) && edge.PointAt(t).DistanceTo(point)<=boundaryTolerance;};
                                        // 闭合分量只在各自边界接触时没有穿入面内；相交线进入任一面的内部仍拒绝。
                                        if(!edgesA.Any(onEdge) || !edgesB.Any(onEdge))throw new InvalidOperationException("计量 Brep 存在面内自交；面="+a+","+b+"，交线长度="+curve.GetLength());
                                    }
                                }
                            }
                        }
                    }
                }
                finally{if(overlapMesh!=null)overlapMesh.Dispose();}
            }
        }

        public Curve[] SectionCurves(Mesh proxy,Plane plane,bool forceBrep=false)
        {
            return SectionCurvesCached(proxy,plane,forceBrep,null);
        }

        static bool TryPreciseClosedSection(Brep exact,Plane plane,double tolerance,out Curve[] closed)
        {
            closed=null;
            // 查询精度比工程长度容差更严，保留近接短边及极小真实闭环；拼接、闭合仍使用原工程长度容差。
            double queryTolerance=Math.Min(tolerance,1e-7);
            if(queryTolerance>=tolerance)return false;
            Curve[] precise=null;Point3d[] points;
            try
            {
                if(!Intersection.BrepPlane(exact,plane,queryTolerance,out precise,out points)
                    || precise==null || precise.Length==0)return false;
                var joined=Curve.JoinCurves(precise,tolerance);
                foreach(var curve in joined)if(!curve.IsClosed && curve.PointAtStart.DistanceTo(curve.PointAtEnd)<=tolerance)curve.MakeClosed(tolerance);
                if(joined.Length>0 && joined.All(curve=>curve.IsValid && curve.IsClosed))
                {closed=joined;return true;}
                foreach(var curve in joined)curve.Dispose();
                return false;
            }
            finally {if(precise!=null)foreach(var curve in precise)curve.Dispose();}
        }

        public Curve[] SectionCurvesCached(Mesh proxy,Plane plane,bool forceBrep,MeshIntersectionCache cache)
        {
            // 断面求交、恢复、拼接和闭合共用工程几何容差；数量守恒另按原标准校核。
            double tolerance=Math.Min(Tolerance,MeasurementLengthTolerance);
            Brep exact;
            if(!forceBrep && ExactBooleanMesh(proxy))
            {
                var lines=cache==null ? Intersection.MeshPlane(proxy,plane) : Intersection.MeshPlane(proxy,cache,plane,RhinoMath.ZeroTolerance);
                var segments=(lines??new Polyline[0]).Select(line=>(Curve)new PolylineCurve(line)).ToArray();
                var joined=Curve.JoinCurves(segments,tolerance);
                foreach(var segment in segments)segment.Dispose();
                foreach(var curve in joined)if(!curve.IsClosed && curve.PointAtStart.DistanceTo(curve.PointAtEnd)<=tolerance)curve.MakeClosed(tolerance);
                if(joined.All(curve=>curve.IsClosed))return joined;
                foreach(var curve in joined)curve.Dispose();
            }
            if(Breps.TryGetValue(proxy,out exact))
            {
                Curve[] curves;Point3d[] points;
                if(!Intersection.BrepPlane(exact,plane,tolerance,out curves,out points) || curves==null || curves.Length==0)
                {
                    if(curves!=null)foreach(var curve in curves)curve.Dispose();
                    Curve[] precise;
                    return TryPreciseClosedSection(exact,plane,tolerance,out precise) ? precise : new Curve[0];
                }
                var joined=Curve.JoinCurves(curves,tolerance);
                foreach(var curve in curves)curve.Dispose();
                foreach(var curve in joined)if(!curve.IsClosed && curve.PointAtStart.DistanceTo(curve.PointAtEnd)<=tolerance)curve.MakeClosed(tolerance);
                if(joined.Any(curve=>!curve.IsClosed))
                {
                    // 近接的真实短边可能被原生求交的内部拼接提前吸合；加严查询精度保留原边，不删除残留短线。
                    Curve[] precise;
                    if(TryPreciseClosedSection(exact,plane,tolerance,out precise))
                    {
                        foreach(var curve in joined)curve.Dispose();
                        return precise;
                    }
                    // 原裁剪在近切闭合曲面上可能漏掉弧段；用真实边界交点恢复，按同一断面几何容差验收。
                    Curve[] recovered;
                    if(NativeSectionRecovery.TrySection(exact,plane,tolerance,joined,out recovered))
                    {
                        foreach(var curve in joined)curve.Dispose();
                        return recovered;
                    }
                }
                string sectionDebug=Environment.GetEnvironmentVariable("QX_SECTION_DIAGNOSTICS");
                if(joined.Any(curve=>!curve.IsClosed)&&!String.IsNullOrEmpty(sectionDebug))
                {
                    System.IO.Directory.CreateDirectory(sectionDebug);
                    string saved=System.IO.Path.Combine(sectionDebug,"section-"+DateTime.UtcNow.Ticks+".3dm");
                    using(var file=new Rhino.FileIO.File3dm())
                    {
                        file.Objects.AddBrep(exact,new Rhino.DocObjects.ObjectAttributes{Name="section_source"});
                        foreach(var curve in joined)file.Objects.AddCurve(curve,new Rhino.DocObjects.ObjectAttributes{Name="section_curve"});
                        // 保存完整十进制精度及浮点位，诊断回放不再因解析器差异移动原计算平面。
                        var culture=System.Globalization.CultureInfo.InvariantCulture;
                        file.Strings.SetString("plane_origin",String.Format(culture,"{0:G17},{1:G17},{2:G17}",plane.Origin.X,plane.Origin.Y,plane.Origin.Z));
                        file.Strings.SetString("plane_normal",String.Format(culture,"{0:G17},{1:G17},{2:G17}",plane.Normal.X,plane.Normal.Y,plane.Normal.Z));
                        file.Strings.SetString("plane_origin_bits",String.Join(",",new[]{plane.Origin.X,plane.Origin.Y,plane.Origin.Z}.Select(value=>BitConverter.DoubleToInt64Bits(value).ToString("X16",culture))));
                        file.Strings.SetString("plane_normal_bits",String.Join(",",new[]{plane.Normal.X,plane.Normal.Y,plane.Normal.Z}.Select(value=>BitConverter.DoubleToInt64Bits(value).ToString("X16",culture))));
                        file.Strings.SetString("tolerance",tolerance.ToString("R",System.Globalization.CultureInfo.InvariantCulture));
                        file.Write(saved,8);
                    }
                    Console.WriteLine("SECTION_OPEN saved="+saved+" plane_origin="+plane.Origin+" plane_normal="+plane.Normal
                        +" curves="+joined.Length+" open="+joined.Count(curve=>!curve.IsClosed)
                        +" gaps="+String.Join(",",joined.Where(curve=>!curve.IsClosed).Select(curve=>curve.PointAtStart.DistanceTo(curve.PointAtEnd).ToString("R",System.Globalization.CultureInfo.InvariantCulture))));
                }
                return joined;
            }
            var loops=cache==null ? Intersection.MeshPlane(proxy,plane) : Intersection.MeshPlane(proxy,cache,plane,RhinoMath.ZeroTolerance);
            return loops==null ? new Curve[0] : loops.Select(p=>(Curve)new PolylineCurve(p)).ToArray();
        }

        public IEnumerable<double> SectionBreaks(Mesh proxy,Point3d origin,Vector3d direction)
        {
            Brep exact;
            if(Breps.TryGetValue(proxy,out exact))
            {
                foreach(var vertex in exact.Vertices)yield return Vector3d.Multiply(vertex.Location-origin,direction);
                var bounds=exact.GetBoundingBox(new Plane(origin,direction));yield return bounds.Min.Z;yield return bounds.Max.Z;
            }
            else for(int n=0;n<proxy.Vertices.Count;n++)yield return Vector3d.Multiply(proxy.Vertices.Point3dAt(n)-origin,direction);
        }

        public Curve AxisFromStations(Curve planar,JArray profile,double startStation,double step)
        {
            if(profile.Count<2 || step<=0) throw new ArgumentException("纵断面或采样步长无效");
            double length=planar.GetLength();
            var stations=new SortedSet<double>();
            foreach(var row in profile) stations.Add(Number(row[0],"桩号"));
            if(stations.Min>startStation+Tolerance || stations.Max<startStation+length-Tolerance)
                throw new ArgumentException("纵断面没有覆盖完整平面线路桩号");
            for(double d=0;d<length;d+=step) stations.Add(startStation+d);
            stations.Add(startStation+length);
            var output=new List<Point3d>();
            foreach(double station in stations.Where(s=>s>=startStation && s<=startStation+length))
            {
                double t;
                if(!planar.LengthParameter(station-startStation,out t)) throw new InvalidOperationException("原生平面长度求参失败");
                var xy=planar.PointAt(t); double z=Double.NaN;
                for(int i=0;i<profile.Count-1;i++)
                {
                    double a=(double)profile[i][0], b=(double)profile[i+1][0];
                    if(b<=a) throw new ArgumentException("纵断面桩号必须严格递增");
                    if(station>=a-Tolerance && station<=b+Tolerance)
                    {z=(double)profile[i][1]+((double)profile[i+1][1]-(double)profile[i][1])*(station-a)/(b-a);break;}
                }
                if(Double.IsNaN(z)) throw new ArgumentException("纵断面高程缺失");
                output.Add(new Point3d(xy.X,xy.Y,z));
            }
            return new PolylineCurve(output);
        }
    }
}
