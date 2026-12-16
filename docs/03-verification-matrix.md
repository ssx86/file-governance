# 需求—实现—验证追踪矩阵（交付验收版）

- 版本：1.0.0-delivery
- 状态：97 条需求均已有通过证据；Windows NTFS 同盘与真实第二磁盘跨盘移动、独立许可恢复均已完成实机验收。
- 最终自动化回归：128 项通过、0 项跳过，见 `evidence/redesign-tests.txt`。
- 证据约定：表内测试名均来自 `evidence/redesign-tests.txt`；“浏览器终验”指 `evidence/browser-final-checks.json`，本次重构检查见 `evidence/redesign-browser-checks.json` 及其列出的截图；冷启动、性能和发布包分别见对应 JSON 或日志。
- 规则：不得以“代码存在”代替验收；模拟跨盘测试不代替真实第二磁盘测试，未实测平台不宣称已实测。
- 第一轮整改：高风险需求的固定测试 ID、故障点和双重断言见本文件第 11 节及 `04-security-execution.md`。

## 1. 通用与持久化

| 需求 | 主要实现位置 | 计划验证 | 当前状态 |
|---|---|---|---|
| GEN-001 | 本地服务、Dashboard、作业执行器 | 关闭 Agent 的端到端场景 | 通过：浏览器独立完成回收、恢复与许可撤销；`browser-final-checks.json` |
| GEN-002 | Application Services、三个适配器 | CLI/MCP/API 契约一致性测试 | 通过：`test_local_server.py`、`test_cli.py`、`test_mcp.py` |
| GEN-003 | SQLite Repository | 重启持久化集成测试 | 通过：`test_project_causes_shared_planning_persistence_and_export`、`test_risk_settings_persist_merge_reset_and_reject_agent` |
| GEN-004 | Core 无网络依赖、API 回环绑定 | 依赖审查与网络行为检查 | 通过：回环与凭证契约测试；浏览器最近 100 条请求无意外失败或外部上传 |
| GEN-005 | Config、platformdirs、路径参数 | 不同数据目录冷启动测试、硬编码扫描 | 通过：全新数据目录离线冷启动，`cold-start.json` |
| GEN-006 | Migrations、SQLite 备份 | 升级、回滚、损坏备份测试 | 通过：`test_database_migrations.py` 全部真实旧库与双进程场景 |
| GEN-007 | MonitoringService、整盘自动登记与顺序扫描 | 合成双磁盘自动发现、自动扫描、停用保持与 CLI 非隐式监控测试 | 通过：`test_monitoring.py` 三项；真实浏览器首屏无添加位置或显示名称步骤 |
| GEN-008 | Capability Matrix、平台适配器、普通语言状态 | 逐平台/文件系统能力测试；未认证组合拒绝写操作且 UI 明示，无假成功 | 通过：`test_frontend_routes_and_capability_message`、Windows 安全 I/O 测试；未验收组合拒绝，其他平台未宣称实测 |

## 2. 扫描

| 需求 | 主要实现位置 | 计划验证 | 当前状态 |
|---|---|---|---|
| SCN-001 | Volume Service | Windows 实机磁盘列表与容量核对 | 通过：本机接口与冷启动总览返回真实磁盘；`test_scan_overview_directories_and_core_results_agree` |
| SCN-002 | Root Service、设置页 | 添加/禁用/删除配置端到端，原文件不变 | 通过：`test_remove_root_only_removes_configuration`；冷启动真实添加与扫描 |
| SCN-003 | Scanner、FileEntry | 合成文件元数据断言 | 通过：`test_scan_statistics_pagination_duplicates_and_growth` |
| SCN-004 | Exclusion Rules | glob、精确目录、保护目录和解释测试 | 通过：`test_glob_semantics`、`test_exclusion_explain_uses_most_specific` |
| SCN-005 | Scan Generation、增量扫描 | 中断恢复与退化重扫测试 | 通过：`test_scan_checkpoints.py` 四项复用、祖先失效、身份变化和中断场景 |
| SCN-006 | ScanError、覆盖质量 | 权限/消失/路径错误测试，失败目录非零误报检查 | 通过：扫描错误契约与浏览器“部分完成／2 项未读取”终验，真实重扫恢复 |
| SCN-007 | Job Service、扫描状态页 | 进度、取消、失败、耗时和错误计数测试 | 通过：取消扫描检查点测试；任务页四种宽度截图与浏览器终验 |
| SCN-008 | Path Policy、链接处理 | symlink/junction/循环/逃逸测试 | 通过：`test_junction_and_loop_are_recorded_without_following_or_escaping`；目标文件保持不变 |
| SCN-009 | Repository 查询、分页 UI | 大结果分页稳定性与前端内存检查 | 通过：`performance-million.json` 两页无重叠、单页 200 项且小于 256 KiB |
| SCN-010 | 元数据扫描、哈希作业分离 | 默认扫描不读正文；哈希作业审计检查 | 通过：`test_metadata_only_does_not_read_manifests_or_guess_cache`、`test_hash_confirm_duplicates_and_hardlinks` |

## 3. 分析与风险

| 需求 | 主要实现位置 | 计划验证 | 当前状态 |
|---|---|---|---|
| ANL-001 | Analytics Service | 合成目录大小、数量、类型汇总断言 | 通过：`test_scan_statistics_pagination_duplicates_and_growth`；硬链接按文件身份分组 |
| ANL-002 | Snapshot Service | 两次快照新增/删除/增长对比测试 | 通过：扫描增长测试与空间分析两次扫描对比 |
| ANL-003 | Risk Config | 全局与磁盘阈值覆盖边界测试 | 通过：`test_risk_settings_persist_merge_reset_and_reject_agent`、`test_risk_settings_require_single_use_confirmation` |
| ANL-004 | Risk Engine | 0/1/2 个快照均返回历史不足 | 通过：`test_zero_one_and_two_snapshots_never_predict` |
| ANL-005 | Trend Algorithm | 样本、窗口、速率、置信度及覆盖变化测试 | 通过：`test_risk.py` 手算斜率、零／负增长、不完整样本、置信度和同时间样本 |
| ANL-006 | Analytics Filters | 大/旧/增长对象参数化筛选测试 | 通过：目录／文件筛选、排序与增长接口契约及空间分析浏览器检查 |
| ANL-007 | Duplicate Engine | 同大小不同内容、同内容不同名、哈希失败测试 | 通过：`test_hash_confirm_duplicates_and_hardlinks`；不稳定或失败哈希不进入重复组 |
| ANL-008 | Plan Aggregator | 重叠候选仅计一次收益测试 | 通过：`test_hardlinks_release_only_after_all_names_are_selected`、`test_move_and_permanent_delete_report_realistic_space` |
| ANL-009 | Risk Result Schema | 每个风险等级的触发证据和数据质量断言 | 通过：`test_free_space_threshold_boundaries_and_reasons`、`test_linear_growth_matches_hand_calculation_and_forecast_risk` |
| ANL-010 | Cause Analysis、Project Aggregator | 混合项目/个人资料/缓存夹具验证成因、聚合关系及不确定状态；禁止仅凭名称作删除结论 | 通过：`test_planning.py` 项目归属、嵌套、损坏配置、未授权读取与不确定状态 |
| ANL-011 | Cache Planning Service、规划导出 | 多项目共享/独立缓存、版本与权限冲突、收益去重、步骤/验证/回退测试；不支持共享时不得给出共享建议 | 通过：共享规划、版本不兼容降级、导出与三入口一致性测试；治理规划页真实检查 |

## 4. Agent 治理

| 需求 | 主要实现位置 | 计划验证 | 当前状态 |
|---|---|---|---|
| AGT-001 | Folder Context Service | 上下文字段、样本上限和既有规则测试 | 通过：目录上下文接口与规划测试，样本有上限且不替 Agent 猜测用途 |
| AGT-002 | Folder Profiles、目录治理页 | 档案增改、重启保留测试 | 通过：`test_agent_and_user_provenance_and_question_flow`；独立数据目录迁移测试 |
| AGT-003 | Classification Events | tool/agent/user 来源与伪造用户确认拒绝测试 | 通过：Agent 伪造用户来源在服务层被拒绝；本机回答接口契约测试 |
| AGT-004 | Questions、回答接口 | Agent 提问→Dashboard 回答→档案更新测试 | 通过：`test_agent_and_user_provenance_and_question_flow`、本地接口确认测试 |
| AGT-005 | Question Policy | 已确认不重复问、冲突可重开测试 | 通过：已确认目录重复提问被拒绝，带重新评估原因可重开 |
| AGT-006 | Recommendation Schema/UI | 来源、时间、置信度、过期状态浏览器检查 | 通过：建议卡显示“工具分析”、生成时间、风险和恢复说明；`cleanup-recommendation-1440.png` |
| AGT-007 | MCP/CLI 治理读取接口 | 两个独立客户端延续同一状态测试 | 通过：CLI／MCP 真实调用和独立数据目录规则迁移契约 |
| AGT-008 | 目录治理与设置页 | 无 Agent 编辑档案和规则端到端 | 通过：本机目录治理、规则创建与重复许可页面流程；无 Agent 可编辑 |

## 5. 清理与恢复

| 需求 | 主要实现位置 | 计划验证 | 当前状态 |
|---|---|---|---|
| CLN-001 | Cleanup Plan Service | 计划字段、基线、摘要、有效期和证据测试 | 通过：`test_cleanup_plans.py` 完整扫描、重复目标、有效期和计划摘要场景 |
| CLN-002 | Plan Validator | dry-run 前后文件树哈希不变 | 通过：`test_dry_run_does_not_change_files_and_reports_ready` 及变化／冲突／空间不足参数场景 |
| CLN-003 | Move Executor | 同盘/跨目录、目标不足、冲突、复制失败保护测试 | 通过：同盘真实操作与协议故障测试；C→D 真实移动、D→C 独立许可恢复及权限保留实机通过，`real-cross-volume-tests.txt` |
| CLN-004 | Recycle/Quarantine Adapter | 回收能力与隔离回退、真实释放语义检查 | 通过：`test_quarantine_can_be_tested_executed_and_recovered`；79 B 文件真实回收恢复且同盘收益为 0 B |
| CLN-005 | Permanent Delete Policy | 无独立一次性授权拒绝、重复授权拒绝 | 通过：`test_permanent_delete_is_real_and_leaves_no_recovery_record`、许可范围与重放拒绝测试 |
| CLN-006 | Duplicate Plan | 未选保留项/哈希不完整拒绝执行 | 通过：仅稳定同哈希进入重复组并标记需保留选择；通用计划只处理明确勾选文件，未勾选项保留 |
| CLN-007 | Recovery Service | 移动/隔离恢复、冲突不覆盖、不可恢复说明 | 通过：移动／隔离／回收独立新许可恢复；冲突不覆盖；永久删除无恢复记录 |
| CLN-008 | Execution Validator | 授权/摘要/过期/状态/空间/锁/根边界逐项测试 | 通过：计划预演、许可篡改、过期、空间、路径、并发和旧令牌测试 |
| CLN-009 | FileAction/Audit | 操作前后数据库记录与真实文件树核对 | 通过：`test_execution_history_and_exports_include_item_results`；导出逐项解析与哈希核对 |
| CLN-010 | Job Coordinator | 长作业进度、取消检查点和取消后一致性测试 | 通过：执行前／中取消、跨盘复制取消及重复哈希取消，文件与许可台账一致 |
| CLN-011 | Job Result/UI | 部分成功、单项失败、重试计划测试 | 通过：源变化安全失败、逐项结果与部分完成页面；可重新生成计划，旧许可不复用 |
| CLN-012 | Space Result | 预计/逻辑/实际释放字段与磁盘复测核对 | 通过：硬链接与动作收益测试；浏览器明确同盘回收 0 B，不冒充释放 |

## 6. 授权

| 需求 | 主要实现位置 | 计划验证 | 当前状态 |
|---|---|---|---|
| AUT-001 | PlanGrant/RuleGrant/Repository | 单计划摘要与规则版本分模；范围、单次/累计上限、次数、时效和渠道测试 | 通过：`test_grants.py`、`test_rule_grants.py` 固定计划与规则版本／限额台账 |
| AUT-002 | 服务层主体能力、MCP 暴露、CLI 跳转 Dashboard | MCP/管道/PTY/HTTP 均不能批准或伪造用户来源，拒绝有审计 | 通过：`test_only_local_user_can_approve_and_scope_is_plain_language`、MCP 默认工具与本机接口契约 |
| AUT-003 | Dashboard 一次性 challenge 审批 | 完整范围展示、请求/展示摘要绑定、过期/重放/替换拒绝 | 通过：challenge 重放、跨请求、错误展示、范围篡改测试；浏览器逐项核对与 Esc 关闭 |
| AUT-004 | Persistent Grant + Executor | Agent 关闭后执行已批准计划 | 通过：真实浏览器独立批准、执行、恢复与任务记录，无需 Agent 会话 |
| AUT-005 | Grant State/Job Cancellation | 撤销后 GUI/CLI/MCP/运行中作业停止测试 | 通过：暂停／恢复／撤销与运行中停止；撤销后匹配请求 HTTP 403 |
| AUT-006 | Grant Validator | 越路径/动作/数量/字节/过期/摘要测试 | 通过：范围、动作、计划摘要、过期和单次／累计数量容量测试 |
| AUT-007 | Reusable Grant Policy | 可重复规则上限、时效和永久删除限制测试 | 通过：`test_rule_grant_rejects_personal_permanent_and_out_of_scope` 与真实限额消费测试 |
| AUT-008 | Rules Export | 导出包扫描确认无授权/恢复/秘密 | 通过：`test_rule_portability.py` 无绝对路径、无旧 ID、导入需新授权；泄漏路径拒绝导出 |
| AUT-009 | Grant Events | 全生命周期和拒绝原因审计断言 | 通过：批准、使用、暂停、撤销、过期、并发消费与拒绝场景均检查持久状态 |

## 7. 接口

| 需求 | 主要实现位置 | 计划验证 | 当前状态 |
|---|---|---|---|
| INT-001 | CLI 命令域 | 每个只读领域至少一个真实调用测试 | 通过：`test_cli_real_scan_and_json_contract`、规划、风险、规则迁移等真实 CLI 调用 |
| INT-002 | CLI Output Layer | JSON schema、分页、错误和退出码测试 | 通过：`test_cli_structured_error` 与 JSON 成功包装、分页契约 |
| INT-003 | MCP stdio Server | 真实 initialize/list_tools/call_tool 测试 | 通过：`test_real_mcp_stdio_handshake_and_calls` |
| INT-004 | Shared Services | CLI/MCP/API 核心字段一致性契约测试 | 通过：`test_scan_overview_directories_and_core_results_agree`、规划与规则跨入口契约 |
| INT-005 | MCP Execution Flag | 默认工具列表无执行；显式开启仍需授权 | 通过：MCP 工具列表与执行授权契约，批准工具始终不暴露 |
| INT-006 | Local API、前端客户端 | 网络面板与代码检查，前端无文件命令 | 通过：前端仅调用本地 API；浏览器 100 条网络记录与控制台终验 |
| INT-007 | API Security Middleware | 回环、无令牌、错 Origin、非 JSON 拒绝测试 | 通过：`test_local_service_rejects_missing_or_unsafe_credentials`；冷启动无凭证为 401 |
| INT-008 | Job Lock、事务 | 双入口并发同一计划和重叠路径测试 | 通过：两个真实进程竞争、重叠路径锁与旧 fencing token 测试 |
| INT-009 | Versioned Schemas/Errors | 契约快照、版本字段、稳定错误码测试 | 通过：CLI／MCP／API 版本字段和稳定错误码契约；规则包格式版本与摘要校验 |

## 8. Dashboard

| 需求 | 主要实现位置 | 计划验证 | 当前状态 |
|---|---|---|---|
| UI-001 | Overview Page | 真实浏览器总览字段与 API 数据核对、截图 | 通过：十个主要页面真实打开，总览与 API 数据一致，无静态资源缺失 |
| UI-002 | Space Analysis Page | 下钻、筛选、排序、快照对比端到端 | 通过：空间页下钻、筛选、排序、两次扫描比较与数据质量截图 |
| UI-003 | Cleanup Center | 选择→模拟→授权→执行→结果完整点击验证 | 通过：真实移动、回收、永久删除及恢复完整点击；前后 SHA-256 一致 |
| UI-004 | Folder Governance Page | 档案、分类、规则、问题真实增改 | 通过：目录档案、分类、规则和问题本机页面操作及持久化测试 |
| UI-005 | Jobs Page | 进度、失败、取消、单项错误和导出测试 | 通过：任务页四种宽度截图、逐项结果与真实 CSV／JSON 导出解析 |
| UI-006 | Recovery Page | 可恢复列表、冲突与恢复结果测试 | 通过：移动、隔离和回收恢复；原位置冲突不覆盖，前后内容一致 |
| UI-007 | Grants Page | 批准、暂停、撤销及使用记录测试 | 通过：`permissions-1440.png`、`permissions-375.png`；撤销后匹配 403 |
| UI-008 | Design System、全站 | 明暗主题关键页面截图与人工视觉检查 | 通过：统一设计样式、图表、明暗主题和关键截图人工检查 |
| UI-009 | Components/States | 键盘、焦点、对比度、reduced-motion 和动态状态检查 | 通过：键盘／焦点／Esc、减少动画样式、加载／空／错误／确认／部分完成状态检查 |
| UI-010 | 全站控件 | 死按钮静态检查＋逐路由真实点击 | 通过：十个主要页面逐路由点击；终验无 JS／console error 或意外失败请求 |
| UI-011 | Responsive Layout | 375px 核心流程及 768/1024/1440 布局检查 | 通过：375、768、1024、1440 像素无页面级横向溢出，窄屏授权可用 |
| UI-012 | Recommendation/Risk Components | 来源、风险、恢复性、时效和数据质量可辨认 | 通过：建议卡与扫描质量终验，显示普通语言来源、风险、恢复、时间和覆盖率 |
| UI-013 | 全站文案、图形化核心流程、错误映射 | 普通用户可用性检查；无 Agent/CLI 完成核心任务；默认界面技术术语扫描 | 通过：最终页面无原始内部状态；核心流程无 Agent／CLI 完成；普通用户手册同步更新 |
| UI-014 | Governance Planning Page | 真实项目夹具生成规划并核对成因、影响范围、收益、前提、步骤、验证与回退；375px 和普通用户文案检查 | 通过：真实项目夹具、共享／不兼容规划、导出和页面检查；未知状态使用中文说明 |

## 9. 迁移与交付

| 需求 | 主要实现位置 | 计划验证 | 当前状态 |
|---|---|---|---|
| POR-001 | Rule Pack Export/Import | 版本、摘要、预览、导入和错误格式测试 | 通过：匿名规则包、摘要、预览、导入、来源降级及 CLI／MCP 契约测试 |
| POR-002 | Path Mapping Import | 新数据目录重新映射，不复用旧绝对路径 | 通过：两个独立数据目录真实迁移；缺失／无效映射不写入，档案仍需确认 |
| POR-003 | 用户手册 | 按手册在干净环境复现安装与 Agent 接入 | 通过：按手册从 ZIP 运行安装脚本并冷启动；MCP 配置样例与真实握手测试 |
| POR-004 | 发布目录 | 文件清单、构建、测试、手册和配置样例检查 | 通过：`final-release-verify.txt` 必要文件、46 个依赖、逐文件 SHA-256 与测试令牌扫描 |
| POR-005 | Windows 启动器、跨平台命令 | Windows 双击/命令冷启动和等价命令检查 | 通过：压缩包内 `安装.cmd` 真实执行；安装后 CLI、扫描和图形入口验证 |

## 10. 非功能

| 需求 | 主要实现位置 | 计划验证 | 当前状态 |
|---|---|---|---|
| NFR-001 | Scanner 流式写库、分页、前端虚拟列表 | 大规模合成元数据测试与前端载荷检查 | 通过：百万条记录峰值 67.43 MiB；分页与首屏资源小于目标，见性能证据 |
| NFR-002 | Duplicate Candidate/Hash Job | 默认无全量哈希、候选过滤与取消测试 | 通过：仅同大小候选按需哈希；`test_duplicate_hash_honours_cancellation_checkpoint_without_changing_files` |
| NFR-003 | 扫描代次、事务、错误处理 | 中断/单文件错误/数据库完整性测试 | 通过：扫描检查点、中断、错误覆盖和冷启动 `integrity_check=ok` |
| NFR-004 | Path Policy、Grant Validator | `..`、链接、重解析点、根目录逃逸测试 | 通过：路径参数、源／目标父目录替换、根替换、目录联接与循环测试 |
| NFR-005 | Logging/Export | 日志与导出秘密扫描 | 通过：发布包测试令牌扫描、导出不含令牌、规则包含未映射绝对路径时拒绝 |
| NFR-006 | 分层项目结构、算法版本 | 架构依赖检查与 schema 契约检查 | 通过：核心／适配器／前端分离，算法与接口版本字段及跨入口契约测试 |
| NFR-007 | Tests Fixtures | 全套测试在临时目录真实文件系统运行；E2E 无 mock 文件系统且不依赖个人文件 | 通过：124 项真实临时目录测试；浏览器仅用 `.validation` 合成文件与数据库副本 |
| NFR-008 | DB Backup、FileAction Intent | 迁移故障和执行中断恢复测试 | 通过：迁移故障矩阵、真实进程跨盘窗口崩溃、意图不盲目重放与对账测试 |
| NFR-009 | 自动监控首屏与精简导航 | 首启直接查看所有磁盘、风险、空间去向和清理入口的真实浏览器检查 | 通过：主流程无添加位置、显示名称和问答阻断；高级功能集中在设置，见重构浏览器验收 |
| NFR-010 | Health/Diagnostics | 版本、数据路径、服务、覆盖、错误和作业核对 | 通过：`test_service_status_and_recycle_capability`；设置页与扫描数据质量终验 |
| NFR-011 | UI Copy、普通操作指南、进阶技术参考 | 非技术用户按手册完成核心流程；技术诊断可解释且默认折叠 | 通过：图形化核心流程、普通语言终验及两本分层手册；技术细节不进入默认操作步骤 |

## 11. 高风险场景固定验收契约

以下场景全部使用真实临时文件系统、真实 SQLite 和真实 OS 进程；禁止用 mock 文件系统、mock 执行器或前端固定结果替代。每个场景必须保存测试日志、执行前后文件树及哈希、数据库/审计摘录；UI 场景另存截图。

| 测试 ID | 关联需求 | Given / When | Then 精确断言 | 证据 |
|---|---|---|---|---|
| SEC-PATH-001 | SCN-008、CLN-003/005/007/008、NFR-004、GEN-008 | 在校验与操作间替换源、源父目录、目标父目录、授权根，覆盖链接和挂载变化 | 根外及未授权替换对象哈希均不变；实际操作文件身份必须等于已核验身份；返回 PATH_ESCAPE/SOURCE_CHANGED/ROOT_CHANGED；无成功动作；通用 POSIX 破坏性操作和无安全能力组合必须 SAFE_IO_UNSUPPORTED | 竞争注入日志、对象身份/哈希、能力矩阵、file_actions |
| SEC-IO-002 | CLN-003/007/010/011、NFR-002/008、AUT-009 | 在移动每状态前后杀进程，注入复制、文件/目录 flush、发布、源删除失败；覆盖 ADS/ACL/xattr/resource fork/稀疏属性和未知附加数据 | 任意时刻至少一个完整可定位副本；缺目录同步能力不得删源；full_fidelity 的所有支持附加数据一致，未知/不可复制类别默认拒绝；content_only 必须单独授权并列明丢失类别 | 每故障点文件树/哈希、附加数据清单、同步能力、状态历史、对账日志 |
| SEC-AUTH-003 | AGT-003/004、AUT-002/003、INT-007、POR-001 | MCP/管道/PTY/HTTP 重放、challenge 重放/过期/展示后替换、伪造 user 来源 | 服务层拒绝；不生成用户事件或有效授权；拒绝审计完整；同 UID 威胁边界在手册明示 | 各入口响应、grant_events、数据库计数 |
| SEC-GRANT-004 | AUT-001/006/007/009、CLN-008/011 | 同规则不同计划、规则升级、部分失败重试、两进程消费最后额度、崩溃对账 | 旧规则版本拒绝；累计项数/字节/次数不超限；同一项目不重复记账；仅无变更预留可释放 | 台账事务日志、并发结果、文件动作 |
| SEC-LOCK-005 | AUT-005、CLN-008、INT-008 | 两真实 OS 进程竞争同计划、祖先/子目录、源目标交叉；模拟旧进程恢复和撤销 | 仅一个有效执行者；旧 token 不能开始/提交；当前不可中断项有明确终态；后续项停止 | 进程屏障日志、锁表、token、作业/文件树 |
| SEC-LINK-006 | ANL-001/007/008、CLN-004/006/012、UI-006 | 硬链接、哈希期间写入、同/跨盘隔离、回收站不可用/仅手工恢复 | 重复和收益按文件身份；不稳定哈希剔除；源/目标卷变化分开；恢复能力文案准确 | 文件身份、前后哈希、卷余量、UI 截图 |
| SEC-DB-007 | GEN-006、NFR-008 | 每旧版夹具升级；双进程启动；备份后写入、旧进程检查后等待、迁移中写入、失败后并发写入、备份损坏、磁盘不足、降级 | 要么完整升级要么 live 旧库不变可读；已提交写入不丢；旧版本不能写新库；失败不得用早期备份覆盖较新 live；备份可打开且 integrity_check 通过 | 门控/事务顺序日志、数据库 checksum、完整性结果、迁移与恢复审计 |
| E2E-CONTRACT-008 | GEN-002、INT-002/003/004/005/009 | 同一成功、部分失败、分页和作业场景分别经 CLI/MCP/API 调用 | 核心数据、稳定错误码、分页游标和状态一致；默认 MCP 无执行/批准能力 | 三入口原始输出、schema 校验、MCP 握手 |
| E2E-UI-009 | UI-003/005/006/007/009/013、NFR-011 | 真实后端驱动锁冲突、撤销、中断、待核对、回收不可用、部分覆盖、过期快照和普通用户流程 | 页面状态与后端一致；无死按钮；默认无内部术语；普通用户可理解后果与下一步；键盘/对比度通过 | 每状态截图、控制台/axe、文案检查、点击记录 |
| E2E-COLD-010 | POR-003/004/005、NFR-007 | 干净检出、全新数据目录，按手册一条命令运行质量门 | 不访问个人测试夹具外文件；关键测试不可跳过；缺证据即失败；新电脑不导入旧授权 | 冷启动日志、访问根列表、测试退出码、交付清单 |
| SCAN-CHECKPOINT-011 | SCN-005、NFR-003 | 检查点完成后新增/删除/重命名/修改元数据；目录完成前后、快照发布前中断；日志溢出/回绕；修改配置/根身份 | 无可信变化证据不得跳过重新枚举；变化目录及祖先失效；旧条目不静默复用；部分代次不作基线；同元数据正文变化仅由后续哈希发现 | 指纹/检查点表、变化日志状态、快照状态、重扫日志 |
| ANL-NUMERIC-012 | ANL-004/005 | 固定直线、零/负增长、异常点、同时间、短跨度和配置变化数值夹具 | 样本/跨度/斜率/截距/R²/置信度与手算一致；不足不预测 | 数值快照、手算期望、算法输出 |
| PERF-MILLION-013 | NFR-001/002、SCN-009 | 生成至少 1,000,000 条记录并分页/首屏加载 | 峰值 RSS≤512MiB 目标有实测；单页≤200/≤256KiB 目标；首屏≤1MiB 目标；无全量哈希/清单 | RSS/响应大小/构建传输测量、查询计划 |
| PLAN-PROJECT-014 | ANL-010/011、SCN-006/010、GEN-002 | 同名非项目、损坏/伪造清单、嵌套项目、monorepo、多生态、越界工作区、权限不足、未允许配置读取、句柄身份替换 | 不错误合并；未允许不读正文；打开后身份不符不读字节；每项归属和不确定原因可追踪；CLI/MCP/API 核心报告一致 | 读取审计、证据模型、句柄检查日志、三入口报告 |
| PLAN-CACHE-015 | ANL-008/010/011、UI-014 | 混合缓存、同工具不同版本/架构/权限/文件系统、共享目录被多项目引用、硬链接/重叠根/跨卷、切换及回退故障 | 共享和清理资格独立；未知一律仅检查；逐卷收益去重且纯设置为零；步骤含单项目验证和恢复原配置；普通用户文案不夸大 | 兼容性矩阵、逐卷手算、故障注入、规划页截图与导出摘要 |

## 12. 独立评审判定规则

评审者必须：

1. 阅读 `01-requirements.md`、`02-architecture.md` 和本矩阵。
2. 检查全部 97 条需求是否有唯一、明确、可实现的归属和验证方式；新增 ANL-010/011、UI-014 须做针对性独立复核。
3. 检查是否遗漏用户此前提出的 CLI、MCP、跨 Agent、跨电脑、精美 GUI、独立执行、真实清理移动和手册。
4. 重点审查文件安全、授权防伪、并发、恢复、冷启动、数据规模和前端真实性。
5. 输出 `PASS` 或 `FAIL`；任何 blocker/high 问题均为 `FAIL`。
6. 对每条问题给出编号、严重级别、对应需求、原因、具体整改建议和验证方法。
7. 不得因为“后续再优化”而放行会造成数据丢失、越权、虚假成功或核心功能缺失的问题。
8. 整改后由独立评审者复核，通过后才允许进入具体实施。
