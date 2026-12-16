# File Governance

版本：0.2.0

本地优先的文件与磁盘管理工具。软件自动收集所有可用磁盘的文件信息，通过 MCP 或 CLI 把事实交给会话助手；随附的会话技能引导助手找出项目、依赖、构建产物和缓存持续占满磁盘的原因，并形成一次性处理与长期治理方案。

图形界面是会话与本机服务之间的伴侣：用于复制连接配置、下载会话技能、查看采集状态、批准操作、查看任务和恢复文件。普通用户不需要添加磁盘、填写显示名称或先学习复杂报表。

## 安装与启动

- **[下载 Windows 安装包（推荐）](https://github.com/ssx86/file-governance/releases/latest/download/File-Governance-Setup.exe)**：已自带 Python 和全部组件，不需要预装开发环境，也不需要管理员权限。
- **[下载 Windows 离线组件压缩包](https://github.com/ssx86/file-governance/releases/latest/download/File-Governance-0.2.0-windows-x64-py312.zip)**：完整解压后双击 `安装.cmd`，适用于 Windows x64、Python 3.12 x64。
- **[阅读普通用户使用指南](docs/06-user-guide.md)**。
- 手动安装时，双击下载的 `File-Governance-Setup.exe`。
- **其他 Python 环境**：安装 `dist/python/file_governance-0.2.0-py3-none-any.whl`，然后运行 `file-governance ui`。

启动后会自动发现所有可用磁盘，记录容量并在后台检查文件名称、大小、修改时间和目录结构。默认不读取文件正文，不联网，不修改原始文件。

## 在会话中使用

1. 打开本机页面的“会话与采集”。
2. 点击“复制连接配置”，添加到支持 MCP 的助手。浏览器不允许自动复制时，页面会显示可手动复制的文本框。
3. 点击“下载会话技能”，解压后按助手的技能加载规则安装；也可让助手读取 MCP 资源 `skill://file-governance/SKILL.md`。
4. 把首页的开场问题发给助手：先检查数据是否足够，再分析持续变满的原因，不要清理文件。
5. 助手会结合增长贡献、项目线索、工具缓存位置和你的回答给出系统方案，并保存可供后续会话复核的记录。

也可以使用 CLI：

```bash
file-governance workspace brief
file-governance workspace growth
file-governance collection status
file-governance skill install "D:\agent-skills"
file-governance mcp serve
```

## 真实文件处理

任何移动、隔离、回收或永久删除都必须经过固定计划、安全预演和本机用户许可。MCP 永远不能批准自己的申请；批准也不会自动执行，仍需明确开始处理。一次性许可只能用于指定计划，明确缓存规则可以设置有次数和容量上限的重复许可。

恢复会生成新的计划并要求新的许可。永久删除不能通过本工具恢复。同盘移动或隔离只改变位置，不会释放磁盘空间。

## 文档

- `docs/06-user-guide.md`：普通用户使用指南。
- `docs/07-technical-reference.md`：CLI、MCP、Skill、数据库和故障诊断。
- `docs/08-verification-summary.md`：本版本实际验收结果与限制。
- `docs/09-agent-first-blueprint.md`：会话中心产品设计。
- `mcp-config.example.json`：通用 MCP 接入示例；实际安装路径以本机页面生成的配置为准。

## 构建与验证

```bash
python -m pytest -q
cd ui && npm ci && npm run lint && npm run build
python tools/build_release.py
python tools/verify_release.py
python tools/build_windows_installer.py
```

发布脚本生成通用 wheel、Windows 离线压缩包、文件校验值和发布清单。安装包脚本生成自带运行环境、支持普通用户安装与卸载的 `File-Governance-Setup.exe`。交付文件不包含测试数据、个人文件或测试令牌。

## 当前边界

Windows 是完整文件操作的目标平台；macOS 与 Linux 当前只用于扫描、分析、规划和导出。跨电脑复用的是软件、Skill 和匿名化规则，不包括旧电脑的许可、访问令牌或文件索引。实际验收结果以 `docs/08-verification-summary.md` 为准。
