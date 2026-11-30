// Grasshopper 电池仅构造和预览原生几何；正式全线计算由桥接后台完成。
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using Grasshopper.Kernel;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Rhino;
using Rhino.FileIO;
using Rhino.Geometry;
using QxEarthwork.Rhino8;

namespace QxEarthwork.Grasshopper
{
    internal static class GeometryInputs
    {
        internal static readonly string[] Roles = { "domain", "excavation", "target", "permanent", "measured" };
        internal static readonly string[] VolumeKeys = { "cut_volume", "backfill_volume", "embankment_volume", "fill_volume" };

        internal static void Finite(double value, string name)
        {
            if (Double.IsNaN(value) || Double.IsInfinity(value)) throw new ArgumentException(name + "必须为有限值");
        }

        internal static Polyline Polyline(Curve curve, string name, bool closed)
        {
            Polyline line;
            if (curve == null || !curve.IsValid || !curve.TryGetPolyline(out line) || line.Count < (closed ? 4 : 2))
                throw new ArgumentException(name + "必须为有效多段线；请显式离散其他曲线后输入，电池不猜测折点");
            if (line.Any(p => !p.IsValid)) throw new ArgumentException(name + "含无效坐标");
            if (closed && !line.IsClosed) throw new ArgumentException(name + "必须明确闭合");
            return line;
        }

        internal static JObject ReadJson(string path)
        {
            if (String.IsNullOrWhiteSpace(path)) throw new ArgumentException("文件路径不能为空");
            return JObject.Parse(File.ReadAllText(Path.GetFullPath(path), Encoding.UTF8));
        }

        internal static string ResolvePath(GH_Component component, string path, string name)
        {
            if (String.IsNullOrWhiteSpace(path)) throw new ArgumentException(name + "不能为空");
            if (Path.IsPathRooted(path))
            {
                string root = Path.GetPathRoot(path);
                if (root == "\\" || root == "/" || root.EndsWith(":", StringComparison.Ordinal))
                    throw new ArgumentException(name + "必须使用完整绝对路径，或相对于已保存 GH 定义目录的路径");
                return Path.GetFullPath(path);
            }
            var document = component.OnPingDocument();
            if (document == null || String.IsNullOrWhiteSpace(document.FilePath))
                throw new ArgumentException(name + "为相对路径；请先保存 GH 定义，或改用完整绝对路径");
            return Path.GetFullPath(Path.Combine(Path.GetDirectoryName(document.FilePath), path));
        }

        internal static string Root(GH_Component component, string requested, string inputPath)
        {
            return String.IsNullOrWhiteSpace(requested) ? Path.GetDirectoryName(inputPath) : ResolvePath(component, requested, "资源根目录");
        }

        internal static void Units(JObject snapshot)
        {
            var reference = snapshot["coordinate_reference"] as JObject;
            if (reference == null || reference["units"] == null || reference["units"].Type != JTokenType.String || (string)reference["units"] != "m")
                throw new ArgumentException("UNSUPPORTED_UNITS：冻结快照必须明确使用米制 units='m'");
        }

        internal static double Tolerance(JObject snapshot)
        {
            var settings = snapshot["settings"] as JObject;
            if (settings == null) throw new ArgumentException("冻结快照缺少 settings");
            return NativeGeometry.Number(settings["linear_tolerance"] ?? settings["tolerance_m"] ?? settings["tolerance"] ?? new JValue(0.001), "几何容差");
        }

        internal static void Resources(JObject asset, string root)
        {
            var alignment = asset["alignment"] as JObject;
            if (alignment == null) return;
            if (alignment["native_curve_path"] != null)
                CalculationEngine.SafeResource(RequiredRoot(root), (string)alignment["native_curve_path"]);
            var pipes = alignment["native_pipe_curves"] as JArray;
            if (pipes != null) foreach (var item in pipes)
                CalculationEngine.SafeResource(RequiredRoot(root), (string)item["path"]);
        }

        internal static string RequiredRoot(string root)
        {
            if (String.IsNullOrWhiteSpace(root)) throw new ArgumentException("外部几何资源需要明确提供资源根目录");
            return Path.GetFullPath(root);
        }

        internal static JArray Sections(JObject asset)
        {
            var sections = asset["geometry_sections"] as JArray;
            if (sections == null || sections.Count < 2) throw new ArgumentException("建筑物缺少至少两个冻结施工断面");
            foreach (var item in sections)
            {
                var section = item as JObject;
                if (section == null) throw new ArgumentException("施工断面必须为对象");
                if ((string)section["coordinate_mode"] != "offset_absolute_elevation")
                    throw new ArgumentException("施工断面必须使用 offset_absolute_elevation 偏距及绝对高程格式");
                foreach (var role in Roles)
                    if (!(section[role] is JArray)) throw new ArgumentException("施工断面缺少区域数组：" + role);
            }
            return sections;
        }

        internal static List<GeometryBase> Exact(NativeGeometry geometry, IEnumerable<Mesh> proxies, Transform toWorld, bool mustBeBrep)
        {
            var result = new List<GeometryBase>();
            foreach (var proxy in proxies)
            {
                // MeasurementGeometry 在同一内核实例中提取并复制实际计量体，不能跨电池传递代理网格。
                var exact = geometry.MeasurementGeometry(proxy);
                if (mustBeBrep && !(exact is Brep)) { exact.Dispose(); throw new InvalidOperationException("原生管外包缺少精确 Brep，拒绝以显示网格代替"); }
                exact.Transform(toWorld);
                result.Add(exact);
            }
            return result;
        }
    }

    public sealed class TerrainComponent : GH_Component
    {
        public TerrainComponent() : base("约束地形", "约束TIN", "筛除明显高程错误，按测量点分布自动限定原生约束三角网范围；可指定闭合平面范围。所有坐标和容差均为米。", "渠系挖填", "01 输入") { }
        public override Guid ComponentGuid { get { return new Guid("6d7bb8a9-3baa-4281-b597-09f0a8f76801"); } }
        protected override System.Drawing.Bitmap Icon { get { return null; } }
        protected override void RegisterInputParams(GH_InputParamManager p)
        {
            p.AddPointParameter("高程点", "P", "米制实测三维点；也可仅由有高程约束线提供源点", GH_ParamAccess.list);
            p.AddCurveParameter("约束折线", "E", "保留完整 XYZ 的等高线或断裂线，仅接收多段线", GH_ParamAccess.list);
            p.AddCurveParameter("外边界", "B", "可选闭合平面范围，只采用XY位置；未指定时按测量点分布自动裁剪", GH_ParamAccess.item);
            p.AddCurveParameter("孔洞", "H", "可选闭合平面孔洞，只采用XY位置；有孔洞时必须指定外边界", GH_ParamAccess.list);
            p.AddNumberParameter("容差", "T", "原生建模容差，单位米", GH_ParamAccess.item, 0.001);
            for (int i = 0; i < 4; i++) p[i].Optional = true;
        }
        protected override void RegisterOutputParams(GH_OutputParamManager p)
        {
            p.AddMeshParameter("地形", "M", "保留源点高程的原生约束三角网", GH_ParamAccess.item);
            p.AddTextParameter("地形JSON", "J", "可冻结为主程序地形资源的 vertices/faces", GH_ParamAccess.item);
            p.AddTextParameter("状态", "S", "建网范围及源数据校验结果", GH_ParamAccess.item);
        }
        protected override void SolveInstance(IGH_DataAccess da)
        {
            try
            {
                var points = new List<Point3d>(); var constraints = new List<Curve>(); var holeCurves = new List<Curve>();
                Curve boundaryCurve = null; double tolerance = 0.001;
                da.GetDataList(0, points); da.GetDataList(1, constraints); da.GetData(2, ref boundaryCurve); da.GetDataList(3, holeCurves); da.GetData(4, ref tolerance);
                if (points.Any(p => !p.IsValid)) throw new ArgumentException("高程点含无效坐标");
                var edges = constraints.Select(c => (IList<Point3d>)GeometryInputs.Polyline(c, "约束折线", false).ToList()).ToList();
                var boundary = boundaryCurve == null ? null : GeometryInputs.Polyline(boundaryCurve, "外边界", true);
                var holes = holeCurves.Select(c => GeometryInputs.Polyline(c, "孔洞", true)).ToList();
                foreach (var edge in edges) points.AddRange(edge);
                var cleaned = NativeTerrainQuality.Clean(points, edges);
                var geometry = new NativeGeometry(tolerance);
                var mesh = geometry.BuildTerrain(cleaned.Points, cleaned.Constraints, boundary, holes, true, 4.0);
                da.SetData(0, mesh); da.SetData(1, geometry.MeshJson(mesh).ToString(Formatting.None));
                da.SetData(2, "米制原生约束TIN；源高程和有效域内约束保留校验通过；剔除异常点 " + cleaned.Report["removed_point_count"]
                    + "、异常等高线 " + cleaned.Report["removed_contour_count"] + "；移除外围跨接面 " + geometry.LastTerrainBoundaryReport["removed_face_count"]
                    + "；顶点 " + mesh.Vertices.Count + "，三角面 " + mesh.Faces.Count);
            }
            catch (Exception error) { AddRuntimeMessage(GH_RuntimeMessageLevel.Error, error.Message); }
        }
    }

    public sealed class AxisComponent : GH_Component
    {
        public AxisComponent() : base("桩号高程轴线", "三维轴线", "按平面原生弧长和桩号高程折线生成三维采样轴线。纵断面逐段线性插值，输出为多段线，不是解析竖曲线。", "渠系挖填", "01 输入") { }
        public override Guid ComponentGuid { get { return new Guid("6d7bb8a9-3baa-4281-b597-09f0a8f76802"); } }
        protected override System.Drawing.Bitmap Icon { get { return null; } }
        protected override void RegisterInputParams(GH_InputParamManager p)
        {
            p.AddCurveParameter("平面线", "P", "有效开放水平曲线，米制；桩距按原生曲线长度定位", GH_ParamAccess.item);
            p.AddCurveParameter("纵断面", "Z", "XY 平面多段线：X 为绝对桩号，Y 为绝对高程；X 必须严格递增", GH_ParamAccess.item);
            p.AddNumberParameter("起点桩号", "K", "平面曲线起点的绝对桩号", GH_ParamAccess.item, 0.0);
            p.AddNumberParameter("采样间距", "D", "最大等桩距采样间距，米；保留纵断面原折点", GH_ParamAccess.item, 5.0);
            p.AddNumberParameter("容差", "T", "米制建模容差", GH_ParamAccess.item, 0.001);
        }
        protected override void RegisterOutputParams(GH_OutputParamManager p)
        {
            p.AddCurveParameter("空间轴线", "A", "三维采样多段线，纵坡逐段线性，非解析竖曲线", GH_ParamAccess.item);
            p.AddTextParameter("状态", "S", "轴线表达及精度边界", GH_ParamAccess.item);
        }
        protected override void SolveInstance(IGH_DataAccess da)
        {
            try
            {
                Curve plan = null, profileCurve = null; double start = 0, spacing = 5, tolerance = 0.001;
                if (!da.GetData(0, ref plan) || !da.GetData(1, ref profileCurve)) return;
                da.GetData(2, ref start); da.GetData(3, ref spacing); da.GetData(4, ref tolerance);
                var geometry = new NativeGeometry(tolerance);
                GeometryInputs.Finite(start, "起点桩号"); GeometryInputs.Finite(spacing, "采样间距");
                if (plan == null || !plan.IsValid || plan.IsClosed) throw new ArgumentException("平面线必须为有效开放曲线");
                var bounds = plan.GetBoundingBox(true);
                if (bounds.Max.Z - bounds.Min.Z > tolerance) throw new ArgumentException("平面线含竖向变化；请明确提供水平平面曲线");
                double length = plan.GetLength();
                if (length <= tolerance || spacing <= 0 || length / spacing > 100000) throw new ArgumentException("采样间距必须为正，线路须具有有效长度，等距采样数量不得超过十万");
                var line = GeometryInputs.Polyline(profileCurve, "桩号高程纵断面", false);
                if (line.Any(p => Math.Abs(p.Z) > tolerance)) throw new ArgumentException("桩号高程纵断面须位于 XY 平面，X=桩号、Y=高程");
                var profile = new JArray(); double previous = Double.NegativeInfinity;
                foreach (var point in line)
                {
                    if (point.X <= previous) throw new ArgumentException("纵断面桩号必须严格递增");
                    previous = point.X; profile.Add(new JArray(point.X, point.Y));
                }
                var axis = geometry.AxisFromStations(plan, profile, start, spacing);
                da.SetData(0, axis);
                da.SetData(1, "米制三维采样多段线；平面按原生弧长定位，纵断面逐段线性插值；非解析竖曲线，工程计量仍以冻结轴线及主程序验证为准");
            }
            catch (Exception error) { AddRuntimeMessage(GH_RuntimeMessageLevel.Error, error.Message); }
        }
    }

    public sealed class SnapshotComponent : GH_Component
    {
        public SnapshotComponent() : base("读取冻结快照", "冻结输入", "读取主程序冻结快照，核对米制与资源路径，输出地形、单个资产 JSON 和五类施工断面；不会执行正式挖填计算。", "渠系挖填", "02 联动") { }
        public override Guid ComponentGuid { get { return new Guid("6d7bb8a9-3baa-4281-b597-09f0a8f76803"); } }
        protected override System.Drawing.Bitmap Icon { get { return null; } }
        protected override void RegisterInputParams(GH_InputParamManager p)
        {
            p.AddTextParameter("快照路径", "F", "主程序生成的冻结 JSON 文件；相对路径以已保存 GH 定义所在目录为基准", GH_ParamAccess.item);
            p.AddTextParameter("资源根目录", "R", "可选会话资源根目录；留空使用快照所在目录，相对路径以 GH 定义目录为基准", GH_ParamAccess.item); p[1].Optional = true;
        }
        protected override void RegisterOutputParams(GH_OutputParamManager p)
        {
            p.AddTextParameter("快照JSON", "J", "经过米制和资源路径验证的冻结快照", GH_ParamAccess.item);
            p.AddMeshParameter("地形", "M", "快照中的真实地形三角网", GH_ParamAccess.item);
            p.AddTextParameter("资产JSON", "A", "按快照顺序输出启用资产，逐项接入施工实体电池", GH_ParamAccess.list);
            foreach (var role in GeometryInputs.Roles) p.AddCurveParameter(role + "断面", role, "冻结施工断面的真实空间曲线，米制", GH_ParamAccess.list);
            p.AddTextParameter("状态", "S", "冻结输入身份及预览状态", GH_ParamAccess.item);
        }
        protected override void SolveInstance(IGH_DataAccess da)
        {
            try
            {
                string path = null, requestedRoot = null;
                if (!da.GetData(0, ref path)) return; da.GetData(1, ref requestedRoot);
                path = GeometryInputs.ResolvePath(this, path, "快照路径");
                string root = GeometryInputs.Root(this, requestedRoot, path); var snapshot = GeometryInputs.ReadJson(path);
                if ((string)snapshot["schema_version"] != "1.0") throw new ArgumentException("不支持的冻结快照版本");
                GeometryInputs.Units(snapshot); var geometry = new NativeGeometry(GeometryInputs.Tolerance(snapshot));
                var terrain = snapshot["terrain"] as JObject;
                if (terrain == null) throw new ArgumentException("冻结快照缺少地形");
                if (terrain["vertices"] == null) terrain = GeometryInputs.ReadJson(CalculationEngine.SafeResource(root, (string)terrain["mesh_path"]));
                var mesh = geometry.ReadMesh(terrain); var assets = snapshot["assets"] as JArray;
                if (assets == null) throw new ArgumentException("冻结快照缺少资产列表");
                var json = new List<string>(); var curves = GeometryInputs.Roles.Select(role => new List<Curve>()).ToArray();
                foreach (JObject asset in assets)
                {
                    if ((bool?)asset["enabled"] == false) continue;
                    GeometryInputs.Resources(asset, root); var sections = GeometryInputs.Sections(asset);
                    json.Add(asset.ToString(Formatting.None));
                    foreach (JObject section in sections)
                        for (int i = 0; i < GeometryInputs.Roles.Length; i++)
                            foreach (var ring in (JArray)section[GeometryInputs.Roles[i]]) curves[i].Add(geometry.SectionCurve(section, ring));
                }
                da.SetData(0, snapshot.ToString(Formatting.None)); da.SetData(1, mesh); da.SetDataList(2, json);
                for (int i = 0; i < curves.Length; i++) da.SetDataList(i + 3, curves[i]);
                da.SetData(8, "米制冻结输入；启用资产 " + json.Count + "；input_hash=" + (string)snapshot["input_hash"] + "；仅预览输入，未进行全线挖填计算");
            }
            catch (Exception error) { AddRuntimeMessage(GH_RuntimeMessageLevel.Error, error.Message); }
        }
    }

    public sealed class ConstructionComponent : GH_Component
    {
        public ConstructionComponent() : base("施工原生实体", "施工体", "从单个冻结资产生成 domain/excavation/target/permanent/measured 原生计量实体供预览；管线输出精确 Brep。正式全线量算由桥接后台完成。", "渠系挖填", "03 几何") { }
        public override Guid ComponentGuid { get { return new Guid("6d7bb8a9-3baa-4281-b597-09f0a8f76804"); } }
        protected override System.Drawing.Bitmap Icon { get { return null; } }
        protected override void RegisterInputParams(GH_InputParamManager p)
        {
            p.AddTextParameter("资产JSON", "A", "冻结快照中的单个启用资产对象", GH_ParamAccess.item);
            p.AddTextParameter("资源根目录", "R", "原生轴线外部资源所在会话根目录；纯断面构造可留空，相对路径以已保存 GH 定义目录为基准", GH_ParamAccess.item); p[1].Optional = true;
            p.AddNumberParameter("容差", "T", "米制几何容差，应与冻结快照一致", GH_ParamAccess.item, 0.001);
        }
        protected override void RegisterOutputParams(GH_OutputParamManager p)
        {
            foreach (var role in GeometryInputs.Roles) p.AddGeometryParameter(role, role, "从同一原生内核提取并复制的实际计量几何，非显示代理网格", GH_ParamAccess.list);
            p.AddTextParameter("状态", "S", "构造身份及量算边界", GH_ParamAccess.item);
        }
        protected override void SolveInstance(IGH_DataAccess da)
        {
            try
            {
                string json = null, root = null; double tolerance = 0.001;
                if (!da.GetData(0, ref json)) return; da.GetData(1, ref root); da.GetData(2, ref tolerance);
                if (!String.IsNullOrWhiteSpace(root)) root = GeometryInputs.ResolvePath(this, root, "资源根目录");
                var asset = JObject.Parse(json); GeometryInputs.Resources(asset, root);
                if ((bool?)asset["enabled"] == false) throw new ArgumentException("资产已停用，不能生成当前施工预览");
                var sections = GeometryInputs.Sections(asset); var geometry = new NativeGeometry(tolerance);
                var anchor = NativeGeometry.Point(sections[0]["origin"]);
                var toLocal = Transform.Translation(-anchor.X, -anchor.Y, -anchor.Z); var toWorld = Transform.Translation(anchor.X, anchor.Y, anchor.Z);
                // 大地坐标下先平移到局部再构造，与正式内核保持同样的高精度路径。
                foreach (JObject section in sections)
                {
                    var point = NativeGeometry.Point(section["origin"]); point.Transform(toLocal); section["origin"] = NativeGeometry.PointJson(point);
                    foreach (var role in GeometryInputs.Roles)
                        foreach (JArray ring in (JArray)section[role]) foreach (JArray p in ring) p[1] = NativeGeometry.Number(p[1], "高程") - anchor.Z;
                }
                foreach (JArray rail in (JArray)(asset["pipe_axes"] ?? new JArray()))
                    for (int i = 0; i < rail.Count; i++) { var point = NativeGeometry.Point(rail[i]); point.Transform(toLocal); rail[i] = NativeGeometry.PointJson(point); }
                var construction = asset["construction"] as JObject;
                string mode = (string)(asset["permanent_mode"] ?? (construction == null ? null : construction["permanent_mode"]));
                if (mode != "native_pipe" && mode != "loft_sections") throw new ArgumentException("未知永久占位构造模式：" + mode);
                var outputs = new List<GeometryBase>[GeometryInputs.Roles.Length];
                for (int i = 0; i < GeometryInputs.Roles.Length; i++)
                {
                    bool pipe = GeometryInputs.Roles[i] == "permanent" && mode == "native_pipe";
                    var proxies = pipe ? geometry.PipeSolids(asset, root, toLocal) : geometry.LoftRegions(sections, GeometryInputs.Roles[i]);
                    outputs[i] = GeometryInputs.Exact(geometry, proxies, toWorld, pipe);
                }
                for (int i = 0; i < outputs.Length; i++) da.SetDataList(i, outputs[i]);
                da.SetData(5, "资产 " + (string)asset["asset_id"] + "；原生施工计量几何预览；target 仅为冻结构造体，恢复原地面及全线扣重仍由正式后台计算完成");
            }
            catch (Exception error) { AddRuntimeMessage(GH_RuntimeMessageLevel.Error, error.Message); }
        }
    }

    public sealed class ResultComponent : GH_Component
    {
        static readonly System.Drawing.Color[] PreviewColors = {
            System.Drawing.Color.FromArgb(145, 145, 145), System.Drawing.Color.FromArgb(65, 125, 210),
            System.Drawing.Color.FromArgb(220, 100, 70), System.Drawing.Color.FromArgb(235, 185, 50), System.Drawing.Color.FromArgb(70, 165, 100)
        };
        public ResultComponent() : base("读取挖填成果", "挖填成果", "核验成果模型 SHA256、米制、几何与断面校验后读取原生 3DM。仅输入成果文件不能证明其对应当前项目；连接当前 input_hash 可核对输入身份。", "渠系挖填", "04 成果") { }
        public override Guid ComponentGuid { get { return new Guid("6d7bb8a9-3baa-4281-b597-09f0a8f76805"); } }
        protected override System.Drawing.Bitmap Icon { get { return null; } }
        public override void DrawViewportMeshes(IGH_PreviewArgs args)
        {
            if (Hidden || Locked || Phase != GH_SolutionPhase.Computed) return;
            // 只绘制本次解算的输出，不调用基类预览，避免默认绿色与角色色叠绘。
            for (int i = 0; i < PreviewColors.Length; i++)
            {
                var parameter = Params.Output[i] as IGH_PreviewObject;
                if (parameter != null && parameter.Hidden) continue;
                using (var material = new Rhino.Display.DisplayMaterial(PreviewColors[i]))
                {
                    var previewArgs = new GH_PreviewMeshArgs(args.Viewport, args.Display, material, args.MeshingParameters);
                    foreach (var item in Params.Output[i].VolatileData.AllData(true))
                    { var preview = item as IGH_PreviewData; if (preview != null) preview.DrawViewportMeshes(previewArgs); }
                }
            }
        }
        public override void DrawViewportWires(IGH_PreviewArgs args)
        {
            if (Hidden || Locked || Phase != GH_SolutionPhase.Computed) return;
            for (int i = 0; i < PreviewColors.Length; i++)
            {
                var parameter = Params.Output[i] as IGH_PreviewObject;
                if (parameter != null && parameter.Hidden) continue;
                var previewArgs = new GH_PreviewWireArgs(args.Viewport, args.Display, PreviewColors[i], args.DefaultCurveThickness);
                foreach (var item in Params.Output[i].VolatileData.AllData(true))
                { var preview = item as IGH_PreviewData; if (preview != null) preview.DrawViewportWires(previewArgs); }
            }
        }
        protected override void RegisterInputParams(GH_InputParamManager p)
        {
            p.AddTextParameter("成果路径", "F", "主程序发布成果对应的 result JSON 文件；相对路径以已保存 GH 定义目录为基准", GH_ParamAccess.item);
            p.AddTextParameter("资源根目录", "R", "可选会话根目录；留空使用成果 JSON 所在目录，相对路径以 GH 定义目录为基准", GH_ParamAccess.item); p[1].Optional = true;
            p.AddTextParameter("当前输入指纹", "H", "可选当前主程序 input_hash；不一致时拒绝输出，留空明确标为未核对当前输入", GH_ParamAccess.item); p[2].Optional = true;
        }
        protected override void RegisterOutputParams(GH_OutputParamManager p)
        {
            foreach (var role in new[] { "terrain", "structure", "cut", "backfill", "embankment" })
                p.AddGeometryParameter(role, role, "已保存成果 3DM 中的原始原生几何副本", GH_ParamAccess.list);
            p.AddNumberParameter("挖方量", "挖方", "立方米", GH_ParamAccess.item);
            p.AddNumberParameter("回填量", "回填", "立方米", GH_ParamAccess.item);
            p.AddNumberParameter("填筑量", "填筑", "立方米", GH_ParamAccess.item);
            p.AddNumberParameter("总填方量", "总填方", "回填与填筑合计，立方米", GH_ParamAccess.item);
            p.AddTextParameter("量表", "表", "公共单元工程量 TSV 文本，单位立方米", GH_ParamAccess.item);
            p.AddTextParameter("状态", "S", "成果身份、输入匹配及正式发布状态边界", GH_ParamAccess.item);
        }
        protected override void SolveInstance(IGH_DataAccess da)
        {
            try
            {
                string path = null, requestedRoot = null, current = null;
                if (!da.GetData(0, ref path) || String.IsNullOrWhiteSpace(path)) return;
                da.GetData(1, ref requestedRoot); da.GetData(2, ref current);
                path = GeometryInputs.ResolvePath(this, path, "成果路径");
                var result = GeometryInputs.ReadJson(path); string root = GeometryInputs.Root(this, requestedRoot, path);
                if ((string)result["units"] != "m") throw new ArgumentException("成果必须明确为米制 units='m'");
                if (String.IsNullOrWhiteSpace((string)result["result_id"]) || String.IsNullOrWhiteSpace((string)result["input_hash"])) throw new ArgumentException("成果身份缺失");
                var validation = result["validation"] as JObject;
                foreach (var key in new[] { "closed_solids", "nonnegative_volumes", "topology_valid", "section_check_passed", "overlap_resolved" })
                    if (validation == null || (bool?)validation[key] != true) throw new ArgumentException("成果校验未通过：" + key);
                bool compared = !String.IsNullOrWhiteSpace(current);
                if (compared && !String.Equals(current.Trim(), (string)result["input_hash"], StringComparison.Ordinal))
                    throw new ArgumentException("成果 input_hash 与当前输入不一致；拒绝把旧成果作为当前成果");
                string modelPath = CalculationEngine.SafeResource(root, (string)result["model_path"]);
                string digest = CalculationEngine.HashFile(modelPath);
                if (!String.Equals(digest, (string)result["model_sha256"], StringComparison.OrdinalIgnoreCase)
                    || !String.Equals(digest, (string)result["geometry_hash"], StringComparison.OrdinalIgnoreCase))
                    throw new ArgumentException("成果 3DM 的 SHA256 或 geometry_hash 不一致");
                var rows = result["rows"] as JArray; var totals = result["totals"] as JObject;
                if (rows == null || totals == null) throw new ArgumentException("成果缺少工程量明细或汇总");
                var values = new double[4]; var sums = new double[4];
                var table = new StringBuilder("建筑物\t单元\t起点桩号\t终点桩号\t挖方(m3)\t回填(m3)\t填筑(m3)\t总填方(m3)");
                foreach (JObject row in rows)
                {
                    if ((string)row["validation_status"] != "PASS") throw new ArgumentException("工程量单元未通过验证");
                    table.AppendLine(); table.Append((string)row["asset_id"]).Append('\t').Append((string)row["segment_id"]);
                    table.Append('\t').Append(NativeGeometry.Number(row["station_start"], "起点桩号").ToString("G17", CultureInfo.InvariantCulture));
                    table.Append('\t').Append(NativeGeometry.Number(row["station_end"], "终点桩号").ToString("G17", CultureInfo.InvariantCulture));
                    for (int i = 0; i < 4; i++)
                    {
                        double volume = NativeGeometry.Number(row[GeometryInputs.VolumeKeys[i]], "单元工程量");
                        if (volume < 0) throw new ArgumentException("单元工程量不得为负");
                        sums[i] += volume; table.Append('\t').Append(volume.ToString("G17", CultureInfo.InvariantCulture));
                    }
                }
                for (int i = 0; i < 4; i++)
                {
                    values[i] = NativeGeometry.Number(totals[GeometryInputs.VolumeKeys[i]], "汇总工程量");
                    if (values[i] < 0 || Math.Abs(values[i] - sums[i]) > Math.Max(1e-6, Math.Abs(values[i]) * 1e-9))
                        throw new ArgumentException("工程量汇总与明细不一致");
                }
                if (Math.Abs(values[3] - values[1] - values[2]) > Math.Max(1e-6, values[3] * 1e-9)) throw new ArgumentException("总填方与回填、填筑合计不一致");
                var names = new[] { "terrain", "structure", "cut", "backfill", "embankment" };
                var outputs = names.Select(n => new List<GeometryBase>()).ToArray();
                using (var model = File3dm.Read(modelPath))
                {
                    if (model == null || model.Settings.ModelUnitSystem != UnitSystem.Meters) throw new ArgumentException("成果模型不可读取或非米制");
                    foreach (var item in model.Objects)
                    {
                        int index = Array.IndexOf(names, item.Attributes.GetUserString("qx_role"));
                        if (index < 0) continue;
                        if (item.Geometry == null || !item.Geometry.IsValid) throw new ArgumentException("成果模型含无效几何");
                        if (index > 0)
                        {
                            var brep = item.Geometry as Brep; var mesh = item.Geometry as Mesh;
                            if ((brep == null || !brep.IsSolid) && (mesh == null || !mesh.IsClosed)) throw new ArgumentException("成果计量对象并非闭合实体");
                        }
                        if (item.Attributes.GetUserString("qx_input_hash") != (string)result["input_hash"] || item.Attributes.GetUserString("qx_result_id") != (string)result["result_id"])
                            throw new ArgumentException("成果对象的输入或结果身份不一致");
                        outputs[index].Add(item.Geometry.Duplicate());
                    }
                }
                if (outputs[0].Count == 0) throw new ArgumentException("成果模型缺少地形对象");
                for (int i = 0; i < outputs.Length; i++) da.SetDataList(i, outputs[i]);
                for (int i = 0; i < values.Length; i++) da.SetData(i + 5, values[i]);
                da.SetData(9, table.ToString());
                string status = "已存成果 " + (string)result["result_id"] + "；米制、模型指纹、校验及量表一致；";
                status += compared ? "当前输入指纹一致；正式发布状态仍以主程序为准" : "未核对当前输入，不能认定为当前有效成果；正式发布状态以主程序为准";
                if ((bool?)result["test_only"] == true) status += "；测试成果";
                da.SetData(10, status);
            }
            catch (Exception error) { AddRuntimeMessage(GH_RuntimeMessageLevel.Error, error.Message); }
        }
    }
}
