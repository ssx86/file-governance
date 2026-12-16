---
name: file-governance
description: Windows 磁盘空间、项目占用、缓存与增长诊断。使用本机 File Governance MCP 或 CLI，区分容量、活动和已核算的净增长。
---

# 磁盘诊断
1. 先调用 workspace_brief，再调用 growth_drivers。报告采样时段、五盘或当前可用卷的余量、采集缺口、跳过项和未完成的扫描。分区容量净变动与目录的两轮差值分开陈述。新建或修改事件和文件当前大小不能直接相加当净增长。
2. 对重点卷调用 diagnosis_evidence，root_id 用返回的 mountpoint。用 relative_path 在目录间下钻，结合 recent_changes、files_query、project_analysis_latest、tool_inventory_list 验证假设。硬链接按首次发现归属，移动可能改变归属。不要读文件正文、凭据、浏览器隐私数据或真实样本。
3. 查阅 analysis_note_list、recommendation_list 和 question_list。分开写事实、关联、推断、仍缺的证据。提供一次性操作、长期容量预算、影响、恢复和验证方法。旧记录只作线索，用户要求只读时不保存任何记录。
4. 写入分析笔记需附 evidence。不要把“可重建”当作“允许删除”。本机处置遵循固定计划、预演、申请、用户核对与手动执行。禁止代替用户批准，隔离不释放同盘空间。不要借其他工具绕过许可。
5. 服务只使用本机命名管道。用户可以随时运行 file-governance ui 打开原生窗口。应用掌握的数据留在本机，调用结果将交给所用会话平台。
