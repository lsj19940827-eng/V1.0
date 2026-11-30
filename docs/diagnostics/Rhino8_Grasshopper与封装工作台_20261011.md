# Rhino 8 Grasshopper 与封装工作台核验（2026-10-11）

本文前部保留早期实现与验收状态；最新桌面通过结果、最终构建身份和仍未通过边界见[第8节](#8-最终验收范围与交付状态2026-10-11)，不能以早期“未实测”或旧程序集摘要判断当前状态。

## 1. 本次目标与交付

继续既有 Rhino 8 挖填联动开发，采用 Grasshopper 便于内部复用。用户随后明确最终用户只操作主程序或 Rhino 中封装好的 UI。因此产品入口是主程序“打开 Rhino 挖填工作台”与 Rhino 的 `QxEarthwork`，GH 画布与电池连接只供开发维护。

本次增加8类 GH 组件、2份可复用开发定义、隐藏 GH 执行器和 Rhino 中文工作台。工作台按名称选择建筑物，提供地形选取、轴线绑定、计算、取消、阶段显示、定位、桩号剖切及分段数量表。主程序保留施工参数、来源校验、保存和导出。正式计算继续使用共同的 Rhino 原生几何、独立数量复核和两阶段发布。

代码、PRD、桥接协议与两份说明均已同步。版本文件保持1.4.5，没有执行正式发版、提交或推送。原 `integrations/rhino8/build/` 的历史验收基线未覆盖；本轮整套程序集位于 `integrations/rhino8/grasshopper/build/`，主程序构建与源码启动优先读取该完整构建。

## 2. 当前构建与安装

当前环境为 Rhino / Grasshopper 8.1.23325.13001，.NET Framework x64。

| 产物 | SHA-256 |
|---|---|
| GHA | `0b1f7f8ce779190cc3240b9b41b814d1918d520fd25d7362c0aae47cc0d2584c` |
| RHP | `31a9cad2c9cf278401c60f7c7f53d5e5efc3685cfcb0fa90557b02a828f99f64` |
| 原生运行器 | `f14d9d0ed8b8d774939ee9d2f43094abee9bb4691cefbabcc7a43bd838e03e1c` |

构建清单为 [grasshopper-manifest.json](../../integrations/rhino8/grasshopper/build/grasshopper-manifest.json)。安装器先核对程序集、共享源码身份、两份定义及样例/说明摘要，再部署至 `%APPDATA%/QxEarthwork/Rhino8` 与 `%APPDATA%/Grasshopper/Libraries/QxEarthwork`。本次已执行安装，并[回读核对两处目录共10个运行文件](../../integrations/rhino8/grasshopper/acceptance/installation-receipt.json)，与当前源构建摘要一致。普通主程序包只携带6个运行/说明文件，不打包开发画布、测试样例或验收 Host。

## 3. 已通过检查

| 检查 | 结果与证据 |
|---|---|
| 当前隐藏执行器、真实 RhinoCore、Qt 工作区 | [12项通过](../../integrations/rhino8/grasshopper/acceptance/embedded_delivery/embedded-report.json)，同当前GHA摘要 |
| 真实 GH 解算、保存重开、相对路径搬迁 | [6项通过](../../integrations/rhino8/grasshopper/acceptance/components_delivery/gh-report.json)，同当前GHA摘要 |
| 安装后 GH 开发定义与桥接 | [10项通过](../../integrations/rhino8/grasshopper/acceptance/bridge_installed/bridge-report.json)，地形/原生轴线发送、数量独立对照、修改清空、更新预览、工程包恢复及文档关闭 |
| Qt 界面及工程资源 | `test_rhino_earthwork_ui_unit.py` 31项、`test_earthwork_resource_paths.py` 4项通过 |
| 工作区与认证HTTP | `test_rhino_workspace.py` 54项通过 |
| 打包契约 | `test_rhino_build_contract.py` 11项通过；另实际核对当前6个打包文件 |
| RHP加载与WinForms布局 | [离屏报告](../../integrations/rhino8/grasshopper/acceptance/workbench_render/workbench-report.json)，RHP原生加载成功、命令注册、隐藏执行器Status、2条样例及无技术入口标签通过；该次UI报告对应稍早构建，随后会话/取消修复另经当前构建检查 |

Python合计100个不同用例通过。96项相关联合回归为31.49秒；最后入口及打包微调后的42项子集再次通过。已通过且未改动的4项资源路径检查没有重复扩大。

隐藏执行器12项包括首算和修改后重算、Rhino文档中的真实模型、参数变化后的过期标识、最终发布命令确认、同一路径重新生成会话后的重连、原文档模型指纹恢复及关闭文档清理。GH文档不加入可见画布。不同会话身份不复用旧连接，重复点击启动不会打开第二个Rhino；新版客户端在线时不会被另一客户端无条件抢占。

20米矩形明渠为明确TEST输入，数量单位为立方米：

| 阶段 | 挖方 | 周边回填 | 新增填筑 | 总填方 |
|---|---:|---:|---:|---:|
| 原参数 | 100.625 | 44.225 | 28.700 | 72.925 |
| 两侧工作面各加宽0.2米 | 109.825 | 53.425 | 28.700 | 82.125 |

首算四量与既有独立参考逐项核对。未计算、失败及缺项不按零量统计。保存工程包包含冻结输入、地形、轴线及模型；凭据及会话文件不进入工程包。

## 4. 明确未通过及未验证事项

### 4.1 空间曲管不能由GH无报错替代验收

原始 `native_curved_siphon.json` 未修改。限定调用 GH 自带 Solid Difference 与 Solid Intersection 的探针确认，其实际目标仍是 RhinoCommon `Brep.CreateBooleanDifference` 和 `CreateBooleanIntersection`。第一级扣垫层通过；继续扣除跨多个施工区间的完整下凹管体时，组件虽输出有效闭合体且无错误/警告，回填合计却与独立参考相差约 $140.412659\ \mathrm{m^3}$，守恒残差也超过现行门槛。结果明确 [passed=false](../../integrations/rhino8/grasshopper/acceptance/native_boolean_probe_v1/probe-report.json)。该探针使用稍早GHA构建，共同原生几何逻辑未因其结果修改。

因此本次没有用GH组件替换现有错误拦截，也没有将失败数量写为零或合格。完整空间曲管施工仍是业务缺口。历史断链映射、极细500区间的完整正确性/性能条件也保留，详见[原交接第7节](Rhino8挖填联动_P1-P5核验_20261011.md#7-停工交接记录2026-10-11)。

### 4.2 桌面和一键启动验收边界

本节为早期状态，最新桌面结果见[第8节](#8-最终验收范围与交付状态2026-10-11)。以下内容保留为当时的验证边界，不代表最终桌面仍未实测。

工作台仅做离屏布局与对象状态核验，报告 `desktop_ui_reviewed=false`。下拉框及数值框的离屏位图没有绘出内部原生文字，但JSON中的选项、名称和数值已核对；不能据此认定真实桌面控件缺值，也不能反称桌面视觉已通过。

启动器采用 Rhino 官方的 `/runscript` 与 `-RunPythonScript` 入口，内部调用已验证的 `PlugIn.LoadPlugIn`。探针已加载实际 IronPython 插件并注册 `RunPythonScript`，但在 RhinoCore NoWindow 中执行脚本返回false、未产生标记，因此没有声称一键桌面启动链路已通过。用户仍需在正常Rhino桌面完成启动、模型选择、双窗口交互与完整退出重启验收。主程序本轮未重新构建独立EXE包。

参考：[Rhino Windows启动参数](https://docs.mcneel.com/rhino/8/help/en-us/information/startingrhino.htm)。资料证明启动接口，不证明本项目桌面操作结果。

## 5. 失败记录与清理

隐藏GH初版曾因无画布文档的周期过期解算而重复连接，已改为工作台直接读缓存。中间重连测试在最终publish命令确认前关闭服务，正确降为历史未核对；最终重连验收明确等待发布确认后进行，报告没有把该中间失败改写为通过。

安装后 GH 已自动登记本产品组件，验收Host原先又重复登记，导致无窗口测试等待组件冲突处理。Host现先检查已有GUID，只在尚未登记时注册；仅重编Host并更新其源码/二进制摘要，GHA/RHP/运行器保持本节列出的身份。安装后10项桥接检查已经通过。

自动审批拒绝本轮临时目录删除，返回 `blocked by policy`。涉及 `.tmp-resource-paths-a12a71`、`.tmp/rhui1`、`.tmp/rhui2`、`.tmp/rhfinal1011`、`.tmp/rhfinal1011b`、`.tmp/rhfinal1011c` 及 `integrations/rhino8/test_output/gh_package_contract_20261011_gh_components`；未绕过或重试同一删除。原生与GH诊断产物保留供复现，不将其当作正式工程成果。

## 6. 本轮启动、状态显示与完整工程包修复

本节仅登记本轮启动、GHA复用、界面状态和工程包修复，覆盖第4.2节早期源码行为中的对应问题。第2节的程序集摘要和第3节的100项统计属于之前的阶段记录，不能作为本节修复后统一构建的身份或总测试数。最终统一构建、安装与桌面重测由主任务另行登记。

### 6.1 一键启动与启动失败诊断

主程序原先以参数列表启动 Rhino，Windows 参数转义会把含空格的整个 `/runscript=...` 参数加引号，Rhino 自己解析时无法按预期获得脚本宏。现在按 Rhino 所需格式构造原始命令行，只包裹 `/runscript` 的值，且以 `shell=False` 启动明确的可执行文件。启动固定带 `/netfx`，与本轮 .NET Framework 插件一致。

生成的启动脚本用 `clr.Reference[System.Guid]()` 传递 `PlugIn.LoadPlugIn` 的输出参数，同时接受首次加载成功和已经加载成功；其他返回值拒绝继续打开工作台。随后核对 `QxEarthworkConnect` 命令是否真正执行成功。阶段日志写入 `open-workbench.log`，记录脚本开始、加载结果、工作台命令结果或异常类型，不写连接凭据和会话正文。已启动且未退出的 Rhino 继续复用，轮询连接文案不暴露内部会话文件路径。

`test_workbench_launcher_preserves_rhino_raw_argument_and_bootstrap_paths` 的4种分支覆盖中文、空格、单引号及 `&` 路径，以及初次加载、已经加载、加载失败和命令失败。测试执行生成脚本的控制分支，但 CLR/Rhino 接口由替身提供；它证明参数和错误处理，不证明 IronPython 或真实桌面已通过。重复启动与连接显示另外保留既有回归。

### 6.2 已登记 GHA 复用与窗口初始位置

先加载 Rhino 内置 Grasshopper 编程接口并等待组件服务器完成标准目录扫描，再按产品程序集 GUID `9b0a94aa-1d57-40c4-94ee-25b5011a068a` 查找已经登记的程序集。已登记时直接复用该实例；只有未登记时才选择标准安装源，缺少安装源时使用工作台同包文件。实际载入文件必须匹配工作台清单中的 GHA SHA-256，已加载旧版本时明确拒绝，避免同 GUID 的旁置副本与安装副本同时装入。

初次显示前，窗口在 Rhino 所在屏幕的可用区域居中，并按可用尺寸调整窗口及最小尺寸。`IDLE` 显示为“待准备”。[EngineLoadingProbe 原生离屏报告](../../integrations/rhino8/grasshopper/acceptance/engine_loading/engine-loading-report.json)已经核对：登记实例与实际执行实例相同、来自标准安装源、重复调用后仍只有一个引擎程序集、错误摘要被拒绝、“待准备”文字正确、窗口矩形位于可用区域内。报告为 `passed=true`，同时明确 `window_shown=false` 与 `desktop_ui_reviewed=false`。

### 6.3 建筑物与历史成果状态

建筑物列表不再固定显示“待计算”。状态由当前任务、成果有效性以及该建筑物全部相关成果行共同决定；公共单元按 `participants` 计入各参与建筑物。当前失败不会被已有成功成果遮盖，未纳入计算的建筑物优先显示“未纳入计算”；其余情况依次保留正在计算/取消、待计算、待重算、结果失效、未连接待核对、核验失败、有效或待核验。

有效成果要求已有相关成果行且全部校核状态合格，不能仅凭全局 `READY` 认定每个建筑物有效。状态轮询只更新状态列，不重建整表，避免丢失当前选择。顶部历史过期文案改为“原成果已过期，请重新计算”；当前失败或取消继续保留自身提示。上述变更只修正显示，与冻结工程量和发布条件无关。

新增8项状态场景覆盖有效到过期的切换、旧成果存在时本次失败、公共单元参与者归属、缺少校核状态、断开连接、模型缺失及核验失败。相关界面回归与后述工程包两项回归合计为本节所述47项通过。

### 6.4 完整工程包保存与恢复

桌面保存完整工程包曾报 `WinError 2`：界面先给服务一个 `.tmp.zip` 临时路径，而服务按工程包约定换成 `.qxearth`，界面随后仍替换原 `.tmp.zip`，因此找不到实际生成文件。修复采用短随机 `.qxearth` 临时名，并使用 `EarthworkWorkspace.export_package` 返回的实际路径完成原子替换，最终保留用户选择的 `.zip` 文件名。成功、失败或取消后都处理本次临时文件，不改工程包内容格式。

导入选择器和分支同时接受 `.zip` 与 `.qxearth`，`.json` 继续作为工程快照读取。`test_panel_package_export_roundtrip_uses_real_workspace` 的两项参数化测试使用真实 `EarthworkWorkspace`，只替代文件选择框；实际导出压缩包后读取 manifest，核对冻结量表和三份资源，再分别以两种后缀恢复到另一工作区，逐字节核对地形、轴线和模型，并检查临时文件已清理。两项均通过。完整 `test_rhino_earthwork_ui_unit.py` 本次为47项通过；这包含本节启动和状态相关场景，不另将子集重复计数。

### 6.5 中文编译与最终验收边界

`integrations/rhino8/build.ps1` 的原生探针、RHP与运行器3个编译调用，`grasshopper/build.ps1` 的GHA与验收Host 2个调用，以及最小失败对 `replay.ps1` 的1个调用，均显式补充 `/codepage:65001`，保证无 BOM 源文件按 UTF-8 编译。此项是构建确定性保障：已读错误消息 JSON 的中文正确，曾观察到的终端乱码来自 Python 控制台 GBK 输出的解码差异，尚无 C# 源码被错误编译的复现证据，不把本项写成已修复中文编译故障。历史冻结测试目录内的脚本属于旧证据，未改写。

本节编辑未执行共享构建或安装。编译参数和文档完成静态回读，最终编译及中文字符串检查随主任务统一构建进行。本节已有证据为源码回归及不显示窗口的 Rhino 原生探针；最终统一产物的一键启动、GHA无冲突加载、真实双窗口状态、完整工程包保存重开、窗口位置和中文显示仍须由主任务补充桌面重测，不能把本节47项测试或离屏 `passed=true` 代替桌面通过。

### 6.6 真实启动重复扫描的追加修复

后续桌面重启仍出现 GHA 文件冲突，选择安装副本后又出现官方 Grasshopper.dll 同一路径的组件重复登记。本轮没有把这些对话框人工选择后的状态登记为通过。只读核查显示 GH 设置 `Assemblies:Folders` 为空；本产品 Rhino 注册路径却指向开发 `grasshopper/build`。本机官方 `Grasshopper.xml` 的 `Grasshopper.Folders.AssemblyFolders` 说明搜索路径还包含 `Rhino.Runtime.HostUtils.GetAssemblySearchPaths()`，因此 RHP 的注册目录会把旁置 GHA 带入扫描。原离屏探针只通过托管程序集引用工作台，没有复现这一真实注册路径，证据范围已在 PRD 收紧。[只读发现报告](../../integrations/rhino8/grasshopper/acceptance/engine_loading/gha-discovery-report.json)记录设置、产品注册路径及三处本产品 GHA 摘要，没有修改设置或注册表。

追加源码修复包含三部分：

- `EnsureEngine` 在调用任何 GH 初始化接口之前设置进程级布尔状态，初始化期间停止状态定时器并禁用本窗口全部操作按钮；其他窗口、轮询与按钮入口均跳过重入。该状态在异常时也释放。组件服务器初始化完成后直接查找登记实例，移除额外 `LoadExternalFiles` 全量扫描。
- 主程序发现标准安装时，先核对标准目录 RHP 与当前程序文件一致、GHA 实际摘要与两侧清单一致，再加载 GH 标准目录中的 RHP。旧版本或残缺安装给出明确错误，不回退到另一个会携带同名 GHA 的开发目录。
- 安装脚本不再向单独 Rhino 目录复制 GHA 或验收 Host；历史精确同名 GHA 必须匹配旧安装清单，才迁移到本产品 `retired-runtime/<摘要>/QxEarthwork.Grasshopper.gha.disabled`。现有备份同样先核对摘要；范围校验限制在本产品目录。现有 Rhino 注册项必须同时匹配产品精确名称与已知构建/安装路径，才回指 GH 标准目录 RHP。独立只读审查确认这些边界和 `VerifyOnly` 提前返回有效，未运行安装或修改用户配置。

追加4项标准安装来源场景后，界面测试为51项通过。隔离 RHP 与原生运行器编译通过；[重入检查](../../integrations/rhino8/grasshopper/acceptance/engine_loading/engine-reentry-report.json)确认嵌套初始化拒绝、轮询和按钮动作跳过、没有加载引擎程序集。该检查不初始化 RhinoCore，不登记插件，也不修改 GH 设置；它只证明重入分支，最终真实桌面无冲突启动仍待统一安装后的复测。

### 6.7 保存成果的独立一致性与文档跟随

桌面已通过主工程重开及完整 ZIP 工程包导出、再导入；此操作证据由主任务保存。随后独立只读检查 ZIP 的 CRC、manifest、全部资源摘要及主工程相对资源：3份唯一文件、5处当前及冻结输入引用均一致，归一化的设计与成果正文相同。四项数量分别保持 $109.825$、$53.425$、$28.7$、$82.125\ \mathrm{m^3}$。ZIP 与主工程仅有预期的生命周期差异：工程代次由0到1，成果由保存时 READY 转为重开后 DISCONNECTED。见[机器检查报告](../../integrations/rhino8/grasshopper/acceptance/desktop_20261011/package-qxproj-consistency-report.json)；检查未操作任何应用状态。

工作台追加仅针对先前已成功连接的可见文档的自动跟随：新建或打开模型后排队，待文档已就绪、是当前活动文档且 Rhino 空闲再重开工作台和握手；打开、关闭及命令执行期间不抢先连接，离屏文档忽略，用户主动断开即停止跟随。保留原工程连接并核对工程身份，切换主程序工程时由明确的“连接主程序”按钮确认。文档关闭不再增加设计修订，服务恢复仍要求真实保存模型指纹一致，详见[63项生命周期服务核验](Rhino8_文档关闭恢复核验_20261011.md)。自动窗口跟随与最终模型恢复仍须真实桌面 FileOpen 验收，不能由服务测试替代。

### 6.8 最终统一安装后的真实桌面恢复与交互

北京时间2026-10-11 21:28至21:34，主任务完成统一安装后的正常桌面操作：从主程序一键启动 Rhino，未出现 GHA 或内置组件重复登记对话框；通过 Rhino“文件—打开”载入保存的 `TEST_桌面联动.3dm`，工作台自动重新显示并恢复连接。该结果更新前述待复测状态；不使用离屏探针替代这次桌面证据。见[干净启动截图](../../integrations/rhino8/grasshopper/acceptance/desktop_20261011/rhino-clean-startup.png)及[桌面通过步骤](../../integrations/rhino8/grasshopper/acceptance/desktop_20261011/desktop-ui-report.json)。

独立审查仅通过已认证的本机状态接口读取结果，没有操作应用、写入工程状态或保存凭据。[恢复审计](../../integrations/rhino8/grasshopper/acceptance/desktop_20261011/live-lifecycle-audit.json)逐项通过：保存工程、冻结计算与实时设计修订均为2；成果为 READY，4行校核值均为 PASS；保存文档中22个发布对象通过真实对象集合及逐对象几何指纹检查；结果身份、输入及模型摘要相同，四项数量保持 $109.825$、$53.425$、$28.700$、$82.125\ \mathrm{m^3}$。

同一最终构建的主程序“挖方体—显示阶段”、桩号剖切、结果行选择及 Rhino 工作台“定位”也已实际操作通过。桩号 $10\ \mathrm m$ 的剖切事件为21:32:12，挖方、周边回填及新增填筑面积分别为 $5.49125$、$2.67125$、$1.435\ \mathrm{m^2}$。首行选择在21:32:19映射到第1段；工作台定位在21:32:49返回成功，并依次收到同一建筑物4段的选择事件。[定位截图](../../integrations/rhino8/grasshopper/acceptance/desktop_20261011/rhino-restored-workbench-selection.png)显示完整建筑物选中。阶段显示源码没有专用 `stage_changed` 事件，因此该项依据为实际界面观察，不虚构后台事件。

截至本节登记时，桌面报告仅保留“最终统一二进制重算及最终保存产物”待完成；主程序独立 EXE 仍未重新构建，空间曲管完整施工仍未通过。本节不改变这些边界。

### 6.9 最终桌面重算发现的缓存目录别名修复

随后在同一最终构建中点击“计算”，真实桌面重算触发 `SafeResource` 的“资源路径超出会话目录”，不能把前述保存成果的 READY 恢复当作新计算通过。[失败路径证据](../../integrations/rhino8/grasshopper/acceptance/desktop_20261011/final-recompute-path-failure.json)定位到 Windows 应用目录重定向：服务的会话根已由 `Path.resolve()` 规范化到应用实际缓存目录；主工程恢复后，地形和轴线却仍记录 `LocalAppData` 的别名。两者指向相同文件、摘要一致，但 C# `Path.GetFullPath` 不解析目录别名，因此文本边界检查正确拒绝了不一致路径。

修复统一主工程恢复和 ZIP 导入的资源写回路径为 `target.resolve()`；任务创建在冻结副本上逐一调用既有 `bridge.resource_path`，先解析目录别名、核对真实会话边界与资源摘要，再交给原生进程。活动工程、设计修订及输入指纹不因这次规范化改变。C# `SafeResource` 未放宽，真正链接到工程外的路径仍在提交前被拒绝。

新增4项回归使用真实目录链接，覆盖 ZIP 导入、ZIP→主工程保存→重开、旧版残留别名在冻结时规范化，以及实际越出会话根的链接拒绝。`test_rhino_workspace.py` 合计67项通过；界面与资源路径另55项通过。三种成功路线同时核对地形与3种原生曲线资源引用、字节摘要、规范化文本前缀和设计输入不变。

为独立验证根因，仅将真实失败快照的地形、轴线两条路径改为规范化路径，使用同一个已安装原生运行器隔离重放。[原生重放报告](../../integrations/rhino8/grasshopper/acceptance/desktop_20261011/resource-alias-native-replay.json)为 `passed=true`：退出码0、4行 PASS、5项几何验证全通过，四量与独立参考 $109.825$、$53.425$、$28.700$、$82.125\ \mathrm{m^3}$ 一致；反向还原两处路径后快照与原失败输入完全相同。该重放没有向桌面会话提交成果，最终桌面新算及保存仍须在修复后的应用重新启动后确认。

## 7. 空间曲管最终核验边界

### 7.1 最终状态与冻结输入

截至本次收尾，Rhino `8.1.23325.13001` 对完整原始下凹空间曲管的施工布尔仍未通过。该算例继续保持未支持/未通过状态，不能因工作台、GH连接、普通直线算例或其他桌面流程通过而转为 PASS。本节仅归档既有试验结果，没有继续开展新算法试验，也没有下载安装、提交或外发复现材料。

| 冻结对象 | 路径与身份 |
| --- | --- |
| 原始完整输入 | [native_curved_siphon.json](../../integrations/rhino8/testcases/native_curved_siphon.json)，SHA-256 `e8e367e76971b7b4ceb1f8fc7b2bcdf2a55273d7a84939ae36f7854d2ee2024f` |
| 原生空间轴线 | [0d65027ceb0048e8b00c794082955c48.3dm](../../integrations/rhino8/testcases/axes/0d65027ceb0048e8b00c794082955c48.3dm)，SHA-256 `3b550428367c93849d9c8ac7101edee612f993167639ef067185db356c22b521`；曲线身份 `42d54f50-ddf8-4fb8-a23e-9ad63d6525e0` |
| 最小原生失败对 | [minimal-pair.3dm](../../integrations/rhino8/grasshopper/acceptance/native_curved_siphon_minimal_v1/minimal-pair.3dm)，SHA-256 `8fd596f8c7c1e9ebee5e2d3e57edac2d1d092f5e8fe1fbf43658a7d0610a2a03` |
| 来源与构造证明 | [provenance.json](../../integrations/rhino8/grasshopper/acceptance/native_curved_siphon_minimal_v1/provenance.json)，包含冻结构造程序集和原始完整管诊断文件摘要；本轮回读全部一致 |

最小对来自原始26个断面、25个施工区间中的第9段（零基序号8）。源体是该段开挖体扣除垫层后的有效闭合原生 Brep，体积为 $216.71178168904603\ \mathrm{m^3}$；切割体是完整原生管同一底层曲面在纵向归一化参数 $[0.28,0.36]$ 上裁切并原生封盖的局部窗口，体积为 $20.532704382676751\ \mathrm{m^3}$。没有重新拟合轴线或用新的分段扫掠替代原管。完整原管按原曲面分成25片后的体积差仅为 $-1.1970769264735281\times10^{-8}\ \mathrm{m^3}$，该分片守恒本身通过，但不能代表后续施工布尔通过。

### 7.2 失败证据与禁止发布的错量

独立重放包为 `D:\V1.0\integrations\rhino8\grasshopper\acceptance\native_curved_siphon_minimal_v1`，包含 `Replay.cs`、`replay.ps1`、最小原生实体对、来源摘要及各运行环境日志。完整复现说明与历史路径矩阵见[包内README](../../integrations/rhino8/grasshopper/acceptance/native_curved_siphon_minimal_v1/README.md)。

| 检查 | 已观察结果 | 证据 |
| --- | --- | --- |
| Rhino 8.1 最小原生失败对 | 线性容差依次为 $10^{-3}$、$10^{-4}$、$10^{-5}$、$10^{-6}$、$10^{-7}\ \mathrm m$ 时，差集和交集均为 `null`，`CreateBooleanSplit` 均为空；`any_tolerance_passed=false` | [8.1重放报告](../../integrations/rhino8/grasshopper/acceptance/native_curved_siphon_minimal_v1/rhino-8.1/replay-report.json) |
| 原生分面后人工分类 | 第9段的同一返回修剪面包含明确位于切割体内部及外部的点；原容差下内部点距边界约 $0.012857800949\ \mathrm m$，不能把该整面统一归类后拼出差集 | 同上报告的 `surface_split_mixed_face` 与包内探索日志 |
| 原生等价运算顺序 | $(E\setminus M)\setminus P$、$(E\setminus P)\setminus M$、$E\setminus(M\cup P)$ 均未形成通过全部闭合性、守恒和独立数量校验的完整结果；局部平面分区也未解决 | 包内README的路径矩阵及对应原始日志 |
| 预先拆出不相交管体/材料余体 | 前置 $M_i\setminus P_i$ 与 $P_i\setminus M_i$ 均在首段失败；较大两档容差下差交均为空，分别丢失 $0.826158405056417$ 与 $10.266100340538703\ \mathrm{m^3}$，较小三档均为 `null` | [等价路径包](../../integrations/rhino8/grasshopper/acceptance/equivalent_native_paths_v1/README.md)中的两份前置差集报告 |
| 材料先与开挖体求交再扣除 | 预裁剪用外体差交守恒及完整材料体积核对通过；前5段完成，零基第5段的最终差交仍均为 `null` | [材料预裁剪最终报告](../../integrations/rhino8/grasshopper/acceptance/equivalent_native_paths_v1/preclip-material-outer-conservation/report.json) |

上述最小对及逐对差交仍采用原守恒阈值：

$$
\left|V_{\mathrm{difference}}+V_{\mathrm{intersection}}-V_{\mathrm{source}}\right|\le\max\left(10^{-7}\ \mathrm{m^3},10^{-7}V_{\mathrm{source}}\right).
$$

GH自带组件曾返回25个有效闭合回填体且无警告，但合计为 $3280.850772762753\ \mathrm{m^3}$；独立参考为 $3140.4381133788556\ \mathrm{m^3}$，偏大 $140.412659383897\ \mathrm{m^3}$，实际未完整扣除管体。其差交守恒残差 $0.00036614050759453676\ \mathrm{m^3}$ 也超过该源体门槛。因此[该探针](../../integrations/rhino8/grasshopper/acceptance/native_boolean_probe_v1/probe-report.json)必须保持 `passed=false`，不能把“闭合且无报错”当作成功，不能把少扣管道的错量发布为 PASS，也不能用零量或参考数替代失败几何。

独立参考文件为 [native_curved_siphon.reference.json](../../integrations/rhino8/testcases/references/native_curved_siphon.reference.json)。其管体与材料交叠采用独立数值积分并提供收敛证据，未建立全局严格误差界；不得称为零误差解析真值。完整算例仍须沿用原输入中的体积绝对容差 $0.001\ \mathrm{m^3}$、断面相对容差 $0.005$ 及既有实体、归属、守恒和发布条件。

### 7.3 更高内核尚无本例通过证据

隔离解包的 Rhino `8.5.24072.13001` 能编译重放程序，但默认运行方式和单次 `/netfx` 均在 `RhinoCore` 初始化期间以退出码 `3` 结束，尚未执行任何几何操作。[8.5启动报告](../../integrations/rhino8/grasshopper/acceptance/native_curved_siphon_minimal_v1/rhino-8.5-startup-report.json)明确为 `startup_failed`，`geometry_operations_started=false`，几何结果为 `null`。已观察到的原生模块确实来自隔离8.5目录；启动原因尚未确定，不能把这次运行算成8.5布尔失败或通过，也不能据日志猜定是授权或某项必需依赖缺失。

官方 Rhino 8.7（SR7，`8.7.24134`）发布说明在2024-05-14列出 `RH-81627`，修复圆柱与修剪平面求交超出容差的问题，原条目为“Intersect: Out of tolerance between a cylinder and a trimmed plane”。这属于相关的曲面求交修复线索；本例使用完整空间轴线扫掠管与施工放样体，不能仅凭问题描述相近认定该修复已解决本例。官方说明没有替代本项目原始输入的重放证据。[McNeel官方SR7发布说明](https://discourse.mcneel.com/t/rhino-8-service-release-available/169739/8)

### 7.4 本轮保留 Rhino 8.1，保存以后复验条件

用户已明确选择“保留当前 Rhino 8.1”。本轮不升级现有 Rhino，不继续隔离8.5运行路线；交付与桌面重算继续使用当前8.1。原始完整空间曲管仍未通过，不能改变支持状态。隔离解包目录的清理请求被自动审批以 `blocked by policy` 拒绝，临时目录暂留，当前安装版本保持不变。

以下仅保存以后另行安排新内核复验时的技术条件，本轮不执行：在一个能够正常初始化的更高版本官方 Rhino 原生运行环境中，先对**同一最小失败对**运行包内 `replay.ps1`，再在最小对通过后运行**同一完整原始输入**。本次不下载、不安装、不提交或外发。

1. 将 `-RhinoSystem` 指向该环境完整 `System` 目录，`-OutputDirectory` 指向新的独立证据目录。先核对实际加载的 RhinoCommon、RhinoCore、opennurbs 与 rhcommon_c 路径、版本和摘要，确认没有混入8.1内核；保留输入执行前后哈希。启动失败则停止，登记运行不可用。
2. 最小对必须实际完成原生差交，输出有效闭合且朝外的实体，并通过原守恒阈值；退出码为零只代表探针执行完毕。未通过则保留失败报告，停止升级本例支持状态。
3. 仅最小对通过后，保持原26断面、25区间、完整轴线、管径、垫层、输入字节和现行阈值，重跑完整原始算例，并完成独立输入断面/数值参考、完整管体扣除、分项归属、整体守恒及最终发布校验。只有这一整链通过，才可将该原始算例改记为 PASS；最小对或相关官方修复单独通过均不够。


## 8. 最终验收范围与交付状态（2026-10-11）

本节作为本轮最新状态，保留前述中间失败与修复记录。用户明确保留当前 Rhino `8.1.23325.13001`，本轮没有升级。桌面交互流程已实际执行，最终同一统一构建的界面重算已返回 READY；新保存文件的独立审计和源码、构建、安装身份核对全部通过。本节桌面通过范围仅限明确的20米矩形明渠 TEST 工程。**原始空间曲管施工布尔仍失败，因此不能将本轮记为所有目标完全完成。**

### 8.1 已实际执行的桌面操作

主程序通过 `.venv/Scripts/pythonw.exe main.py` 启动，Rhino 使用中文封装工作台；以下操作已经通过实际窗口完成，不要求用户打开 Grasshopper 画布或填写内部连接路径。对应[桌面操作报告](../../integrations/rhino8/grasshopper/acceptance/desktop_20261011/desktop-ui-report.json)保存分步记录与截图；报告已更新为 `all_desktop_checks_passed=true` 且最终待办为空，空间曲管与独立EXE的未通过状态仍单独保留。

| 流程 | 实际观察结果 |
| --- | --- |
| 导入明确标注 TEST 的施工设计、选择地形、绑定选中的空间轴线 | 通过；桌面试验采用4点、2三角面地形及20米矩形明渠 |
| 首算、修改工作面、过期提示及重算 | 两侧工作面各由 $0.5\ \mathrm m$ 改为 $0.7\ \mathrm m$；旧成果变为过期，重算后更新 |
| 保存、关闭及恢复同一模型 | 通过；FileOpen 自动重开并重新连接工作台，保存的设计修订不因关闭文档增加 |
| 阶段显示、量表选行及定位 | 通过；开挖阶段显示、单行对应分段选择、工作台整建筑物定位分别核对 |
| $10\ \mathrm m$ 桩号剖切 | 通过；挖方、回填、填筑面积分别为 $5.49125$、$2.67125$、$1.435\ \mathrm{m^2}$ |
| Excel、三维DXF、完整ZIP工程包 | 已实际导出；ZIP通过界面重新导入后资源和数量保持 |
| 保存主工程与Rhino模型 | 已保存 `.qxproj` 与 `.3dm`；最终同构建重算后再次保存，并新导出 `TEST_最终验收工程包.zip` |

桌面初算挖方、回填、填筑、总填方依次为 $100.625$、$44.225$、$28.7$、$72.925\ \mathrm{m^3}$。修改工作面后依次为 $109.825$、$53.425$、$28.7$、$82.125\ \mathrm{m^3}$。这些数量来自明确的 TEST 工程，不能代表原始真实大地形工程或空间曲管全部可用。

### 8.2 最终源码的24基准及12真实分段验收

相关Python测试累计138个不同用例通过，包括51项界面、67项工作区、11项构建合同、4项资源路径及5项数量服务检查。这是多次相关测试运行的用例并集，不是同一次pytest运行；不将重复复测计入新增用例。

最终几何源码身份为 `CalculationEngine.cs=715b3b89d1825f873e6c8372a201af13be8f1c0815ec2d7549487f2ac565057d`、`NativeGeometry.cs=f620ddf684e056aea5b802b33d038bbc4b42ff94ea65dfce0e77a6f95cf9ab9b`。验收构建与随后安装构建可能因重新编译具有不同程序集摘要；不得把源码身份相同直接写成二进制摘要相同。

- [24个基准报告](../../integrations/rhino8/test_output/input_semantics_guard_final_v5/all-24-cases-report.json)全部通过，独立数量最大绝对差为 $7.493667908420321\times10^{-10}\ \mathrm{m^3}$。它由同一冻结运行器的5项基准及19项补充样本合并，冻结运行器摘要为 `bc9244c045a46c7298a7439528b3f57a5782134d736ecf9792a15a8f4841a071`；对应源码清单见[独立输入校核报告](../../integrations/rhino8/test_output/input_semantics_guard_final_v5/input-section-report.json)。
- 真实三类建筑物的[12段输入预检](../../integrations/rhino8/test_output/input_semantics_real_preflight_v1/preflight-report.json)全部通过；四个独立进程的累计墙钟为 $376.8174\ \mathrm s$。全部11638次剖切、88138个轮廓及15247699个点已导出并[独立回读](../../integrations/rhino8/test_output/input_semantics_real_preflight_v1/exported-loops-audit.json)。仅一圈的变换后闭合属性受浮点影响，原闭合前提成立、收尾距离为 $2.4009239046590833\times10^{-10}\ \mathrm m$，按既有截交距离补入收尾边后保留全部原坐标；未放宽奇偶性或面积检查。
- [真实三维分阶段组合报告](../../integrations/rhino8/test_output/input_semantics_real_composite_final/composite-acceptance.json)通过：12次正式输入校核入口的原生计量几何CRC、代理CRC、包围界、完整断面与剖切轴签名均严格匹配，16项三维工程量对照全部通过，最大绝对差为 $1.9237938886362826\times10^{-6}\ \mathrm{m^3}$；12行结果及实体闭合、拓扑、非负数量、独立断面和重叠归属标志均通过。

预检构造已独立只读比对：与正式 `CalculateFull` 使用同一地形读取、局部平移、断面及管轴变换、原生放样、原生管、开口空间占位、目标模式和原土裁剪。预检副本仅增加轮廓导出；实际三维副本在原校核入口逐项签名匹配后才复用已通过的预检参考量。生产源码不含这一测试参考缓存。本例12个域在正式入口全部匹配，但该探针不泛化为任意重叠公共域构造证明。

**上述12段是分阶段验收，不是一次完整未修改生产运行器的端到端性能测试。** 报告中的三维阶段 $228.9805\ \mathrm s$、签名阶段 $29.3049\ \mathrm s$ 及各阶段之和不能用作用户完整操作耗时，也不能据此判定历史500区间的完整性能门槛已通过。

### 8.3 同一最终构建的桌面重算与保存审计

最终统一构建后，主代理已在工作台实际点击重算并观察到 READY，任务身份为 `6268e85f4e434e93834462cf1380a766`；随后通过界面保存 `TEST_桌面联动.3dm`、主程序 `.qxproj`，并新导出 `TEST_最终验收工程包.zip`。截图为[Rhino最终同构建重算](../../integrations/rhino8/grasshopper/acceptance/desktop_20261011/rhino-final-same-build-calculation.png)与[主程序最终同构建导出](../../integrations/rhino8/grasshopper/acceptance/desktop_20261011/main-final-same-build-export.png)。

| 最终核对项 | 本次核对结果 |
| --- | --- |
| 新结果身份 | `35d19efb5b204303b7ebcb6aa47b13d7`，对应本次任务提交与发布事件 |
| 输入及模型摘要 | 输入 `99c7516091331b07a8685cc6b9c1b244fdcbac9b2f597cbdfa2ba82469dcc2af`；原生结果模型 `45c2f3e5402c8ff69ab9a9d31f30d8dc3a20fbc1babefd1296071a5fae58a5cc` |
| 桌面运行及源码、构建、安装来源 | [最终计算审计](../../integrations/rhino8/grasshopper/acceptance/desktop_20261011/final-desktop-calculation.json)17项全部通过；源码清单、共享构建、安装文件和本次实际运行器一致 |
| `.qxproj`、新ZIP、实时结果和冻结输入 | [最终保存资源审计](../../integrations/rhino8/grasshopper/acceptance/desktop_20261011/final-saved-artifacts-audit.json)9项全部通过；10处引用及3份唯一资源哈希有效，资源路径规范化后数量和冻结设计输入一致 |
| 新保存 `.3dm` 的发布清单及对象 | [最终保存模型审计](../../integrations/rhino8/grasshopper/acceptance/desktop_20261011/final-rhino-model-audit.json)11项全部通过；本次22个发布对象的身份集合、几何CRC及属性指纹逐个一致，读取前后文件字节不变 |
| 最终桌面结论 | 本20米矩形明渠 TEST 工程的封装界面流程、最终同构建重算及保存核验通过；不扩展至原始空间曲管或完整真实大地形性能 |

最终运行器 SHA-256 为 `195664547c2b9205159229a7587f57ba2e8ee0c1558384985916c22c74f23669`。最终保存的 `.qxproj` 为 `452d3bc1ae63f4cd10f944f3af8183f524996fda768cb3dc47eb1167477fa3b5`，`TEST_最终验收工程包.zip` 为 `ebe1475e1ae4bd91bf3457182ff0f89b94a8e6053f84976244d8333fb5c86f6b`，交互文档 `.3dm` 为 `c7f914503b2c39ec273ecf333cb27658a7bf8857429b00fbc6cf50c0040f4e06`。交互文档含历史与输入对象，因此其文件摘要与独立原生结果模型摘要不同；22个本次发布对象已分别核对。

上一轮 `8076574e8aec470f8fb23aeff0b3d932` 的审计均另存带结果身份的副本，中间资源路径失败与后续修复证据继续保留；当前三份最终审计均明确指向新结果，不以旧成果替代本次验证。

### 8.4 仍保留的边界

原始完整 `native_curved_siphon.json` 在当前8.1的施工布尔仍未通过，[最小失败对](../../integrations/rhino8/grasshopper/acceptance/native_curved_siphon_minimal_v1/README.md)可独立重放。曾由原生组件返回的错误回填 $3280.850772762753\ \mathrm{m^3}$ 会被新独立输入校核拒绝；这是错量拦截能力，不能等同曲管布尔修复。原输入、管径、垫层和验收阈值保持不变。

主程序独立EXE本轮尚未重新打包并完成启动验收；当前桌面证据来自工作区启动。500区间完整量算与性能未因24基准或12段分阶段验收而自动通过。隔离8.5运行路线已按用户要求停止，临时解包目录清理因自动审批 `blocked by policy` 拒绝而暂留；不绕过该拒绝。本轮未发版、提交或推送。

## 9. 空间曲管布尔的版本关联调查（2026-10-11）

### 9.1 调查结论与本次范围

用户要求先查明布尔失败与 Rhino 版本的关系，再决定是否自行更新到8.30或9 Beta；当前继续保留8.1，原始算例和校核标准不变。本次完成官方资料调查及现有8.1最小失败对的重新运行，没有更新 Rhino、修改生产代码或改变算例支持状态。

后续版本确实修复过与本例处于同一求交、分割环节的问题，版本对照有技术依据。但尚无同一最小实体对及完整原始算例在8.30或9 Beta的实际通过证据，不能认定8.1是唯一原因，也不能把升级写成确定修复。优先对照8.30；9 Beta作为后续候选，不能仅凭新功能宣传越过原验收条件。

### 9.2 官方证据与适用边界

以下链接于本次联网读取；表中日期使用官方帖子所示日期。

| 官方版本或记录 | 已确认内容 | 对本例的意义及限制 |
| --- | --- | --- |
| [8.7 / SR7，2024-05-14](https://discourse.mcneel.com/t/rhino-8-service-release-available/169739/8) | `RH-81627` 修复圆柱与修剪平面求交超出容差 | 涉及曲面和平面求交；本例是空间扫掠管，不能直接认定同一缺陷 |
| [8.9 / SR9，2024-07-16](https://discourse.mcneel.com/t/rhino-8-service-release-available/169739/12) | `RH-80968` 为布尔差集失败样例修复，`RH-80942` 为布尔并集只合并部分面修复 | 证明8.1之后仍有实体布尔修复；公开条目不足以匹配本例几何 |
| [8.14 / SR14，2024-12-11](https://discourse.mcneel.com/t/rhino-8-service-release-available/169739/17) | `RH-83968` 修复 Brep 与 Brep 的交线在接缝处翻转方向 | 比一般性能改进更接近本例的原生求交问题；尚未证明本例失败恰由接缝方向翻转触发 |
| [8.16 / SR16，2025-02-18](https://discourse.mcneel.com/t/rhino-8-service-release-available/169739/20) | `RH-49219` 修复求交不完整；`RH-19235` 修复未算出 Brep 交点；另有若干布尔并集修复 | 支持在较新8系列内核中重放原失败对；不代表所有不完整求交均已解决 |
| [8.30 / SR30，2026-04-14](https://discourse.mcneel.com/t/rhino-8-service-release-available/169739/39) | 官方发布版本为 `8.30.26103`；该次新增修复清单未列出专门针对本例的布尔或求交修复 | 选择8.30的依据是测试此前累计的8系列修复，不能称为本例指定修复版本 |
| [Rhino 9官方功能说明](https://docs.mcneel.com/rhino/9/help/en-us/commandlist/newinrhino9.htm)及[布尔开发者说明](https://discourse.mcneel.com/t/rhino-beta-feature-boolean-improvements/206029) | 包括跳过失败对象继续处理、并行求交、非流形部位分离；开发者说明多数布尔问题与求交有关 | 并行主要改变速度，部分成功不满足本例完整算量。2025年的开发者回复还区分旧SDK行为与计划提供的新接口；不能据此断言当前插件自动获得命令层全部新行为 |
| [McNeel对 `RH-97145` 的确认，2026-07-22](https://discourse.mcneel.com/t/createbooleandifference-silently-skips-in-rhino-8-correct-in-rhino-7/221105/2) | 官方人员在其说明的8.35和当时9 WIP中复现另一案例：差集闭合有效但漏扣，交集返回 `null`，并登记接缝附近缺失交线线索 | 说明版本号较新仍不能代替独立数量验证。该案例不是本项目输入，不能据此认定本例在8.30或9仍必然失败 |

本项目失败对调用 `Brep.CreateBooleanDifference`、`Brep.CreateBooleanIntersection` 和 `Brep.CreateBooleanSplit`。Rhino 8宣传中的网格布尔改进适用于另一类几何及API，不能拿来证明本例的 Brep 布尔已修复。原几何构造、调用与独立数量检查仍须分别核对。

### 9.3 本次8.1原生复现

在安装目录 `F:\Program Files\Rhino 8\System` 使用既有 `Replay.cs` 与 `replay.ps1` 重新运行同一 `minimal-pair.3dm`，证据保存于[本次重放报告](../../integrations/rhino8/grasshopper/acceptance/native_curved_siphon_minimal_v1/rhino-8.1-version-research-20261011/replay-report.json)。报告记录实际加载模块，运行版本仍为 `8.1.23325.13001`，原生诊断约耗时 $5.86\ \mathrm s$。这是独立原生进程复现，未进行新的桌面交互验收或完整算例重算。

| 线性容差（米） | 原生差集 | 原生交集 | 原生 BooleanSplit | 最小对通过 |
| --- | --- | --- | --- | --- |
| $10^{-3}$ | `null` | `null` | 空数组 | 否 |
| $10^{-4}$ | `null` | `null` | 空数组 | 否 |
| $10^{-5}$ | `null` | `null` | 空数组 | 否 |
| $10^{-6}$ | `null` | `null` | 空数组 | 否 |
| $10^{-7}$ | `null` | `null` | 空数组 | 否 |

输入两实体通过既有有效、闭合、朝外检查。原容差下原生表面分割仍返回含明确内部点和外部点的同一修剪面，因此不能将整面统一分类来代替缺失分割。有效闭合属性不等同于完整几何正确性，版本唯一因果仍待对照确认。

原始输入 SHA-256 为 `e8e367e76971b7b4ceb1f8fc7b2bcdf2a55273d7a84939ae36f7854d2ee2024f`；轴线为 `3b550428367c93849d9c8ac7101edee612f993167639ef067185db356c22b521`；最小失败对运行前后均为 `8fd596f8c7c1e9ebee5e2d3e57edac2d1d092f5e8fe1fbf43658a7d0610a2a03`，与第7节冻结记录一致。

守恒限值继续使用第7.2节既有规则。本最小对的限值为 $2.1671178168904604\times10^{-5}\ \mathrm{m^3}$，未放宽；`any_tolerance_passed=false`。原始输入、轴线、验收清单、几何源码、计算源码和重放源码的本次保护核对见[范围审计](../../integrations/rhino8/grasshopper/acceptance/native_curved_siphon_minimal_v1/rhino-8.1-version-research-20261011/scope-audit.json)。

### 9.4 新版对照的判断条件

用户决定并完成更新后，沿用第7.4节的两级复验：先运行同一最小失败对，再运行未改动的完整26断面、25区间算例。核对实际原生模块身份，保持同一输入、管径、垫层及原阈值；有界运行、独立数量检查和最终发布条件均不因版本变化而省略。

如果相同几何及判据在8.1失败、在新版通过，才形成该失败对的版本差异实证。最小对通过只允许进入完整算例复验；原始整例的全部检查通过后，才可以更新支持状态。当前只建立了对照依据，原始空间曲管布尔仍未解决。

## 10. Rhino 8.30 同一最小失败对复验（2026-10-12）

用户已将安装环境更新为 Rhino `8.30.26103.11001`，并明确要求先运行同一最小失败对，通过后再运行完整原始算例，保持原算例和校核标准不变。本次最小对仍未通过，因此按该条件停止在最小对阶段，**完整原始算例未运行**。这不能写成完整原始算例在8.30已实测失败或通过。

### 10.1 版本与对照条件

沿用未修改的 `Replay.cs` 和 `replay.ps1`，仅更换实际安装内核及独立证据输出目录。实际 `RhinoApp.Version` 为 `8.30.26103.11001`，RhinoCommon及四个核心模块 `RhinoLibrary.DLL`、`RhinoCore.DLL`、`opennurbs.dll`、`rhcommon_c.DLL` 均来自 `F:\Program Files\Rhino 8\System`。各已加载核心模块摘要与安装文件逐项一致，带版本资源的三个原生模块均为8.30，未混入8.1内核。核心模块指纹及版本条件见[版本对照报告](../../integrations/rhino8/grasshopper/acceptance/native_curved_siphon_minimal_v1/rhino-8.30-20261012/version-comparison.json)。

原始输入、轴线、验收清单、最小失败对、几何源码、计算源码及重放源码共7个文件与8.1基线逐项一致。最小实体对运行前后 SHA-256 均为 `8fd596f8c7c1e9ebee5e2d3e57edac2d1d092f5e8fe1fbf43658a7d0610a2a03`。原五档容差、源体体积、切割体体积和守恒限值也与8.1一致；本最小对守恒限值仍为 $2.1671178168904604\times10^{-5}\ \mathrm{m^3}$，没有放宽。

### 10.2 原生结果与结论

[8.30原始重放报告](../../integrations/rhino8/grasshopper/acceptance/native_curved_siphon_minimal_v1/rhino-8.30-20261012/replay-report.json)记录诊断耗时约 $8.25\ \mathrm s$。该耗时包含当前独立进程诊断，不作为布尔性能版本对比。

| 线性容差（米） | 8.30差集 | 8.30交集 | 8.30布尔分割 | 与8.1该档完整诊断行对比 |
| --- | --- | --- | --- | --- |
| $10^{-3}$ | `null` | `null` | 空数组 | 一致，未通过 |
| $10^{-4}$ | `null` | `null` | 空数组 | 一致，未通过 |
| $10^{-5}$ | `null` | `null` | 空数组 | 一致，未通过 |
| $10^{-6}$ | `null` | `null` | 空数组 | 一致，未通过 |
| $10^{-7}$ | `null` | `null` | 空数组 | 一致，未通过 |

普通表面分割仍存在同一修剪面含内部点和外部点的现象；原容差下内部采样点离切割体边界约 $0.012857800949\ \mathrm m$。五档的返回状态、分割数量和混合面诊断均与8.1记录一致，`any_tolerance_passed=false`。没有得到可供守恒校核的闭合差交结果，不能把失败输出当作零体积。

本次实证支持的结论是：**单纯从8.1升级至8.30没有解决这一固定最小失败对**。第9节的官方修复线索未在本失败对上表现为成功；仍不能凭版本号推断9 Beta必然解决。完整原始算例状态为 `not_run`，原因是未满足用户规定的前置通过条件。没有修改生产代码、算例或验收标准，没有运行新的桌面验收，也没有重编译或重新安装产品插件。

本次只保留原始报告、非空运行日志、逐项版本对照及[范围审计](../../integrations/rhino8/grasshopper/acceptance/native_curved_siphon_minimal_v1/rhino-8.30-20261012/scope-audit.json)。可由现有脚本重建的本次临时重放程序与空错误日志已清理；8.1历史证据保持不变。
