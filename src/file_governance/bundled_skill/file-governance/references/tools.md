# 会话工具选择

## 首次诊断

- `workspace_brief`：风险、采集质量、最新检查、增长、问题、建议和旧结论。
- `collection_start`：后台启动完整检查，返回持久任务编号。
- `job_get` / `job_cancel`：查看或停止后台任务。
- `growth_drivers`：比较两次检查，返回去重贡献者和子证据。
- `diagnosis_evidence`：一个位置的事实、关联、推断提示和缺失信息。

## 按需下钻

- `directories_query` / `files_query` / `folder_context`：客观目录与文件统计。
- `recent_changes`：近期新增、修改、移动和删除活动；不是净增长。
- `tool_inventory_refresh` / `tool_inventory_list`：只读探测 pnpm、npm、uv、pip、Docker。
- `project_analysis_start` / `project_analysis_latest`：项目工作区证据。清单正文读取必须取得当前会话明确同意。
- `question_create` / `question_list` / `question_answer_in_conversation`：保存关键问题与用户的会话回答。
- `folder_record_context`：保存 Agent 推断或用户确认的用途和保留策略。
- `analysis_note_save` / `analysis_note_list`：保存事实、假设、用户解释、结论和验证。
- `recommendation_save` / `recommendation_list`：保存分层治理建议。

## 数据限制

- `insufficient_history` 时没有增长排名，只能描述当前占用。
- `comparable=false` 时不能将差值作为严格增长结论。
- 事件数、修改次数与净增长字节不是同一指标。
- 文件名项目识别不代表已读取项目配置。
- 工具不存在或探测失败互不影响；未知就明确写未知。
- 逻辑文件大小、分配空间和虚拟磁盘实际占用不是同一概念。

## 动作接口

只有用户要求真实处理时才进入 `actions.md` 的流程。执行工具可能默认不显示；即使显示，也必须使用本机用户已授予的固定许可。
