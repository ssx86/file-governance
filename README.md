# File Governance

Windows x64 磁盘工作台。Rust、Win32、SQLite。可直接使用窗口，也可以让 Codex 经 MCP 读取同一份结果。无浏览器、WebView、HTTP 服务、Python 或 Node 运行时。

[下载 Windows 安装程序](https://github.com/ssx86/file-governance/releases/latest/download/File-Governance-Setup.exe) · [版本、便携包和 SHA256](https://github.com/ssx86/file-governance/releases/latest) · [源代码及验证记录](https://github.com/ssx86/file-governance/tree/main) · [交互设计与技术指标](https://github.com/ssx86/file-governance/blob/main/design.md)

## 先找到增长原因

1. 安装后打开 **File Governance Native**，或解压便携包，双击 `FileGovernance.exe`。默认定位使用率最高的分区。扫描在后台进行，可以立即看容量。
2. **磁盘概览** 中选择磁盘，按占用逐层打开目录。切换到大文件可查看本盘已发现的前 80 个至少 16 MiB 的文件，点击打开所在目录。上下键或滚轮翻动，左右键换盘，Tab 与 Enter 选择，Esc 返回，F5 刷新。
3. **增长分析** 中的分区净变化比较最近一小时内的可用空间样本。首次启动观察期较短。近期变化线索只累加能测出的文件逻辑字节差，首次修改、改名、删除等可能缺失。文件大小、活动次数、目录差值和分区净变化不可相加。来源标签按路径匹配，不能证明写入进程。
4. **扫描任务** 中查看已核算的文件数、跳过项和记录缺口。对已完成的分区点重新检查。完成两轮才有目录差值。后台每六小时发起新一轮，重扫期间保留上一轮的目录。检查期间发生的写入、跳过项和硬链接归属可能改变差值。暂停扫描后仍记录活动，重新启动时自动继续。
5. **会话与设置** 提供 MCP 配置和诊断问题。关闭窗口后仍会采集，选择完全退出才会保存进度并停止。CLI、MCP 或再次打开窗口会按需启动引擎。开始新的助手会话后使用新的 MCP 配置。

## 数据和边界

启动时枚举有盘符的本机固定盘和可用移动盘。更换磁盘后请完全退出再启动。只查目录项与文件元数据，跳过重解析点。采集不读取文件正文，不上传，调用助手时返回的路径等会交给所用会话平台。索引包含私有路径、笔记、问题和计划，应保存在仅自己可访问的目录。默认位于当前用户 LocalAppData 下的 File Governance 目录。可在首次启动前指定环境变量 `FILE_GOVERNANCE_DATA_DIR` 为独立目录，三个入口须使用相同路径。该目录整体排除在文件统计与活动监听外，仍影响操作系统容量。

原生库位于该目录内的 `native-v3\storage.sqlite`。不读取或改写旧版数据库，不沿用旧许可。升级前请先退出旧版及旧 MCP 客户端，再切换快捷方式和命令。需要回退时完全退出新版，启用 [v0.2.0](https://github.com/ssx86/file-governance/releases/tag/v0.2.0) 与原数据目录。卸载新版保留索引和用户自行配置的 MCP。

目录核算按分配空间，硬链接归属首次发现的路径。权限、卷元数据、瞬时写入、跳过项和稀疏文件会造成差异。目录索引保留前六层，约六万个目录后仅继续保留顶层两级。实时文件列表可通过 CLI 或 MCP 继续查。每盘保留两轮结果和最多 512 条近期活动。容量每 5 秒检查，每 30 秒记录，最多 2880 个样本。工作量大的机械硬盘可能需要数小时。

## 命令与助手

在便携目录或 `%LOCALAPPDATA%\Programs\File Governance Native` 打开 PowerShell。

```powershell
.\file-governance.exe status
.\file-governance.exe detail C:
.\file-governance.exe growth C:
.\file-governance.exe collection start C:
.\file-governance.exe pause
.\file-governance.exe resume
.\file-governance.exe ui
.\file-governance.exe skill install "D:\agent-skills"
.\file-governance.exe mcp serve
```

运行 `--help` 列出工具，使用 `query <工具名> <JSON>` 传参。助手先读 `skill://file-governance/SKILL.md`，再调用 `workspace_brief` 和 `growth_drivers`。本机引擎通过用户命名管道通信，MCP 使用 stdio。配置可在原生窗口复制。不要公开包含私有目录的诊断输出。

## 操作许可与恢复

本版只提供单个普通文件在原目录改名隔离和恢复，**不会腾出空间**。隔离可能令关联软件失效。禁止自动批准，不对真实文件自动执行。拒绝重解析点、硬链接、部分受保护路径、目标冲突及身份变化。不能抵御拥有相同系统权限并可直接修改本机文件或数据库的恶意程序。

1. 助手通过 `cleanup_plan_create` 提交卷和相对路径，取得固定 plan_id。执行 `cleanup_plan_dry_run`，再用 `authorization_request_create` 提交申请。
2. 用户在会话与设置内核对申请，分别确认许可与执行。任一环节可拒绝。若源文件身份变化，需重新建计划。
3. `recovery_list` 查看隔离记录，`recovery_create_plan` 使用原计划编号发起恢复，仍需预演和确认。中断时状态若为 executing，先按计划列出的原位置与目标人工核对，禁止重放。目标存在时不会覆盖。

本次为原生重构，MCP 参数和响应有变化。历史重复文件内容校验、批量跨盘移动、回收站或永久删除、重复许可和旧版规则执行没有迁入。历史材料保留在 v0.2.0 标签，当前主线仅维护原生入口。开发与复测见 [AGENTS.md](https://github.com/ssx86/file-governance/blob/main/AGENTS.md)。
