# Rhino 8 联动协议 v1

本文件是本轮插件、Python 服务和工作区的共同实现合同。Rhino 原生网格、曲线、放样、布尔和体积接口为几何执行方；Python 管理输入、任务、复核及发布。

## 发现和认证

发现文件为 UTF-8 JSON：protocol_version="1.0"，url，token，session_id，project_id，resource_root。只在本机使用，不进入项目导出和日志。

HTTP 仅监听 127.0.0.1 随机端口。所有请求通过 Authorization: Bearer 加发现文件内的 token；JSON Content-Type 为 application/json。

所有路径资源位于 resource_root 下，采用 SHA-256；外部 DWG 源路径只能作为用户主动选择的 terrain_import 命令参数，不接受任意远程文件读取请求。

## HTTP

| 方法/路径 | 输入 | 返回与作用 |
|---|---|---|
| POST /v1/hello | client_id, document_id, document_serial, rhino_version, capabilities | session_id, project_id, protocol_version；绑定当前文档 |
| GET /v1/commands?client_id=... | 可选 after 序号 | commands 数组，每项 command_id, sequence, type, payload；待确认命令会重复，插件须幂等 |
| POST /v1/ack | command_id, client_id, status, message | 确认命令；只表示收到/完成，不代替模型提交确认 |
| POST /v1/terrain | terrain 对象及 client_id, document_id | 校验并接收地形快照，增加地形修订 |
| POST /v1/progress | job_id, input_hash, progress, message, phase | 更新运行状态，允许 progress 为空 |
| POST /v1/result | job_id, input_hash, result 对象 | 校验数量/资源/快照后持久化 PREPARED，并发 commit 命令 |
| POST /v1/committed | job_id, commit_id, result_id, geometry_hash, document_id | 核对提交意图后持久化正式结果，READY，并发 publish 命令 |
| POST /v1/failure | job_id(可空), code, message | 显式失败；不发布半套结果 |
| POST /v1/event | event 类型、asset_id/role/station 等数据 | 选中事件、文档或模型变化、地形查询返回等 |
| GET /v1/status | 无 | 当前连接、任务状态与最新事件 |

插件收到 HTTP 409 时不能继续提交旧快照。重复 result/committed/ack 须安全幂等。断连后再次 hello，未完成命令按 command_id 恢复；主程序取消或输入改变会使旧结果失效。

`document_id` 写入 Rhino 文档的持久属性。重开文档后的 hello 可带 `published_result`，包含 result_id、input_hash、geometry_hash、document_id、object_count 和 geometry_verified。插件须实际核对发布对象的完整集合及各对象持久几何指纹，才能发送 geometry_verified=true；主程序再与历史结果和当前输入指纹比较，相同才恢复 READY。资源存在内容哈希时，输入指纹不纳入其绝对存放路径，因此工程搬迁不改变设计身份。

## 命令

type 使用以下精确名称：

- terrain_select：选取 Rhino 地形对象；payload 可带 boundary、holes（三维闭合点列）。
- terrain_import：读取指定 source_path，使用专用空文档，不保存覆盖源文件；可带 layer_names。大型图纸须先提供走廊子集，不宣称插件已经实现任意图纸的自动走廊裁剪。
- sample_terrain：对 points_xy 查询现有计算网，返回 event="terrain_samples"，含 request_id、points_xyz 和缺失索引。
- calculate：payload 包含 job_id, input_hash, snapshot_path, snapshot_sha256, result_dir。
- cancel：payload 包含 job_id。
- commit：payload 包含 job_id, commit_id, result_id, input_hash, geometry_hash。
- publish：同上，表示主程序已持久化发布。
- rollback：同上，恢复上一版对象集。
- select：payload 包含 asset_id，可选 segment_id。
- show_stage：payload 包含 role（all/terrain/structure/cut/backfill/embankment）。
- section：payload 包含 station，可选 asset_id。
- export_dxf：从指定已发布 model_path 和 model_sha256 导出三维 DXF；原生导出后回传文件与结果身份，不以当前参数重算。
- axis_select：为 asset_id 选择 Rhino 原生空间轴线，输出原生采样与曲线资源，供冻结快照使用。
- open_workbench：激活绑定文档的中文 Rhino 挖填工作台。

插件不得自行从文件修改水力参数。terrain_import/terrain_select/sample_terrain 结果没有自动改变设计高程的含义；测试高程由主程序明确应用测试参数。

`calculate` 在独立本机 Rhino 原生计算进程中执行；运行器及其源代码摘要纳入插件构建清单。参数只传递已经验证的本地资源路径、冻结任务及绑定文档身份。插件监听原生进度、检查退出码、读取唯一结果；取消结束该任务进程。几何计算不修改 Rhino 交互文档。

`commit` 在一个文档撤销记录内添加新对象、隐藏旧发布对象并显示已提交对象；只有原生添加及对象身份检查完成后才确认 committed。`publish` 写入正式对象状态与持久发布指纹；`rollback` 删除本次暂存对象并恢复上一版。仅操作 owner_plugin 和 project_id 匹配的对象。

`axis_select` 返回 event="axis_bound"，包含 asset_id、alignment；后者含 source="rhino_curve"、native_curve_path、native_curve_sha256、native_curve_id、native_samples、elevation_reference 和 sampling。native_samples 逐项记录真实 station、origin、tangent 与 vertical_slope。多管原生资源另以 native_pipe_curves 的 path、sha256、curve_id 保存，不用猜测的侧移折线替代曲管。

## 数据

snapshot 包含 schema_version="1.0", project_id, project_generation, snapshot_id, input_hash, revisions, coordinate_reference, terrain, assets, settings。

terrain 包含 terrain_id, geometry_hash, mesh_path（JSON 顶点/三角面）, vertex_count, face_count, bounds, source, unit_system, local_origin, document_id。mesh_path 必须位于 resource_root，JSON 键为 vertices（三维数组）、faces（三顶点整数索引数组），可含 constraints、boundary、holes。计算和显示使用这一份冻结拓扑。

每个 asset 至少包含 asset_id, name, kind, section_type, station_start, station_end, alignment, section, construction, source, test_only。alignment/section/construction/geometry_sections 的细则由 contracts.py 与 construction_templates.py 定义；不把水位作为渠底高程。全部长度为米。

result 包含：

- result_id, input_hash, geometry_hash, document_id, model_path（3DM）, model_sha256, created_at，units="m"。
- processed_asset_ids：本次已处理的全部启用对象，包含最终零体积对象；不得漏项或重复。
- rows，每项 asset_id, segment_id, participants, name, station_start, station_end, cut_volume, backfill_volume, embankment_volume, fill_volume, ref_cut_volume, ref_backfill_volume, ref_embankment_volume, ref_fill_volume, geometry_ids, validation_status, diagnostics。
- totals，分别 cut_volume, backfill_volume, embankment_volume, fill_volume。
- validation，包含 closed_solids, nonnegative_volumes, topology_valid, section_check_passed, overlap_resolved, diagnostics。
- performance，记录 terrain/geometry/check/commit 等实际耗时与规模。

主程序发布时追加 calculation_input 与 test_only，记录计算时的完整输入和测试用途；历史导出不得读取当前编辑状态覆盖这两个字段。工程保存、搬迁、qxearth 打包均包含历史输入引用的地形与原生轴线资源。

圆形等原生构造的计量对象可以是 Brep，geometry_ids 必须对应 3DM 和 Rhino 文档中的稳定对象身份；剖切同时支持 Brep 与 Mesh。闭合 Brep 的显示网格不得作为无条件布尔后备对象；用于布尔的网格另须验证闭合性、流形及朝向。隐藏对象仍包含在对象集合、几何指纹、量算和恢复校验中。

数量须为有限非负值，fill_volume 必须等于 backfill_volume 与 embankment_volume 之和。公共单元有独立 segment_id 和 participants，全线汇总按独有单元和公共单元各计一次。不可用净量掩盖挖填差异。

正式结果为 READY 的前提是验证通过、资源哈希匹配、模型提交确认和结果原子持久化都完成。旧版结果可查看，但过期、模型丢失或文档不匹配时不得显示为当前有效。

## 封装工作台与内部 Grasshopper（2026-10-11）

终端用户只操作主程序或 Rhino 的 `QxEarthwork` 中文工作台；Grasshopper 为内部可复用实现，不要求用户打开画布、连接电池、填写发现文件路径或复制建筑物 ID。`EmbeddedWorkbench` 在内存中持有隐藏 GH 文档，固定绑定创建时的 Rhino 文档；切换模型标签不会自动迁移工程，关闭文档释放会话。主程序状态仍是当前成果是否有效的唯一依据。

`POST /v1/action` 继续使用同一 Bearer 认证与客户端身份，请求含 `action` 和 `data`。允许的动作仅为 terrain、axis、calculate、cancel、show_stage、select、section。涉及建筑物的请求必须引用当前工程既有 asset_id，阶段和剖切桩号分别按白名单和有限数值校验。网络线程只排入 ui_action 事件；Qt 主线程按原有选择、来源校验与计算方法处理，调用 complete_ui_action 回传 ui_action_result 及中文 message。事件按序号只消费一次，不因状态重复轮询而重复发起计算。

`GET /v1/status` 增加 project_id、design_revision、project_generation 和 assets 摘要；建筑物摘要含名称、类型、启用状态、起止桩号、高程含义、采样设置及是否已绑定原生轴线。状态输出剔除凭据，不返回认证令牌。计算启动前的异步错误也回传工作台消息。

活动会话索引位于 `%LOCALAPPDATA%/CanalHydraulics/earthwork/active-session.json`，仅记录 discovery_path 和 project_id。关闭或恢复工程时，只清理仍属于自身会话的指针。普通用户不接触该文件。主程序包同时携带 RHP、GHA、原生执行器及摘要清单；缺少或混用旧组件时拒绝构建。

隐藏工作台同时比较发现文件内容摘要；主程序在原路径创建新 session_id、端口或凭据时重新握手，不复用旧客户端。新版客户端 hello 声明 exclusive_session=true，已有该类客户端在线时拒绝另一客户端抢占。`POST /v1/disconnect` 必须带当前 client_id，立即释放会话并取消其未完成任务，保留已发布成果为断开状态。主程序启动按钮对仍在启动的 Rhino 进程去重。

开发者电池发送轴线时额外记录 expected_design_revision 与 expected_project_generation，只有两者仍与当前工程相同才应用，防止生成期间的用户编辑被覆盖。开发 GH 定义不作为终端产品入口，也不绕过冻结任务、原生数量校验或两阶段发布。
