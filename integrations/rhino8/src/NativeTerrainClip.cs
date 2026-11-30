// 只接收原生分割生成的顶点和面片；分片返回方式不代表半空间归属。
using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using Rhino.Geometry;
using Rhino.FileIO;

namespace QxEarthwork.Rhino8
{
    public static class NativeTerrainClip
    {
        public static List<Mesh> KeepPositive(Mesh source,Plane plane,double tolerance)
        {
            if(source==null || source.Faces.Count==0 || !source.IsValid || !plane.IsValid)
                throw new ArgumentException("地形原生裁切的网格或平面无效");
            if(Double.IsNaN(tolerance) || Double.IsInfinity(tolerance) || tolerance<=0)
                throw new ArgumentException("地形原生裁切容差必须为正有限值");
            CheckRepeatedFaces(source,false,0);
            double sideTolerance=Math.Min(tolerance,1e-7);
            double minimum=Double.MaxValue,maximum=Double.MinValue;
            foreach(int vertex in source.Faces.SelectMany(FaceVertices).Distinct())
            {
                double distance=plane.DistanceTo(source.Vertices.Point3dAt(vertex));
                minimum=Math.Min(minimum,distance);maximum=Math.Max(maximum,distance);
            }
            if(minimum>=-sideTolerance)return new List<Mesh>{source.DuplicateMesh()};
            if(maximum<=sideTolerance)return new List<Mesh>();

            double originalArea=Area(source);
            double areaTolerance=Math.Max(1e-9,originalArea*1e-10);
            var errors=new List<string>();
            for(int attempt=0;attempt<4;attempt++)
            {
                Mesh[] split=null;var kept=new List<Mesh>();
                try
                {
                    if(attempt==0)split=source.Split(plane);
                    else if(attempt==1)split=source.Split(new Plane(plane.Origin,-plane.Normal));
                    else if(attempt==2)
                    {
                        // 有限原生平面网覆盖源网全部顶点，用另一原生求交入口重试相同切面。
                        double extent=Enumerable.Range(0,source.Vertices.Count).Max(n=>source.Vertices.Point3dAt(n).DistanceTo(plane.Origin))*2+1;
                        using(var cutter=Mesh.CreateFromPlane(plane,new Interval(-extent,extent),new Interval(-extent,extent),1,1))
                        using(var log=new TextLog())split=source.Split(new[]{cutter},sideTolerance,false,log,CancellationToken.None,null);
                    }
                    else split=SplitInScaledFrame(source,plane,sideTolerance);
                    if(split==null || split.Length==0 || split.Any(part=>part==null || part.Faces.Count==0))
                        throw new InvalidOperationException("原生分割未返回完整面片");
                    double splitArea=split.Sum(part=>Area(part));
                    if(Math.Abs(splitArea-originalArea)>areaTolerance)
                        throw new InvalidOperationException("原生分割前后表面积不守恒："+originalArea.ToString("G17")+"/"+splitArea.ToString("G17"));
                    double rejectedArea=0,discardedArea=0,repeatedArea=0;
                    foreach(var part in split)
                    {
                        repeatedArea+=CheckRepeatedFaces(part,true,areaTolerance);
                        if(repeatedArea>areaTolerance)throw new InvalidOperationException("原生分割重复面面积超出舍入面积界限");
                        var remove=new List<int>();var negative=part.DuplicateMesh();var negativeRemove=new List<int>();
                        try
                        {
                            for(int faceIndex=0;faceIndex<part.Faces.Count;faceIndex++)
                            {
                                var face=part.Faces[faceIndex];double faceArea;
                                if(IsRoundoffFace(part,face,out faceArea))
                                {
                                    remove.Add(faceIndex);negativeRemove.Add(faceIndex);discardedArea+=faceArea;continue;
                                }
                                double min=Double.MaxValue,max=Double.MinValue;
                                foreach(int vertex in FaceVertices(face))
                                {
                                    double distance=plane.DistanceTo(part.Vertices.Point3dAt(vertex));
                                    min=Math.Min(min,distance);max=Math.Max(max,distance);
                                }
                                if(min<-sideTolerance && max>sideTolerance)
                                    throw new InvalidOperationException("原生分割仍有非退化面片跨越切面");
                                if(min>=-sideTolerance)negativeRemove.Add(faceIndex);
                                else remove.Add(faceIndex);
                            }
                            negative.Faces.DeleteFaces(negativeRemove);negative.Compact();
                            if(negative.Faces.Count>0)rejectedArea+=Area(negative);
                        }
                        finally {negative.Dispose();}
                        var positive=part.DuplicateMesh();positive.Faces.DeleteFaces(remove);positive.Compact();
                        if(positive.Faces.Count==0){positive.Dispose();continue;}
                        if(!positive.IsValid){positive.Dispose();throw new InvalidOperationException("原生裁切保留面片无效");}
                        kept.Add(positive);
                    }
                    // 同时核对保留侧和舍弃侧，防止原生分片遗漏或筛选误删真实面积。
                    double classifiedArea=kept.Sum(part=>Area(part))+rejectedArea+discardedArea+repeatedArea;
                    if(Math.Abs(classifiedArea-originalArea)>areaTolerance || discardedArea>areaTolerance)
                        throw new InvalidOperationException("地形裁切分类后表面积不守恒");
                    if(kept.Count==0)throw new InvalidOperationException("跨越切面的地形未返回正侧区域");
                    var result=kept;kept=null;return result;
                }
                catch(InvalidOperationException error){errors.Add("方法"+attempt+"："+error.Message);}
                finally
                {
                    if(split!=null)foreach(var part in split)if(part!=null)part.Dispose();
                    if(kept!=null)foreach(var part in kept)part.Dispose();
                }
            }
            throw new InvalidOperationException("Rhino 原生地形裁切校核失败；"+String.Join("；",errors));
        }

        static Tuple<long,long,long> CoordinateBits(Point3d point)
        {
            return Tuple.Create(BitConverter.DoubleToInt64Bits(point.X),BitConverter.DoubleToInt64Bits(point.Y),
                BitConverter.DoubleToInt64Bits(point.Z));
        }

        static Mesh[] SplitInScaledFrame(Mesh source,Plane plane,double sideTolerance)
        {
            // 保留原三个入口；只有它们全部未通过原守卫时，才在临时等价坐标中重新原生求交。
            // 放大近邻切点使内核不把不同原面的真实切点混用；返回后仍按原坐标和原误差界限核验。
            const double scale=1000;
            var center=source.GetBoundingBox(true).Center;
            uint sourceCrc=source.DataCRC(0);Mesh[] parts=null;
            using(var temporary=source.DuplicateMesh())
            {
                var translate=Transform.Translation(-center.X,-center.Y,-center.Z);
                var enlarge=Transform.Scale(Point3d.Origin,scale);var cutter=plane;
                temporary.Transform(translate);cutter.Transform(translate);
                temporary.Transform(enlarge);cutter.Transform(enlarge);
                var originals=new Dictionary<Tuple<long,long,long>,Point3d>();
                for(int n=0;n<temporary.Vertices.Count;n++)
                {
                    var key=CoordinateBits(temporary.Vertices.Point3dAt(n));var point=source.Vertices.Point3dAt(n);Point3d existing;
                    if(originals.TryGetValue(key,out existing) && !CoordinateBits(existing).Equals(CoordinateBits(point)))
                        throw new InvalidOperationException("临时原生裁切坐标使不同原顶点重合");
                    originals[key]=point;
                }
                try
                {
                    parts=temporary.Split(cutter);
                    if(parts==null || parts.Length==0 || parts.Any(part=>part==null || part.Faces.Count==0))
                        throw new InvalidOperationException("临时原生分割未返回完整面片");
                    foreach(var part in parts)
                    {
                        var exactMatches=new Dictionary<int,Point3d>();
                        for(int n=0;n<part.Vertices.Count;n++)
                        {
                            Point3d point;
                            if(originals.TryGetValue(CoordinateBits(part.Vertices.Point3dAt(n)),out point))exactMatches[n]=point;
                        }
                        part.Transform(Transform.Scale(Point3d.Origin,1/scale));
                        part.Transform(Transform.Translation(center.X,center.Y,center.Z));
                        // 仅临时输出与临时原顶点 XYZ bits 完全相同时恢复原 DP 点，绝不按距离吸附。
                        foreach(var pair in exactMatches)part.Vertices.SetVertex(pair.Key,pair.Value);
                    }
                    var returned=new HashSet<Tuple<long,long,long>>(parts.SelectMany(part=>part.Faces.SelectMany(FaceVertices)
                        .Select(n=>CoordinateBits(part.Vertices.Point3dAt(n)))));
                    foreach(int n in source.Faces.SelectMany(FaceVertices).Distinct())
                        if(!returned.Contains(CoordinateBits(source.Vertices.Point3dAt(n))))
                            throw new InvalidOperationException("临时原生分割没有保留全部原顶点");
                    CheckSourceFaceSupport(source,parts,Math.Min(1e-8,sideTolerance));
                    if(source.DataCRC(0)!=sourceCrc)throw new InvalidOperationException("临时原生裁切改变原地形");
                    var result=parts;parts=null;return result;
                }
                finally{if(parts!=null)foreach(var part in parts)if(part!=null)part.Dispose();}
            }
        }

        static void CheckSourceFaceSupport(Mesh source,IEnumerable<Mesh> parts,double precision)
        {
            var points=Enumerable.Range(0,source.Vertices.Count).Select(source.Vertices.Point3dAt).ToArray();
            var faces=source.Faces.ToArray();
            using(var index=new RTree())
            {
                for(int n=0;n<faces.Length;n++)
                {
                    if(faces[n].IsQuad)throw new InvalidOperationException("原三角地形面片不是三角面");
                    var bounds=new BoundingBox(FaceVertices(faces[n]).Select(v=>points[v]));bounds.Inflate(precision);
                    if(!index.Insert(bounds,n))throw new InvalidOperationException("原三角面支撑索引失败");
                }
                foreach(var part in parts)foreach(var face in part.Faces)
                {
                    var triangle=FaceVertices(face).Select(part.Vertices.Point3dAt).ToArray();
                    var query=new BoundingBox(triangle);query.Inflate(precision);var candidates=new List<int>();
                    index.Search(query,(sender,args)=>candidates.Add(args.Id));bool supported=false;
                    foreach(int candidate in candidates)
                    {
                        var original=faces[candidate];var a=points[original.A];var b=points[original.B];var c=points[original.C];
                        var normal=Vector3d.CrossProduct(b-a,c-a);if(!normal.Unitize())continue;
                        var edges=new[]{Tuple.Create(a,b),Tuple.Create(b,c),Tuple.Create(c,a)};
                        bool contained=true;
                        foreach(var point in triangle)
                        {
                            if(Math.Abs(Vector3d.Multiply(point-a,normal))>precision){contained=false;break;}
                            foreach(var edge in edges)
                            {
                                var inward=Vector3d.CrossProduct(normal,edge.Item2-edge.Item1);
                                if(!inward.Unitize() || Vector3d.Multiply(point-edge.Item1,inward)<-precision){contained=false;break;}
                            }
                            if(!contained)break;
                        }
                        if(contained){supported=true;break;}
                    }
                    if(!supported)throw new InvalidOperationException("临时原生分割面片不在同一原三角面内");
                }
            }
        }

        static IEnumerable<int> FaceVertices(MeshFace face)
        {
            yield return face.A;yield return face.B;yield return face.C;if(face.IsQuad)yield return face.D;
        }

        static double CheckRepeatedFaces(Mesh mesh,bool remove,double maximumArea)
        {
            var exactPoints=new Dictionary<Tuple<double,double,double>,int>();var mapped=new int[mesh.Vertices.Count];
            for(int n=0;n<mapped.Length;n++)
            {
                var p=mesh.Vertices.Point3dAt(n);var key=Tuple.Create(p.X,p.Y,p.Z);int id;
                if(!exactPoints.TryGetValue(key,out id)){id=exactPoints.Count;exactPoints.Add(key,id);}mapped[n]=id;
            }
            var seen=new Dictionary<string,string>();var duplicates=new List<int>();double area=0;
            for(int n=0;n<mesh.Faces.Count;n++)
            {
                var vertices=FaceVertices(mesh.Faces[n]).Select(v=>mapped[v]).ToArray();
                string key=String.Join(":",vertices.OrderBy(v=>v));int start=Array.IndexOf(vertices,vertices.Min());
                string direction=String.Join(":",Enumerable.Range(0,vertices.Length).Select(i=>vertices[(start+i)%vertices.Length]));string previous;
                if(!seen.TryGetValue(key,out previous)){seen.Add(key,direction);continue;}
                if(!remove)throw new InvalidOperationException("输入地形包含重复面片");
                if(previous!=direction)throw new InvalidOperationException("原生分割生成反向重合面片");
                double repeated;IsRoundoffFace(mesh,mesh.Faces[n],out repeated);area+=repeated;duplicates.Add(n);
            }
            // 只去掉同一原生输出中XYZ完全一致、绕向相同的重复副本，保留真实小三角形的唯一面。
            // 重复副本仍计入前后面积守恒；超过现有面积误差界限则拒绝，不借去重掩盖真实几何错误。
            if(area>maximumArea)throw new InvalidOperationException("原生分割重复面面积超出舍入面积界限");
            if(duplicates.Count>0){mesh.Faces.DeleteFaces(duplicates);mesh.Compact();}
            return area;
        }

        static bool IsRoundoffFace(Mesh mesh,MeshFace face,out double area)
        {
            var points=FaceVertices(face).Select(n=>mesh.Vertices.Point3dAt(n)).ToArray();
            area=Vector3d.CrossProduct(points[1]-points[0],points[2]-points[0]).Length*0.5;
            if(points.Length==4)area+=Vector3d.CrossProduct(points[2]-points[0],points[3]-points[0]).Length*0.5;
            double scale=0;
            for(int a=0;a<points.Length;a++)for(int b=a+1;b<points.Length;b++)scale=Math.Max(scale,(points[a]-points[b]).SquareLength);
            // 按机器舍入误差识别共线零面积片，不用用户毫米容差删掉真实小面片。
            return area<=32*2.2204460492503131e-16*scale;
        }

        static double Area(Mesh mesh)
        {
            using(var mass=AreaMassProperties.Compute(mesh))
            {
                if(mass==null || Double.IsNaN(mass.Area) || Double.IsInfinity(mass.Area) || mass.Area<0)
                    throw new InvalidOperationException("原生地形表面积量算失败");
                return mass.Area;
            }
        }
    }
}
