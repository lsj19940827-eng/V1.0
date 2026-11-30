// Rhino 工作台只持有文档身份和界面内容；会话、几何与计算均交给内置执行器管理。
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Windows.Forms;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Rhino;
using Rhino.Commands;
using Rhino.Input;
using Rhino.PlugIns;

namespace QxEarthwork.Rhino8
{
    public sealed class WorkbenchPanel : Form
    {
        static readonly Dictionary<uint,WorkbenchPanel> Panels=new Dictionary<uint,WorkbenchPanel>();
        static bool resolverInstalled;
        static bool initializingEngine;
        static bool documentEventsInstalled,openingDocument;
        static string resumeDiscovery,resumeProject;
        static uint resumeSerial,pendingDocument;
        readonly uint documentSerial;
        Type loadedType;
        readonly Timer refreshTimer=new Timer();
        readonly Label statusLabel=new Label();
        readonly Label resultLabel=new Label();
        readonly ComboBox assetPicker=new ComboBox();
        readonly ComboBox stagePicker=new ComboBox();
        readonly NumericUpDown stationInput=new NumericUpDown();
        readonly DataGridView quantities=new DataGridView();
        readonly List<Button> connectedButtons=new List<Button>();
        readonly List<Button> assetButtons=new List<Button>();
        readonly List<Button> allButtons=new List<Button>();
        Button cancelButton;
        bool performingAction;

        sealed class AssetChoice
        {
            public string Id,Title;
            public decimal Station;
            public override string ToString(){return Title;}
        }

        sealed class StageChoice
        {
            public string Role,Title;
            public StageChoice(string role,string title){Role=role;Title=title;}
            public override string ToString(){return Title;}
        }

        sealed class RhinoWindowOwner : IWin32Window
        {
            public IntPtr Handle {get{return RhinoApp.MainWindowHandle();}}
        }

        public static WorkbenchPanel OpenPanel(RhinoDoc document)
        {return OpenPanel(document,true);}

        internal static WorkbenchPanel OpenPanel(RhinoDoc document,bool autoConnect)
        {
            if(document==null)throw new InvalidOperationException("请先打开 Rhino 模型文档");
            WorkbenchPanel panel;
            uint serial=document.RuntimeSerialNumber;
            bool created=false;
            if(!Panels.TryGetValue(serial,out panel) || panel.IsDisposed)
            {
                panel=new WorkbenchPanel(serial);Panels[serial]=panel;created=true;
                panel.FormClosed+=delegate {Panels.Remove(serial);};
            }
            if(!panel.Visible)
            {
                panel.PositionOnRhinoScreen();panel.Show(new RhinoWindowOwner());
            }
            if(panel.WindowState==FormWindowState.Minimized)panel.WindowState=FormWindowState.Normal;
            panel.Activate();
            if(created && autoConnect)
            {
                try{panel.ConnectFromIndex();}
                catch(Exception error){panel.statusLabel.Text=ActualError(error).Message;}
            }
            return panel;
        }

        public WorkbenchPanel(uint serial)
        {
            documentSerial=serial;
            Text="渠系挖填工作台";Name="QxEarthworkWorkbench";
            Font=new Font("Microsoft YaHei UI",9F);
            AutoScaleMode=AutoScaleMode.Dpi;
            Size=new Size(940,660);MinimumSize=new Size(780,520);
            StartPosition=FormStartPosition.CenterParent;
            ShowInTaskbar=false;
            BuildInterface();
            refreshTimer.Interval=1000;
            refreshTimer.Tick+=delegate {RefreshStatus();};
            Shown+=delegate {RefreshStatus();refreshTimer.Start();};
            RhinoDoc.CloseDocument+=DocumentClosed;
        }

        void PositionOnRhinoScreen()
        {
            Rectangle area=Screen.FromHandle(RhinoApp.MainWindowHandle()).WorkingArea;
            // 无模式窗口不能依赖父窗口的隐含居中规则，明确落到 Rhino 所在屏幕的可用区域。
            StartPosition=FormStartPosition.Manual;
            MinimumSize=new Size(Math.Min(MinimumSize.Width,area.Width),Math.Min(MinimumSize.Height,area.Height));
            Size=new Size(Math.Min(Width,area.Width),Math.Min(Height,area.Height));
            Location=new Point(Math.Max(area.Left,area.Left+(area.Width-Width)/2),
                Math.Max(area.Top,area.Top+(area.Height-Height)/2));
        }

        void DocumentClosed(object sender,DocumentEventArgs arguments)
        {
            if(arguments.Document.RuntimeSerialNumber==documentSerial && !IsDisposed)Close();
        }

        protected override void Dispose(bool disposing)
        {
            if(disposing)
            {
                RhinoDoc.CloseDocument-=DocumentClosed;
                refreshTimer.Stop();refreshTimer.Dispose();
            }
            base.Dispose(disposing);
        }

        void BuildInterface()
        {
            var root=new TableLayoutPanel {Dock=DockStyle.Fill,ColumnCount=1,RowCount=8,Padding=new Padding(12)};
            for(int row=0;row<7;row++)root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.RowStyles.Add(new RowStyle(SizeType.Percent,100));
            Controls.Add(root);
            var title=new Label {Text="渠系挖填方量",AutoSize=true,Font=new Font(Font.FontFamily,14F,FontStyle.Bold),Margin=new Padding(0,0,0,5)};
            root.Controls.Add(title,0,0);
            var connectionBar=NewBar();
            connectionBar.Controls.Add(NewButton("连接主程序",delegate {ConnectFromIndex();},false,false));
            connectionBar.Controls.Add(NewButton("断开",delegate {StopDocumentResume();InvokeEngine("Disconnect",documentSerial);},true,false));
            connectionBar.Controls.Add(NewButton("选地形",delegate {SendAction("terrain",new JObject());},true,false,true));
            connectionBar.Controls.Add(NewButton("计算",delegate {SendAction("calculate",new JObject());},true,false));
            cancelButton=NewButton("取消",delegate {SendAction("cancel",new JObject());},true,false);
            connectionBar.Controls.Add(cancelButton);root.Controls.Add(connectionBar,0,1);
            statusLabel.AutoSize=true;statusLabel.MaximumSize=new Size(880,0);statusLabel.Margin=new Padding(0,5,0,7);
            statusLabel.Text="尚未连接主程序。";root.Controls.Add(statusLabel,0,2);
            var assetBar=new TableLayoutPanel {Dock=DockStyle.Top,AutoSize=true,ColumnCount=2,Margin=new Padding(0,2,0,2)};
            assetBar.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));assetBar.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));
            assetBar.Controls.Add(new Label {Text="建筑物",AutoSize=true,Anchor=AnchorStyles.Left,Margin=new Padding(0,0,10,0)},0,0);
            assetPicker.DropDownStyle=ComboBoxStyle.DropDownList;assetPicker.Dock=DockStyle.Fill;assetPicker.DropDownWidth=850;
            assetPicker.SelectedIndexChanged+=delegate {
                var choice=assetPicker.SelectedItem as AssetChoice;
                if(choice!=null)stationInput.Value=Math.Max(stationInput.Minimum,Math.Min(stationInput.Maximum,choice.Station));
            };
            assetBar.Controls.Add(assetPicker,1,0);root.Controls.Add(assetBar,0,3);
            var operations=NewBar();
            operations.Controls.Add(NewButton("绑定选中段轴线",delegate {SendAction("axis",AssetPayload());},true,true,true));
            operations.Controls.Add(NewButton("定位",delegate {SendAction("select",AssetPayload());},true,true));
            operations.Controls.Add(new Label {Text="剖切桩号（米）",AutoSize=true,Margin=new Padding(15,9,4,0)});
            stationInput.DecimalPlaces=3;stationInput.Minimum=-1000000000;stationInput.Maximum=1000000000;
            stationInput.Width=115;stationInput.Margin=new Padding(0,4,6,0);
            operations.Controls.Add(stationInput);
            operations.Controls.Add(NewButton("桩号剖切",delegate {
                var payload=AssetPayload();payload["station"]=(double)stationInput.Value;SendAction("section",payload);
            },true,true));
            root.Controls.Add(operations,0,4);
            var stages=NewBar();
            stages.Controls.Add(new Label {Text="显示阶段",AutoSize=true,Margin=new Padding(0,8,8,0)});
            stagePicker.DropDownStyle=ComboBoxStyle.DropDownList;stagePicker.Width=150;stagePicker.Margin=new Padding(0,3,8,0);
            stagePicker.Items.AddRange(new object[]{new StageChoice("all","全部"),new StageChoice("terrain","原地形"),
                new StageChoice("structure","结构"),new StageChoice("cut","开挖"),new StageChoice("backfill","回填"),new StageChoice("embankment","填筑")});
            stagePicker.SelectedIndex=0;stages.Controls.Add(stagePicker);
            stages.Controls.Add(NewButton("显示阶段",delegate {
                var choice=(StageChoice)stagePicker.SelectedItem;
                SendAction("show_stage",new JObject(new JProperty("role",choice.Role)));
            },true,false));root.Controls.Add(stages,0,5);
            resultLabel.AutoSize=true;resultLabel.Text="暂无工程量成果。";resultLabel.Margin=new Padding(0,8,0,8);
            root.Controls.Add(resultLabel,0,6);
            quantities.Dock=DockStyle.Fill;quantities.ReadOnly=true;quantities.AllowUserToAddRows=false;
            quantities.AllowUserToDeleteRows=false;quantities.RowHeadersVisible=false;quantities.MultiSelect=false;
            quantities.SelectionMode=DataGridViewSelectionMode.FullRowSelect;
            quantities.AutoSizeColumnsMode=DataGridViewAutoSizeColumnsMode.Fill;
            quantities.BackgroundColor=SystemColors.Window;quantities.BorderStyle=BorderStyle.FixedSingle;
            quantities.ColumnHeadersHeightSizeMode=DataGridViewColumnHeadersHeightSizeMode.AutoSize;
            string[] columns={"名称","桩号范围\n（米）","挖方\n（m³）","回填\n（m³）","填筑\n（m³）","总填方\n（m³）"};
            for(int index=0;index<columns.Length;index++)
            {
                int added=quantities.Columns.Add("quantity_"+index,columns[index]);
                quantities.Columns[added].SortMode=DataGridViewColumnSortMode.NotSortable;
                quantities.Columns[added].FillWeight=index<2 ? 150 : 100;
                quantities.Columns[added].MinimumWidth=index<2 ? 100 : 80;
                if(index>=2)quantities.Columns[added].DefaultCellStyle.Alignment=DataGridViewContentAlignment.MiddleRight;
            }
            root.Controls.Add(quantities,0,7);
            foreach(var button in connectedButtons)button.Enabled=false;
        }

        static FlowLayoutPanel NewBar()
        {return new FlowLayoutPanel {Dock=DockStyle.Top,AutoSize=true,WrapContents=true,Margin=new Padding(0),Padding=new Padding(0)};}

        Button NewButton(string title,System.Action action,bool connected,bool asset,bool pick=false)
        {
            var button=new Button {Text=title,AutoSize=true,MinimumSize=new Size(82,32),Margin=new Padding(0,2,7,3)};
            allButtons.Add(button);
            if(connected)connectedButtons.Add(button);
            if(asset)assetButtons.Add(button);
            button.Click+=delegate {Perform(action,pick);};return button;
        }

        void Perform(System.Action action,bool focusViewport)
        {
            if(performingAction || initializingEngine)return;
            Exception failure=null;performingAction=true;refreshTimer.Stop();
            try
            {
                var document=Document();
                if(RhinoDoc.ActiveDoc==null || RhinoDoc.ActiveDoc.RuntimeSerialNumber!=documentSerial)
                    throw new InvalidOperationException("请先切换到本工作台所属的 Rhino 文档");
                action();
                // 选择请求由桥接异步执行，提交后把焦点交还视图，不马上隐藏又重显窗口。
                if(focusViewport)RhinoApp.SetFocusToMainWindow(document);
            }
            catch(Exception error){failure=ActualError(error);}
            finally
            {
                performingAction=false;
                if(!IsDisposed)
                {
                    RefreshStatus();refreshTimer.Start();
                }
            }
            if(failure!=null && !IsDisposed)MessageBox.Show(this,failure.Message,"渠系挖填",MessageBoxButtons.OK,MessageBoxIcon.Warning);
        }

        RhinoDoc Document()
        {
            var document=RhinoDoc.FromRuntimeSerialNumber(documentSerial);
            if(document==null)throw new InvalidOperationException("本工作台对应的 Rhino 文档已关闭");
            return document;
        }

        public void Connect(string discovery)
        {
            if(String.IsNullOrWhiteSpace(discovery))throw new ArgumentException("发现文件路径不能为空");
            string path=Path.GetFullPath(discovery.Trim().Trim('"'));
            if(!File.Exists(path))throw new FileNotFoundException("找不到主程序连接文件，请先在主程序启动 Rhino 联动。",path);
            EnsureEngine();ReleaseLegacyClient();
            var document=Document();
            InvokeEngine("Connect",path,document);
            RememberDocumentConnection(path,document);
            RefreshStatus();
        }

        static void RememberDocumentConnection(string discovery,RhinoDoc document)
        {
            // 只有实际成功连接的可见文档才启用跟随；离屏计算和其他 Rhino 插件不参与。
            if(document.IsHeadless)return;
            var identity=JObject.Parse(File.ReadAllText(discovery));
            resumeDiscovery=discovery;resumeProject=(string)identity["project_id"];resumeSerial=document.RuntimeSerialNumber;
            if(documentEventsInstalled)return;
            documentEventsInstalled=true;
            RhinoDoc.BeginOpenDocument+=delegate(object sender,DocumentOpenEventArgs args) {
                if(!args.Merge && !args.Reference && !args.Document.IsHeadless)openingDocument=true;
            };
            RhinoDoc.NewDocument+=delegate(object sender,DocumentEventArgs args) {QueueDocumentResume(args.Document);};
            RhinoDoc.EndOpenDocument+=delegate(object sender,DocumentOpenEventArgs args) {
                if(args.Merge || args.Reference || args.Document.IsHeadless)return;
                openingDocument=false;QueueDocumentResume(args.Document);
            };
            RhinoApp.Idle+=ResumeDocumentOnIdle;
            RhinoApp.Closing+=delegate {StopDocumentResume();};
        }

        static void StopDocumentResume()
        {resumeDiscovery=null;resumeProject=null;pendingDocument=0;resumeSerial=0;}

        static void QueueDocumentResume(RhinoDoc document)
        {
            if(String.IsNullOrEmpty(resumeDiscovery) || document==null || document.IsHeadless)return;
            pendingDocument=document.RuntimeSerialNumber;
        }

        static void ResumeDocumentOnIdle(object sender,EventArgs args)
        {
            if(pendingDocument==0 || initializingEngine || openingDocument || RhinoApp.IsClosing || RhinoApp.InCommand!=0)return;
            var document=RhinoDoc.FromRuntimeSerialNumber(pendingDocument);
            if(document==null || !document.IsAvailable || document.IsClosing){pendingDocument=0;return;}
            if(document.IsOpening || RhinoDoc.ActiveDoc==null || RhinoDoc.ActiveDoc.RuntimeSerialNumber!=pendingDocument)return;
            pendingDocument=0;
            string discovery=resumeDiscovery,project=resumeProject;
            uint previous=resumeSerial;
            WorkbenchPanel panel=null;
            try
            {
                panel=OpenPanel(document,false);
                if(String.IsNullOrEmpty(discovery) || !File.Exists(discovery))
                    throw new InvalidOperationException("原工程连接已关闭，请在主程序准备连接后点击“连接主程序”。");
                var identity=JObject.Parse(File.ReadAllText(discovery));
                if((string)identity["project_id"]!=project)
                    throw new InvalidOperationException("主程序工程已改变，请点击“连接主程序”确认当前工程。");
                // 打开完成后才释放旧文档并绑定新文档，成果有效性仍由保存指纹校验决定。
                panel.InvokeEngine("Disconnect",previous);
                panel.Connect(discovery);
            }
            catch(Exception error){if(panel!=null && !panel.IsDisposed)panel.statusLabel.Text=ActualError(error).Message;}
        }

        static void ReleaseLegacyClient()
        {
            // 共享源文件也会编入计算程序集，反射接管旧命令会话以避免依赖 Rhino 插件类型。
            foreach(var assembly in AppDomain.CurrentDomain.GetAssemblies())
            {
                var pluginType=assembly.GetType("QxEarthwork.Rhino8.EarthworkPlugin",false);
                if(pluginType==null)continue;
                var instanceField=pluginType.GetField("Instance",BindingFlags.Public|BindingFlags.Static);
                var clientField=pluginType.GetField("Client",BindingFlags.Public|BindingFlags.Instance);
                if(instanceField==null || clientField==null)continue;
                var instance=instanceField.GetValue(null);if(instance==null)continue;
                var previous=clientField.GetValue(instance) as IDisposable;
                if(previous==null)continue;
                try{previous.Dispose();}finally{clientField.SetValue(instance,null);}
            }
        }

        void ConnectFromIndex()
        {
            string index=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "CanalHydraulics","earthwork","active-session.json");
            string discovery=null;
            if(File.Exists(index))discovery=(string)JObject.Parse(File.ReadAllText(index))["discovery_path"];
            if(String.IsNullOrWhiteSpace(discovery) || !File.Exists(discovery))
                throw new InvalidOperationException("请先在渠系主程序的挖填方工作区启动 Rhino 连接，然后点击“连接主程序”。");
            Connect(discovery);
        }

        JObject AssetPayload()
        {
            var choice=assetPicker.SelectedItem as AssetChoice;
            if(choice==null)throw new InvalidOperationException("请先在主程序准备建筑物，并在列表中选择需要操作的段落");
            return new JObject(new JProperty("asset_id",choice.Id));
        }

        void SendAction(string action,JObject payload)
        {InvokeEngine("Action",documentSerial,action,payload.ToString(Formatting.None));}

        object InvokeEngine(string method,params object[] arguments)
        {
            EnsureEngine();
            var function=loadedType.GetMethod(method,BindingFlags.Public|BindingFlags.Static);
            if(function==null)throw new MissingMethodException("挖填工具包接口不完整，请重新安装完整工具包："+method);
            try{return function.Invoke(null,arguments);}
            catch(TargetInvocationException error){throw new InvalidOperationException(ActualError(error).Message,ActualError(error));}
        }

        void EnsureEngine()
        {
            if(loadedType!=null)return;
            // GH 初始化会泵 Windows 消息；同线程 lock 不能阻止定时器或另一窗口再次进入。
            if(initializingEngine)throw new InvalidOperationException("挖填计算组件正在初始化，请稍候。");
            initializingEngine=true;refreshTimer.Stop();
            var buttonStates=new List<KeyValuePair<Button,bool>>();
            foreach(var button in allButtons){buttonStates.Add(new KeyValuePair<Button,bool>(button,button.Enabled));button.Enabled=false;}
            try
            {
                if(!resolverInstalled)
                {
                    AppDomain.CurrentDomain.AssemblyResolve+=ResolveGrasshopperAssembly;
                    resolverInstalled=true;
                }
                string package=Path.GetDirectoryName(typeof(WorkbenchPanel).Assembly.Location);
                string nearby=Path.Combine(package,"QxEarthwork.Grasshopper.gha");
                string installed=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
                    "Grasshopper","Libraries","QxEarthwork","QxEarthwork.Grasshopper.gha");
                string expected=ExpectedEngineHash(package,nearby);
                string plugin=Path.Combine(GrasshopperDirectory(),"GrasshopperPlugin.rhp");
                Guid pluginId;
                // 只加载编程接口，不执行打开 Grasshopper 编辑器的命令。
                var loaded=PlugIn.LoadPlugIn(plugin,out pluginId);
                if(loaded!=LoadPlugInResult.Success && loaded!=LoadPlugInResult.SuccessAlreadyLoaded)
                    throw new InvalidOperationException("无法加载 Rhino 内置计算组件，请检查 Grasshopper 是否随 Rhino 正常安装");

                // 组件服务器自身只初始化一次；不能再手动全量扫描，否则官方组件也会重复登记。
                var ghAssembly=Assembly.LoadFrom(Path.Combine(GrasshopperDirectory(),"Grasshopper.dll"));
                var instances=ghAssembly.GetType("Grasshopper.Instances",true);
                var server=instances.GetProperty("ComponentServer",BindingFlags.Public|BindingFlags.Static).GetValue(null,null);
                var find=server.GetType().GetMethod("FindAssembly",new[]{typeof(Guid)});
                var libraryId=new Guid("9b0a94aa-1d57-40c4-94ee-25b5011a068a");
                object library=find.Invoke(server,new object[]{libraryId});
                Assembly engine;
                if(library!=null)
                {
                    engine=(Assembly)library.GetType().GetProperty("Assembly").GetValue(library,null);
                    ValidateEngineHash(engine.Location,expected);
                }
                else
                {
                    string source=File.Exists(installed) ? installed : nearby;
                    ValidateEngineHash(source,expected);
                    engine=Assembly.LoadFrom(source);
                    ValidateEngineHash(engine.Location,expected);
                }
                loadedType=engine.GetType("QxEarthwork.Grasshopper.EmbeddedWorkbench",true);
            }
            finally
            {
                initializingEngine=false;
                if(!IsDisposed)
                {
                    foreach(var entry in buttonStates)if(!entry.Key.IsDisposed)entry.Key.Enabled=entry.Value;
                    if(Visible && !performingAction)refreshTimer.Start();
                }
            }
        }

        static string ExpectedEngineHash(string package,string nearby)
        {
            string manifest=Path.Combine(package,"grasshopper-manifest.json");
            if(File.Exists(manifest))
            {
                string expected=(string)JObject.Parse(File.ReadAllText(manifest))["gha_sha256"];
                if(!String.IsNullOrEmpty(expected) && expected.Length==64)return expected;
                throw new InvalidOperationException("挖填工具包版本清单不完整，请重新安装完整工具包");
            }
            if(File.Exists(nearby))return CalculationEngine.HashFile(nearby);
            throw new InvalidOperationException("挖填工具包缺少版本清单，请重新安装完整工具包");
        }

        static void ValidateEngineHash(string source,string expected)
        {
            if(String.IsNullOrEmpty(source) || !File.Exists(source))
                throw new InvalidOperationException("未找到挖填计算工具包，请先安装 Rhino 联动组件");
            if(!String.Equals(CalculationEngine.HashFile(source),expected,StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("已加载的挖填工具包与主程序版本不一致，请关闭 Rhino 后重新安装当前完整工具包");
        }

        static string GrasshopperDirectory()
        {
            string rhinoSystem=Path.GetDirectoryName(typeof(RhinoDoc).Assembly.Location);
            return Path.Combine(Directory.GetParent(rhinoSystem).FullName,"Plug-ins","Grasshopper");
        }

        static Assembly ResolveGrasshopperAssembly(object sender,ResolveEventArgs arguments)
        {
            string name=new AssemblyName(arguments.Name).Name;
            if(name!="Grasshopper" && name!="GH_IO")return null;
            string path=Path.Combine(GrasshopperDirectory(),name+".dll");
            return File.Exists(path) ? Assembly.LoadFrom(path) : null;
        }

        static Exception ActualError(Exception error)
        {
            while(error is TargetInvocationException && error.InnerException!=null)error=error.InnerException;
            return error;
        }

        void RefreshStatus()
        {
            if(IsDisposed || performingAction || initializingEngine)return;
            try
            {
                Document();
                // 此接口仅读取执行器缓存；界面定时器不发出 HTTP 状态轮询。
                var status=JObject.Parse((string)InvokeEngine("Status",documentSerial) ?? "{}");
                bool connected=(bool?)status["connected"]??false;
                string job=(string)status["job_state"]??"DRAFT";
                string resultState=(string)status["result_status"]??"DRAFT";
                var result=status["result"] as JObject;
                var rows=result==null ? null : result["rows"] as JArray;
                bool failed=job=="FAILED";
                // 状态栏只显示摘要；完整异常仍保留在执行器状态与诊断中，避免堆栈挤压操作区。
                statusLabel.Text=(connected ? "已连接主程序" : "未连接主程序")+"　任务："+StateTitle(job)+"　"+
                    (failed ? (rows!=null && rows.Count>0 ? "本次计算失败，原成果仅供历史查看。" : "本次计算失败，请查看诊断。") : StatusSummary((string)status["message"]));
                UpdateAssets(status["assets"] as JArray);
                foreach(var button in connectedButtons)button.Enabled=connected;
                foreach(var button in assetButtons)button.Enabled=connected && assetPicker.SelectedItem!=null;
                cancelButton.Enabled=connected && (job=="RUNNING" || job=="VALIDATING" || job=="COMMITTING" || job=="QUEUED" || job=="CHECKING" || job=="PREPARED");
                bool current=connected && resultState=="READY" && !failed;
                resultLabel.Text=rows==null || rows.Count==0 ? "暂无工程量成果。" :
                    (current ? "当前有效成果" : "历史成果（"+(failed ? "本次计算失败" : StateTitle(resultState))+"，请计算更新）")+"　体积单位：m³";
                resultLabel.ForeColor=current ? SystemColors.ControlText : Color.DarkGoldenrod;
                UpdateQuantities(rows);
            }
            catch(Exception error)
            {
                statusLabel.Text=StatusSummary(ActualError(error).Message);
                resultLabel.Text=quantities.Rows.Count==0 ? "暂无工程量成果。" : "历史成果（当前连接不可用）";
                resultLabel.ForeColor=Color.DarkGoldenrod;
                foreach(var button in connectedButtons)button.Enabled=false;
            }
        }

        static string StatusSummary(string message)
        {
            if(String.IsNullOrWhiteSpace(message))return "";
            string first=message.Split(new[]{'\r','\n'},StringSplitOptions.RemoveEmptyEntries)[0].Trim();
            return first.Length>140 ? first.Substring(0,140)+"…" : first;
        }

        void UpdateAssets(JArray assets)
        {
            var choices=new List<AssetChoice>();
            if(assets!=null)foreach(var token in assets)
            {
                var asset=token as JObject;if(asset==null)continue;
                string id=(string)asset["asset_id"];if(String.IsNullOrEmpty(id))continue;
                string reference=(string)asset["elevation_reference"];
                string elevation=reference=="pipe_axis" ? "管轴高程" : reference=="inner_invert" ? "内底高程" : "高程待确认";
                decimal station=(decimal?)asset["station_start"]??0;
                choices.Add(new AssetChoice {Id=id,Station=station,Title=((string)asset["name"]??id)+"　"+
                    KindTitle((string)asset["kind"])+"　起桩 "+station.ToString("0.###",CultureInfo.CurrentCulture)+" m　"+elevation});
            }
            bool changed=choices.Count!=assetPicker.Items.Count;
            if(!changed)for(int index=0;index<choices.Count;index++)
            {
                var prior=(AssetChoice)assetPicker.Items[index];
                if(prior.Id!=choices[index].Id || prior.Title!=choices[index].Title){changed=true;break;}
            }
            if(!changed)return;
            var selected=assetPicker.SelectedItem as AssetChoice;string selectedId=selected==null ? null : selected.Id;
            assetPicker.BeginUpdate();
            try
            {
                assetPicker.Items.Clear();
                foreach(var choice in choices)assetPicker.Items.Add(choice);
                int selection=choices.FindIndex(delegate(AssetChoice choice){return choice.Id==selectedId;});
                if(choices.Count>0)assetPicker.SelectedIndex=selection<0 ? 0 : selection;
            }
            finally{assetPicker.EndUpdate();}
        }

        void UpdateQuantities(JArray rows)
        {
            int count=rows==null ? 0 : rows.Count;
            if(quantities.Rows.Count!=count)
            {
                quantities.Rows.Clear();
                if(count>0)quantities.Rows.Add(count);
            }
            for(int index=0;index<count;index++)
            {
                var row=rows[index];
                string[] values={(string)row["name"]??(string)row["asset_id"]??"",Number(row["station_start"])+" ～ "+Number(row["station_end"]),
                    Number(row["cut_volume"]),Number(row["backfill_volume"]),Number(row["embankment_volume"]),Number(row["fill_volume"])};
                for(int column=0;column<values.Length;column++)
                    if(Convert.ToString(quantities.Rows[index].Cells[column].Value)!=values[column])quantities.Rows[index].Cells[column].Value=values[column];
            }
        }

        static string Number(JToken value)
        {return value==null || value.Type==JTokenType.Null ? "—" : ((double)value).ToString("0.###",CultureInfo.CurrentCulture);}

        static string StateTitle(string state)
        {
            switch(state)
            {
                case "IDLE":return "待准备";case "READY":return "有效";case "DRAFT":return "待计算";case "STALE":return "参数已变化";
                case "RUNNING":return "计算中";case "PREPARING":return "准备中";case "VALIDATING":return "校核中";
                case "COMMITTING":return "发布中";case "CANCELLED":return "已取消";case "FAILED":return "失败";
                case "MISSING":return "资源缺失";case "DISCONNECTED":return "已断开";default:return state??"待计算";
            }
        }

        static string KindTitle(string kind)
        {
            switch(kind)
            {
                case "channel":case "open_channel":return "明渠";case "rectangular_channel":return "矩形明渠";
                case "trapezoidal_channel":return "梯形明渠";case "u_channel":return "U形渠道";
                case "pipe":case "pressure_pipe":return "压力管道";case "siphon":case "circular_siphon":return "倒虹吸";
                case "culvert":return "涵洞";case "rectangular_culvert":return "矩形涵洞";
                case "tunnel":return "隧洞";case "aqueduct":return "渡槽";default:return kind??"建筑物";
            }
        }
    }

    public sealed class EarthworkWorkbenchCommand : Command
    {
        public override string EnglishName {get{return "QxEarthwork";}}
        protected override Result RunCommand(RhinoDoc document,RunMode mode)
        {
            try{WorkbenchPanel.OpenPanel(document);return Result.Success;}
            catch(Exception error){RhinoApp.WriteLine(error.Message);return Result.Failure;}
        }
    }

    public sealed class EarthworkWorkbenchConnectCommand : Command
    {
        public override string EnglishName {get{return "QxEarthworkConnect";}}
        protected override Result RunCommand(RhinoDoc document,RunMode mode)
        {
            string discovery=String.Empty;
            if(RhinoGet.GetString("主程序连接文件路径",false,ref discovery)!=Result.Success)return Result.Cancel;
            try
            {
                var panel=WorkbenchPanel.OpenPanel(document,false);panel.Connect(discovery);return Result.Success;
            }
            catch(Exception error){RhinoApp.WriteLine(error.Message);return Result.Failure;}
        }
    }
}
