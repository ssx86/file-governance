# File Governance 进阶与技术参考

版本：0.2.0

本文面向需要自动化、跨电脑复用、Agent 接入或故障诊断的用户。普通日常使用只需阅读《普通用户使用指南》。

## 1. 架构与职责

同一套本地核心服务由三个入口复用：

- **本机伴侣页面**：生成连接配置、下载 Skill、显示采集状态、授权、任务、恢复和设置。
- **CLI**：命令行与非交互自动化，支持普通文本和 JSON 输出。
- **MCP**：通过标准输入输出向不同 Agent 提供同一组事实、诊断记录、固定计划和安全动作。

软件负责扫描、统计、变化去重、工具白名单探测、持久化、计划预演和真实文件操作。Agent 负责语义分析、关联解释、追问和系统规划。随附 Skill 固定这一诊断流程，避免只给大文件清单或把目录名称当成根因。

扫描、目录档案、用户回答、分析笔记、建议、规则、许可和任务状态都保存在同一个本机 SQLite 数据库中。CLI、MCP 和页面不是三套独立数据。

## 2. 安装与运行环境

### Windows 独立安装程序

`File-Governance-Setup.exe` 面向 64 位 Windows，内含 Python 3.12 运行时和全部依赖，不需要预装 Python，也不需要管理员权限。默认位置为 `%LOCALAPPDATA%\Programs\File Governance`。

安装目录中的 `file-governance.cmd` 可供 CLI、Agent 或其他自动化使用。桌面和开始菜单用于启动；开始菜单另提供退出和卸载。卸载保留默认数据目录。

### Windows 离线组件压缩包

备用包适用于 Windows x64、Python 3.12 x64。解压后运行 `安装.cmd`，会在包目录内创建 `.venv` 并离线安装 0.2.0 wheel。CLI 为 `.venv\Scripts\file-governance.exe`。

### 其他 Python 环境

要求 Python 3.11 或更高版本：

```bash
python -m pip install file_governance-0.2.0-py3-none-any.whl
file-governance version
file-governance ui
```

macOS 与 Linux 可安装同一 wheel，但当前仅用于扫描、分析、规划和导出。

## 3. 数据目录与启动参数

默认数据目录由 `platformdirs` 决定，Windows 通常为：

```text
%LOCALAPPDATA%\File Governance\File Governance
```

主要内容：

- `governance.db`：管理数据库；
- `backups/`：数据库升级前的已校验备份；
- `exports/`：服务生成的导出；
- `locks/`：迁移与执行锁。

指定独立数据目录：

```bash
file-governance --data-dir "D:\fg-data" workspace brief
```

PowerShell 环境变量示例：

```powershell
$env:FILE_GOVERNANCE_DATA_DIR = "D:\fg-data"
file-governance workspace brief
```

`--data-dir` 必须放在子命令之前。换电脑后必须重新扫描、核对路径并授权，不能指望旧许可直接生效。

## 4. 自动采集与数据质量

图形界面启动后自动登记所有可用磁盘，每 5 分钟记录容量，每 6 小时检查文件信息是否需要更新，多磁盘顺序扫描。已停用或移除的位置不会因自动登记而重新启用。退出应用后停止监控。

安装 watchdog 时优先使用系统文件变化通知；不可用或启动失败时明确降级为定期完整检查。通知事件只表示活动，不等于净增长。完整检查会比较两个快照、重置已修复的变化缺口并记录校准时间。

扫描默认只读取元数据，不读取文件正文。不会进入符号链接、目录联接或其他重解析点指向的位置。扫描状态包含完成状态、读取覆盖率、错误数量和限制说明。

CLI、MCP 调用不会隐式启动图形界面的持续监控线程，但可以显式启动后台完整检查：

```bash
file-governance collection status
file-governance collection start
file-governance collection start --root-id <root_id>
file-governance job show <job_id>
```

`collection start` 返回持久任务编号，进程重连后仍可查询。后台任务可以请求安全取消：

```bash
file-governance job cancel <job_id>
```

## 5. 会话诊断 CLI

```bash
# 工作台：磁盘风险、采集质量、增长线索、工具事实、问题和已有分析
file-governance workspace brief

# 父子目录去重后的增长与减少贡献者
file-governance workspace growth
file-governance workspace growth --root-id <root_id> --limit 30

# 指定位置的完整证据包：统计、增长、项目、工具、活动、档案和未知项
file-governance workspace evidence <root_id> --path "项目A/node_modules"

# 按需查询目录和文件元数据
file-governance analyze directories <root_id> --limit 100
file-governance analyze files <root_id> --min-bytes 104857600

# 只读探测 pnpm、npm、uv、pip 和 Docker；参数数组执行，不经过 shell
file-governance tools refresh
file-governance tools list

# 项目与缓存规划；只有明确允许时才读取支持的清单正文
file-governance planning analyze <root_id>
file-governance planning analyze <root_id> --read-project-config
file-governance planning show <root_id>

# 问题和会话回答；回答不代表文件操作许可
file-governance question list --root-id <root_id>
file-governance question answer <question_id> "这个项目仍在使用" --note "需要保留当前版本"
```

机器可读输出：

```bash
file-governance --format json workspace brief
file-governance --format json workspace evidence <root_id> --path "项目A"
```

成功响应使用统一 `ok` 包装，错误包含稳定错误码、中文消息和是否可重试。常见退出码：2 为参数错误，3 为未找到，4 为权限／许可／版本拒绝，5 为状态冲突或安全执行拒绝。

## 6. 随附 Skill

查看入口：

```bash
file-governance skill show
```

安装到技能目录：

```bash
file-governance skill install "D:\agent-skills"
```

如果目标本身名为 `file-governance`，直接复制到该目录；否则在其中创建 `file-governance` 子目录。为避免覆盖已有修改，目标已存在时会拒绝。

Skill 包含：

```text
file-governance/
  SKILL.md
  references/
    tools.md
    diagnosis.md
    cache-planning.md
    actions.md
  evals/
    scenarios.json
```

也可通过 MCP 资源读取，无需单独复制：

- `skill://file-governance/SKILL.md`
- `skill://file-governance/references/{name}`

Skill 要求 Agent 依次检查工作台、数据质量、增长贡献、项目／工具证据、多个解释、关键追问、系统方案和验证记录。项目清单正文读取必须由当前会话用户明确同意；真实文件操作仍走固定计划和本机许可。

## 7. MCP 接入

启动：

```bash
file-governance mcp serve
```

通用配置：

```json
{
  "mcpServers": {
    "file-governance": {
      "command": "file-governance",
      "args": ["mcp", "serve"]
    }
  }
}
```

实际部署优先复制本机页面生成的配置。Windows 独立安装可使用 `file-governance.cmd` 的绝对路径；备用安装可使用 `.venv\Scripts\file-governance.exe`。独立数据目录的全局参数放在 `mcp` 之前：

```json
{
  "mcpServers": {
    "file-governance": {
      "command": "C:\\tools\\File-Governance\\file-governance.cmd",
      "args": ["--data-dir", "D:\\fg-data", "mcp", "serve"]
    }
  }
}
```

### 主要只读与规划工具

| 工具 | 用途 |
| --- | --- |
| `workspace_brief` | 会话诊断工作台与数据质量 |
| `collection_start/status` | 启动或查看完整检查 |
| `growth_drivers` | 去重后的空间变化贡献者 |
| `diagnosis_evidence` | 指定位置的完整证据包 |
| `recent_changes` | 文件活动记录；不代表净增长 |
| `directories_query/files_query` | 分页目录和文件元数据 |
| `folder_context` | 文件类型、文件名样例和目录档案 |
| `project_analysis_start/latest` | 后台项目分析及最近报告 |
| `tool_inventory_refresh/list` | 开发工具与缓存位置事实 |
| `analysis_note_save/list` | 跨会话事实、假设、解释、结论和验证 |
| `question_create/list` | 保存和读取关键问题 |
| `question_answer_in_conversation` | 保存当前会话用户回答 |
| `folder_record_context` | 保存目录用途与保留要求 |
| `recommendation_save/list` | 保存和读取正式治理建议 |
| `job_get/job_cancel` | 查询或安全取消后台任务 |

### 计划与许可工具

- `cleanup_plan_create/get/dry_run`：生成、核对和预演固定计划，不修改文件。
- `authorization_request_create/get`：提交或查看本机许可申请。
- `recovery_list/create_plan`：查看恢复记录并生成独立恢复计划。

MCP **不存在** `approve_grant`、批准挑战或许可状态修改工具。Agent 不能自行批准，也不能通过参数伪造本机用户许可。

默认不暴露执行工具。显式开放：

```bash
file-governance mcp serve --enable-execution
```

此时仅增加 `cleanup_plan_execute(plan_id, grant_id)`，仍要求本机用户已经批准的固定许可。开放工具不等于开放授权。

另提供资源 `file-governance://workspace/brief`，便于支持资源的客户端直接读取工作台。

## 8. 固定计划、执行与恢复

CLI 计划示例：

```bash
file-governance plan create <root_id> --items "[{\"relative_path\":\"cache/a.bin\",\"action\":\"move\",\"destination_root_id\":\"<destination_root_id>\",\"destination_path\":\"archive/a.bin\"}]"
file-governance plan dry-run <plan_id>
file-governance grant request <plan_id> --reason "已核对测试缓存"
file-governance grant review
```

`grant review` 只打开本机许可页面。CLI、MCP 和 PTY 均不能代替页面批准。批准后仍需明确执行：

```bash
file-governance plan execute <plan_id> <grant_id>
```

许可绑定计划摘要、范围、动作、次数和有效期。执行前重新预演；源身份、根身份、目标、空间或许可状态变化都会停止。一次性许可不能重复消费。

恢复：

```bash
file-governance recovery list
file-governance recovery create-plan <recovery_id>
file-governance grant request <recovery_plan_id>
file-governance grant review
file-governance plan execute <recovery_plan_id> <new_grant_id>
```

可恢复回收区复用用户选择并通过安全测试的隔离位置，不写入系统回收站，也不会在回收不可用时降级为永久删除。永久删除没有本工具恢复记录。

缓存规则可设置次数、期限、单次和累计数量／容量上限，仅允许移动或隔离。每次仍须选择文件、生成计划并预演；规则变化、暂停、撤销、到期或超限均拒绝。

## 9. 跨电脑规则包

规则包用于复用目录用途、保留策略和缓存规则，不携带旧电脑绝对路径、本机位置 ID、规则 ID、授权许可、访问令牌或实际文件索引。

```bash
file-governance rule export "D:\exports\rules.json"
file-governance rule import "D:\exports\rules.json"
file-governance rule import "D:\exports\rules.json" --mapping '{"location_1":"root_本机ID"}'
```

第一次导入只预览所需的 `required_mappings`。先在新电脑添加并启用对应位置，再按本机 ID 映射。导入内容标记为外部导入，目录档案仍为未确认，真实操作必须重新扫描和授权。

## 10. 本地 API 与隐私边界

页面 API 只接受回环地址、同源页面和正确 Bearer 令牌。跨站来源、缺少令牌、查询字符串令牌、非 JSON 写入和过大请求会被拒绝。服务不开放交互式 API 文档，不应通过代理暴露到局域网或公网。

扫描结果保存在本机。Agent 只会收到当前会话实际调用的数据；其后续隐私范围取决于所用助手平台。访问令牌用于降低其他网页驱动的风险，不是操作系统级隔离，不能抵御同一用户账户下的任意恶意进程。

默认不读取正文。项目配置分析只覆盖支持的清单白名单，并需要当前会话明确许可；重复内容核对是另一项独立正文读取动作，不会因扫描或项目分析自动发生。

## 11. 数据库升级

- 当前数据库结构版本为 7；`0007_agent_first.sql` 增加采集状态、变化事件、工具事实和跨会话分析笔记。
- 数据库只前向迁移，升级前创建并校验备份，再在一个事务中执行迁移。
- 旧进程不能写入已升级的新库；高版本数据库不能被低版本程序写入。
- 失败时保留现场和备份，不用早期备份自动覆盖较新的活动数据库。

排障时先复制整个数据目录，不要在没有备份时手工删除迁移记录或修改 `PRAGMA user_version`。

## 12. 文件安全语义

Windows NTFS 写操作使用文件句柄绑定身份，执行前复核源、源父目录、目标父目录和根身份。目标采用不覆盖语义；路径逃逸、链接替换、源变化和许可变化均拒绝。

跨盘移动使用排他临时副本、双向 SHA-256、属性／时间／权限复核、不覆盖发布、最后删除源和目录同步。任一中断点必须保留至少一个完整可定位副本，启动时不会盲目重放。

同盘移动或隔离的实际释放空间为零。永久删除和跨盘移动的预计收益按文件身份与硬链接去重，不把多个名称重复计算为多份空间。

## 13. 验证与源码结构

```bash
python -m pytest -q
cd ui
npm ci
npm run lint
npm run build
```

```text
src/file_governance/
  core/          路径、磁盘、Windows 安全 I/O
  data/          SQLite、事务、迁移与审计
  services/      采集、诊断、工具探测、Skill、许可、执行与恢复
  adapters/      CLI、MCP、本机服务
  bundled_skill/ 随附标准 Skill 与评测场景
  web_static/    打包后的伴侣页面
ui/              React 页面源码
tests/           单元、契约、集成、并发与真实进程测试
docs/            需求、设计、安全、手册与验证证据
```

本版本的实际验收结果和限制以 `docs/08-verification-summary.md` 及 `docs/evidence/agent-first-*` 为准。
