export function formatBytes(value?: number | null, digits = 1) {
  if (value === null || value === undefined || Number.isNaN(value)) return '未知'
  const sign = value < 0 ? '-' : ''
  let size = Math.abs(value)
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']
  let index = 0
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024
    index += 1
  }
  return `${sign}${size.toFixed(index === 0 ? 0 : digits)} ${units[index]}`
}

export function formatNumber(value?: number | null) {
  return new Intl.NumberFormat('zh-CN').format(value || 0)
}

export function formatDate(value?: string | null) {
  if (!value) return '尚未完成'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '时间未知'
  return new Intl.DateTimeFormat('zh-CN', {
    month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
  }).format(date)
}

export function fullDate(value?: string | null) {
  if (!value) return '尚未完成'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '时间未知'
  return new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' }).format(date)
}

export function fileDate(ns?: number | null) {
  if (!ns) return '未知'
  return fullDate(new Date(ns / 1_000_000).toISOString())
}

export function fileName(path: string) {
  return path === '.' ? '整个位置' : path.split('/').pop() || path
}

export function riskLabel(level: string) {
  return ({ normal: '空间充足', notice: '建议关注', elevated: '空间偏紧', critical: '需要尽快处理', unknown: '暂时无法判断' } as Record<string, string>)[level] || '暂时无法判断'
}

export function recommendationRiskLabel(value: string) {
  return ({ review: '需要确认', low: '风险较低', medium: '需要谨慎', high: '高风险', unknown: '尚未判断' } as Record<string, string>)[value] || '需要确认'
}

export function recoverabilityLabel(value: string) {
  return ({ recoverable: '可以恢复', depends_on_action: '能否恢复取决于处理方式', not_recoverable: '处理后无法恢复', unknown: '尚未判断' } as Record<string, string>)[value] || '能否恢复取决于处理方式'
}

export function statusLabel(status: string) {
  return ({
    queued: '等待开始', running: '正在进行', completed: '已完成', completed_with_errors: '部分完成',
    failed: '未完成', cancelled: '已停止', cancelled_safe: '已安全停止', partial_success: '部分完成',
  } as Record<string, string>)[status] || '状态待确认'
}

export function sourceLabel(source: string) {
  return ({ user: '由我确认', agent: '智能助手建议', tool: '工具分析', imported: '从文件导入' } as Record<string, string>)[source] || '其他来源'
}

export function importanceLabel(value: string) {
  return ({ high: '重要', normal: '一般', low: '不重要', unknown: '尚未判断' } as Record<string, string>)[value] || '尚未判断'
}

export function retentionLabel(value: string) {
  return ({
    keep: '长期保留', temporary: '只保留一段时间', review: '定期检查', delete_when_possible: '不再需要时可清理',
    unspecified: '尚未决定',
  } as Record<string, string>)[value] || '尚未决定'
}

export function sensitivityLabel(value: string) {
  return ({ high: '私密或敏感', normal: '普通', public: '可公开', unknown: '尚未判断' } as Record<string, string>)[value] || '尚未判断'
}
