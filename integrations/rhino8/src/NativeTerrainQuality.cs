// 直接 Rhino 选择入口的局部高程筛查；原对象和通过来源的 XYZ 保持不变。
using System;
using System.Collections.Generic;
using System.Linq;
using Rhino.Geometry;
using Newtonsoft.Json.Linq;

namespace QxEarthwork.Rhino8
{
    public sealed class NativeTerrainQuality
    {
        public readonly List<Point3d> Points=new List<Point3d>();
        public readonly List<IList<Point3d>> Constraints=new List<IList<Point3d>>();
        public readonly JObject Report=new JObject();
        const int Neighbors=64,FitIterations=6;
        const double Spacing=5,ScatterSpacing=5,MaxDistance=200,AbsoluteError=20;
        sealed class Reference {public Point3d Point;public int Source;}
        sealed class Scatter {public Point3d Point;public int OriginalIndex;}
        sealed class Evidence {public bool Evaluated,Wrong;public double Residual,Threshold,Nearest;public int Sources;}

        // points 含 contours 的全部顶点，与 BuildSelectedTerrain 原有输入语义一致。
        // 按出现次数识别线顶点，保留额外的同坐标散点，避免整线删除后顶点仍留在 points。
        public static NativeTerrainQuality Clean(IList<Point3d> points,IList<IList<Point3d>> contours)
        {
            if(points==null || contours==null)throw new ArgumentNullException("地形点及来源线不能为空");
            var result=new NativeTerrainQuality();var occurrences=new Dictionary<Point3d,int>();
            foreach(var line in contours)
            {
                if(line==null || line.Count<2 || line.Any(p=>!p.IsValid))throw new ArgumentException("地形来源线的三维坐标无效");
                foreach(var point in line){int n;occurrences.TryGetValue(point,out n);occurrences[point]=n+1;}
            }
            var scattered=new List<Scatter>();
            for(int n=0;n<points.Count;n++)
            {
                var point=points[n];if(!point.IsValid)throw new ArgumentException("地形点含非有限坐标");int count;
                if(occurrences.TryGetValue(point,out count) && count>0){occurrences[point]=count-1;continue;}
                scattered.Add(new Scatter{Point=point,OriginalIndex=n});
            }
            if(occurrences.Values.Any(n=>n!=0))throw new ArgumentException("完整地形点集合缺少来源线顶点");
            var references=new List<Reference>();
            // 只均衡诊断参考密度；所有原点仍是待检目标，输出不按网格抽稀。
            var scatterCells=new Dictionary<Point2d,int>();double effectiveSpacing=ScatterSpacing;int referenceTarget=Math.Min(Neighbors,scattered.Count);bool checkedUnique=false;
            while(true)
            {
                scatterCells.Clear();
                for(int n=0;n<scattered.Count;n++)
                {
                    var point=scattered[n].Point;var cell=new Point2d(Math.Floor(point.X/effectiveSpacing),Math.Floor(point.Y/effectiveSpacing));int old;
                    if(!scatterCells.TryGetValue(cell,out old) || CellCenterDistance(point,cell,effectiveSpacing)<CellCenterDistance(scattered[old].Point,cell,effectiveSpacing))scatterCells[cell]=n;
                }
                if(scatterCells.Count>=referenceTarget)break;
                if(!checkedUnique)
                {
                    var unique=new HashSet<Point2d>();foreach(var item in scattered){unique.Add(new Point2d(item.Point.X,item.Point.Y));if(unique.Count>=referenceTarget)break;}
                    referenceTarget=Math.Min(referenceTarget,unique.Count);checkedUnique=true;if(scatterCells.Count>=referenceTarget)break;
                }
                effectiveSpacing/=2;
            }
            foreach(int n in scatterCells.Values.OrderBy(n=>n))references.Add(new Reference{Point=scattered[n].Point,Source=n});
            for(int n=0;n<contours.Count;n++)foreach(int index in Sample(contours[n],0))
                references.Add(new Reference{Point=contours[n][index],Source=scattered.Count+n});
            var tree=new Tree(references);var scratch=new Scratch();var removed=new JArray();
            int removedPoints=0,removedContours=0,removedVertices=0,unsupported=0,probes=0;
            for(int n=0;n<scattered.Count;n++)
            {
                var item=scattered[n];var evidence=Evaluate(tree,references,item.Point,n,scratch);probes++;
                if(evidence.Wrong)
                {
                    removedPoints++;removedVertices++;
                    removed.Add(new JObject(new JProperty("kind","point"),new JProperty("point_index",item.OriginalIndex),
                        new JProperty("vertex_count",1),new JProperty("original_xyz",PointJson(item.Point)),new JProperty("diagnostic",Diagnostic(new[]{evidence},1))));
                }
                else{result.Points.Add(item.Point);if(!evidence.Evaluated)unsupported++;}
            }
            for(int n=0;n<contours.Count;n++)
            {
                var line=contours[n];var samples=Sample(line,16);var checks=new List<Evidence>();
                foreach(int index in samples)checks.Add(Evaluate(tree,references,line[index],scattered.Count+n,scratch));
                probes+=checks.Count;int checkedCount=checks.Count(e=>e.Evaluated),bad=checks.Count(e=>e.Wrong),minimum=Math.Min(3,checks.Count);
                bool enough=checkedCount>=minimum && checkedCount>=.8*checks.Count;
                bool reject=enough && bad>=minimum && bad>=.8*checkedCount
                    && Math.Max(checks.Count(e=>e.Wrong && e.Residual>0),checks.Count(e=>e.Wrong && e.Residual<0))>=.8*bad;
                if(reject)
                {
                    removedContours++;removedVertices+=line.Count;
                    removed.Add(new JObject(new JProperty("kind","polyline"),new JProperty("contour_index",n),new JProperty("vertex_count",line.Count),
                        new JProperty("first_xyz",PointJson(line[0])),new JProperty("last_xyz",PointJson(line[line.Count-1])),
                        new JProperty("diagnostic",Diagnostic(checks,checks.Count))));
                }
                else{result.Constraints.Add(line);result.Points.AddRange(line);if(!enough)unsupported++;}
            }
            result.Report["schema_version"]="1.0";
            result.Report["rule"]="INDEPENDENT_LOCAL_ROBUST_PLANE; XY_CELL_BALANCED_SCATTER_REFERENCE; WHOLE_CONTOUR; RETAIN_UNSUPPORTED; NO_OUTPUT_DECIMATION";
            result.Report["absolute_error_m"]=AbsoluteError;result.Report["max_neighbor_distance_m"]=MaxDistance;
            result.Report["scatter_reference_spacing_m"]=ScatterSpacing;result.Report["reference_spacing_m"]=Spacing;
            result.Report["neighbor_count"]=Neighbors;
            result.Report["robust_fit_iterations"]=FitIterations;
            result.Report["scatter_reference_spacing_m_effective"]=effectiveSpacing;result.Report["scatter_input_point_count"]=scattered.Count;
            result.Report["scatter_reference_point_count"]=scatterCells.Count;
            result.Report["scatter_reference_rule"]="original_point_nearest_cell_center; halve_spacing_until_minimum_reference_count";
            result.Report["input_point_count"]=points.Count;result.Report["input_contour_count"]=contours.Count;
            result.Report["removed_point_count"]=removedPoints;result.Report["removed_contour_count"]=removedContours;
            result.Report["removed_vertex_count"]=removedVertices;result.Report["output_point_count"]=result.Points.Count;
            result.Report["output_contour_count"]=result.Constraints.Count;result.Report["removed_entities"]=removed;
            result.Report["retained_insufficient_evidence_count"]=unsupported;
            result.Report["diagnostic_reference_point_count"]=references.Count;result.Report["diagnostic_probe_count"]=probes;
            result.Report["source_unchanged"]=true;return result;
        }
        static JArray PointJson(Point3d point){return new JArray(point.X,point.Y,point.Z);}
        static double CellCenterDistance(Point3d point,Point2d cell,double spacing){double x=point.X-(cell.X+.5)*spacing,y=point.Y-(cell.Y+.5)*spacing;return x*x+y*y;}
        static JObject Diagnostic(IEnumerable<Evidence> checks,int count)
        {
            var values=checks.ToArray();var bad=values.Where(e=>e.Wrong).ToArray();
            return new JObject(new JProperty("probe_count",count),new JProperty("evaluated_probe_count",values.Count(e=>e.Evaluated)),
                new JProperty("outlier_probe_count",bad.Length),new JProperty("median_elevation_error_m",Median(bad.Select(e=>e.Residual).ToArray())),
                new JProperty("median_error_threshold_m",Median(bad.Select(e=>e.Threshold).ToArray())),
                new JProperty("minimum_independent_sources",bad.Min(e=>e.Sources)),new JProperty("maximum_nearest_reference_distance_m",bad.Max(e=>e.Nearest)));
        }
        static List<int> Sample(IList<Point3d> points,int maximum)
        {
            if(points.Count<=2)return Enumerable.Range(0,points.Count).ToList();
            var lengths=new double[points.Count];for(int n=1;n<points.Count;n++)lengths[n]=lengths[n-1]+Distance(points[n],points[n-1]);
            double length=lengths[lengths.Length-1];if(length<=1e-9)return new List<int>{0,points.Count-1};
            int count=(int)Math.Min(points.Count,Math.Max(2,Math.Ceiling(length/Spacing)+1));if(maximum>0)count=Math.Min(count,maximum);
            var result=new List<int>();int index=0;
            for(int n=0;n<count;n++){double target=length*n/(count-1);while(index<points.Count-1 && lengths[index]<target)index++;if(result.Count==0 || result[result.Count-1]!=index)result.Add(index);}
            return result;
        }
        static double Distance(Point3d a,Point3d b){double x=a.X-b.X,y=a.Y-b.Y;return Math.Sqrt(x*x+y*y);}
        static double Median(double[] values){if(values.Length==0)return 0;Array.Sort(values);int m=values.Length/2;return values.Length%2==0 ? (values[m-1]+values[m])/2 : values[m];}

        sealed class Scratch
        {
            public readonly int[] Indices=new int[Neighbors];public readonly double[] Distances=new double[Neighbors];
            public readonly double[] X=new double[Neighbors],Y=new double[Neighbors],Z=new double[Neighbors],Base=new double[Neighbors],Weights=new double[Neighbors],Residuals=new double[Neighbors];
            public readonly double[] MedianBuffer=new double[Neighbors];public readonly double[,] Matrix=new double[3,4];
            public int Count;public double Bound;
        }
        static Evidence Evaluate(Tree tree,IList<Reference> references,Point3d target,int source,Scratch scratch)
        {
            scratch.Count=0;scratch.Bound=MaxDistance*MaxDistance;tree.Query(target,source,scratch);int count=scratch.Count;
            var result=new Evidence();if(count<8)return result;
            var multiplicity=new Dictionary<int,int>();double minX=Double.PositiveInfinity,minY=minX,maxX=Double.NegativeInfinity,maxY=maxX,scale=1,nearest=Double.PositiveInfinity;
            for(int n=0;n<count;n++){var item=references[scratch.Indices[n]];int copies;multiplicity.TryGetValue(item.Source,out copies);multiplicity[item.Source]=copies+1;
                double x=item.Point.X-target.X,y=item.Point.Y-target.Y;minX=Math.Min(minX,x);minY=Math.Min(minY,y);maxX=Math.Max(maxX,x);maxY=Math.Max(maxY,y);
                double d=Math.Sqrt(scratch.Distances[n]);scale=Math.Max(scale,d);nearest=Math.Min(nearest,d);scratch.Z[n]=item.Point.Z;scratch.MedianBuffer[n]=item.Point.Z;}
            if(multiplicity.Count<4 || minX>1e-6 || minY>1e-6 || maxX< -1e-6 || maxY< -1e-6)return result;
            double center=MedianPart(scratch.MedianBuffer,count);
            for(int n=0;n<count;n++){var item=references[scratch.Indices[n]];scratch.X[n]=(item.Point.X-target.X)/scale;scratch.Y[n]=(item.Point.Y-target.Y)/scale;
                scratch.Z[n]-=center;scratch.Base[n]=scratch.Weights[n]=1.0/multiplicity[item.Source];}
            double a=0,b=0,c=0,mad=0;
            for(int iteration=0;iteration<FitIterations;iteration++)
            {
                if(!Fit(scratch,count,out a,out b,out c))return result;
                for(int n=0;n<count;n++)scratch.MedianBuffer[n]=scratch.Residuals[n]=scratch.Z[n]-a*scratch.X[n]-b*scratch.Y[n]-c;
                double median=MedianPart(scratch.MedianBuffer,count);
                for(int n=0;n<count;n++)scratch.MedianBuffer[n]=Math.Abs(scratch.Residuals[n]-median);
                mad=MedianPart(scratch.MedianBuffer,count);double cutoff=Math.Max(1,3*1.4826*mad);
                for(int n=0;n<count;n++)scratch.Weights[n]=scratch.Base[n]*Math.Min(1,cutoff/Math.Max(1e-12,Math.Abs(scratch.Residuals[n])));
            }
            int inliers=0;double limit=Math.Max(2,3*1.4826*mad);for(int n=0;n<count;n++)if(Math.Abs(scratch.Residuals[n])<=limit)inliers++;
            if(inliers<8)return result;
            result.Evaluated=true;result.Residual=target.Z-(center+c);result.Threshold=Math.Max(AbsoluteError,8*1.4826*mad);
            result.Sources=multiplicity.Count;result.Nearest=nearest;result.Wrong=Math.Abs(result.Residual)>result.Threshold;return result;
        }
        static double MedianPart(double[] values,int count){Array.Sort(values,0,count);int m=count/2;return count%2==0 ? (values[m-1]+values[m])/2 : values[m];}
        static bool Fit(Scratch data,int count,out double a,out double b,out double c)
        {
            a=b=c=0;var matrix=data.Matrix;Array.Clear(matrix,0,matrix.Length);
            for(int n=0;n<count;n++)
            {
                double x=data.X[n],y=data.Y[n],z=data.Z[n],w=data.Weights[n];
                matrix[0,0]+=w*x*x;matrix[0,1]+=w*x*y;matrix[0,2]+=w*x;matrix[0,3]+=w*x*z;
                matrix[1,1]+=w*y*y;matrix[1,2]+=w*y;matrix[1,3]+=w*y*z;matrix[2,2]+=w;matrix[2,3]+=w*z;
            }
            matrix[1,0]=matrix[0,1];matrix[2,0]=matrix[0,2];matrix[2,1]=matrix[1,2];
            // 局部两维支持不足时保留原输入，不把沿单线的推测当作删除证据。
            double determinant=matrix[0,0]*(matrix[1,1]*matrix[2,2]-matrix[1,2]*matrix[2,1])-matrix[0,1]*(matrix[1,0]*matrix[2,2]-matrix[1,2]*matrix[2,0])+matrix[0,2]*(matrix[1,0]*matrix[2,1]-matrix[1,1]*matrix[2,0]);
            double trace=matrix[0,0]+matrix[1,1]+matrix[2,2];if(determinant<=1e-8*trace*trace*trace)return false;
            for(int col=0;col<3;col++)
            {
                int pivot=col;for(int row=col+1;row<3;row++)if(Math.Abs(matrix[row,col])>Math.Abs(matrix[pivot,col]))pivot=row;
                if(Math.Abs(matrix[pivot,col])<1e-9)return false;
                if(pivot!=col)for(int j=col;j<4;j++){double value=matrix[col,j];matrix[col,j]=matrix[pivot,j];matrix[pivot,j]=value;}
                double diagonal=matrix[col,col];for(int j=col;j<4;j++)matrix[col,j]/=diagonal;
                for(int row=0;row<3;row++)if(row!=col){double factor=matrix[row,col];for(int j=col;j<4;j++)matrix[row,j]-=factor*matrix[col,j];}
            }
            a=matrix[0,3];b=matrix[1,3];c=matrix[2,3];return true;
        }
        // 索引采用平衡二维 KDTree；点数增加只增长线性存储，不扫描整图作邻域查询。
        sealed class Tree
        {
            readonly IList<Reference> Items;readonly int[] Order;
            public Tree(IList<Reference> items){Items=items;Order=Enumerable.Range(0,items.Count).ToArray();Build(0,Order.Length,0);}
            double Coordinate(int n,int axis){return axis==0 ? Items[Order[n]].Point.X : Items[Order[n]].Point.Y;}
            void Build(int start,int end,int depth)
            {
                if(end-start<=1)return;int middle=(start+end)/2,axis=depth%2,left=start,right=end-1;
                while(left<right)
                {
                    double pivot=Coordinate((left+right)/2,axis);int i=left,j=right;
                    while(i<=j){while(Coordinate(i,axis)<pivot)i++;while(Coordinate(j,axis)>pivot)j--;if(i<=j){int v=Order[i];Order[i]=Order[j];Order[j]=v;i++;j--;}}
                    if(middle<=j)right=j;else if(middle>=i)left=i;else break;
                }
                Build(start,middle,depth+1);Build(middle+1,end,depth+1);
            }
            public void Query(Point3d point,int source,Scratch scratch){Query(0,Order.Length,0,point,source,scratch);}
            void Query(int start,int end,int depth,Point3d target,int source,Scratch data)
            {
                if(start>=end)return;int middle=(start+end)/2,id=Order[middle];var item=Items[id];double dx=item.Point.X-target.X,dy=item.Point.Y-target.Y,distance=dx*dx+dy*dy;
                if(item.Source!=source && distance>1e-12 && distance<=data.Bound)Add(id,distance,data);
                double delta=depth%2==0 ? dx : dy;
                if(delta>0){Query(start,middle,depth+1,target,source,data);if(delta*delta<=data.Bound)Query(middle+1,end,depth+1,target,source,data);}
                else{Query(middle+1,end,depth+1,target,source,data);if(delta*delta<=data.Bound)Query(start,middle,depth+1,target,source,data);}
            }
            static void Add(int id,double distance,Scratch data)
            {
                int slot;if(data.Count<Neighbors){slot=data.Count++;data.Indices[slot]=id;data.Distances[slot]=distance;
                    while(slot>0){int parent=(slot-1)/2;if(data.Distances[parent]>=data.Distances[slot])break;Swap(parent,slot,data);slot=parent;}}
                else{data.Indices[0]=id;data.Distances[0]=distance;slot=0;while(true){int child=slot*2+1;if(child>=data.Count)break;if(child+1<data.Count && data.Distances[child+1]>data.Distances[child])child++;
                    if(data.Distances[slot]>=data.Distances[child])break;Swap(slot,child,data);slot=child;}}
                if(data.Count==Neighbors)data.Bound=data.Distances[0];
            }
            static void Swap(int a,int b,Scratch data){int id=data.Indices[a];data.Indices[a]=data.Indices[b];data.Indices[b]=id;double distance=data.Distances[a];data.Distances[a]=data.Distances[b];data.Distances[b]=distance;}
        }
    }
}
