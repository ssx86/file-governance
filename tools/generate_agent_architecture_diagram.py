from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "Noto Sans CJK SC", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False

OUT = Path(__file__).resolve().parents[1] / "docs" / "assets" / "agent-centric-architecture.png"
OUT.parent.mkdir(parents=True, exist_ok=True)
fig, ax = plt.subplots(figsize=(14, 8), dpi=160)
fig.patch.set_facecolor("#f5f7f3")
ax.set_facecolor("#f5f7f3")
ax.set_xlim(0, 14)
ax.set_ylim(0, 8)
ax.axis("off")

def box(x, y, w, h, title, body, color, text="#17281f"):
    patch = FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.04,rounding_size=0.16", linewidth=1.2, edgecolor=color, facecolor=color)
    ax.add_patch(patch)
    ax.text(x + 0.25, y + h - 0.42, title, fontsize=15, weight="bold", color=text, va="top")
    ax.text(x + 0.25, y + h - 0.95, body, fontsize=10.5, color=text, va="top", linespacing=1.65)

def arrow(x1, y1, x2, y2):
    ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle="-|>", mutation_scale=16, linewidth=1.6, color="#658471"))

ax.text(7, 7.55, "File Governance：以 Agent 会话为工作台", ha="center", fontsize=22, weight="bold", color="#123c31")
ax.text(7, 7.08, "软件提供事实与安全动作，Skill 提供诊断方法，用户保留最终决定", ha="center", fontsize=11.5, color="#63776c")
box(0.7, 4.75, 3.3, 1.65, "任意 Agent 会话", "发现持续变满的原因\n追问用途与取舍\n形成系统性治理方案", "#dfeee2")
box(5.1, 4.75, 3.3, 1.65, "随附 Agent Skill", "触发诊断 · 选择证据\n区分事实与假设\n保存结论 · 引导授权", "#e5eee9")
box(9.7, 4.5, 3.6, 2.15, "本机软件 + MCP／CLI", "持续采集 · 数据质量\n增长去重 · 工具探测\n异步任务 · 安全执行\n跨会话资产 · 审计恢复", "#cfe3d5")
box(9.7, 1.25, 3.6, 1.6, "伴侣页面", "连接与 Skill\n采集状态 · 授权\n任务进度 · 恢复", "#edf1eb")
box(0.7, 1.25, 7.4, 1.6, "本机数据与动作边界", "SQLite 证据资产   ·   文件元数据基线   ·   增量事件   ·   工具配置\n固定计划与预演   ·   本机授权   ·   不覆盖、不越界、可恢复", "#e9eee7")
arrow(4.05, 5.58, 5.02, 5.58)
arrow(8.45, 5.58, 9.62, 5.58)
arrow(11.5, 4.42, 11.5, 2.95)
arrow(9.62, 2.05, 8.2, 2.05)
ax.text(7, 0.55, "默认只读 · 不读取文件正文 · 真实操作必须固定计划、预演和本机许可", ha="center", fontsize=11.5, weight="bold", color="#36634b")
plt.savefig(OUT, bbox_inches="tight", facecolor=fig.get_facecolor())
print(OUT)
