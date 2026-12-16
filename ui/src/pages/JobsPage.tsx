import { useCallback, useEffect, useState } from 'react'
import { CheckCircle2, Clock3, Download, FileSearch, ListChecks, RefreshCw, ScanSearch, Square, XCircle } from 'lucide-react'
import { toast } from 'sonner'
import type { ExecutionJob, Job } from '../types'
import { api, jsonBody } from '../lib/api'
import { formatDate, formatNumber, statusLabel } from '../lib/format'
import { Button, Card, EmptyState, Meter, Pill } from '../components/common'

function jobIcon(type: string) {
  if (type === 'scan') return ScanSearch
  if (type === 'duplicate_hash') return FileSearch
  return ListChecks
}

const executionStatus: Record<string, string> = {
  queued: '等待开始', running: '正在处理', cancelling: '正在安全停止', completed: '全部完成',
  partial_success: '部分完成', failed: '未处理', cancelled_safe: '已安全停止',
  needs_reconciliation: '需要核对，已停止操作', interrupted: '任务中断，需要核对',
}
const actionStatus: Record<string, string> = {
  done: '已完成', failed_safe: '未处理', needs_reconciliation: '需要核对', not_started: '未开始',
  validated: '等待处理', intent_committed: '正在处理', cancelled_safe: '已停止',
}
const actionName: Record<string, string> = { move: '移动', quarantine: '隔离', recycle: '移入可恢复回收区', delete_permanently: '永久删除' }
type ExportFile = { file_name: string; media_type: string; content: string }

export default function JobsPage() {
  const [jobs, setJobs] = useState<Job[]>([])
  const [executionJobs, setExecutionJobs] = useState<ExecutionJob[]>([])
  const [loading, setLoading] = useState(true)
  const [exporting, setExporting] = useState('')
  const load = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true)
    try {
      const [jobData, executionData] = await Promise.all([
        api<Job[]>('/jobs?limit=200'), api<ExecutionJob[]>('/execution-jobs?limit=100'),
      ])
      setJobs(jobData.filter((job) => job.job_type !== 'cleanup'))
      setExecutionJobs(executionData)
    } catch (reason) {
      if (!quiet) toast.error(reason instanceof Error ? reason.message : '读取任务记录失败。')
    } finally {
      setLoading(false)
    }
  }, [])
  useEffect(() => {
    void load()
    const timer = window.setInterval(() => { void load(true) }, 2000)
    return () => window.clearInterval(timer)
  }, [load])

  const cancel = async (job: Job) => {
    if (!window.confirm('要在安全位置停止这个任务吗？已经完成的统计会保留。')) return
    try {
      await api(`/jobs/${job.id}/cancel`, { method: 'POST', ...jsonBody() })
      toast.success('已请求停止任务')
      await load(true)
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '无法停止任务。')
    }
  }

  const exportRecord = async (job: ExecutionJob, format: 'json' | 'csv') => {
    setExporting(`${job.id}-${format}`)
    try {
      const file = await api<ExportFile>(`/execution-jobs/${job.id}/export?format=${format}`)
      const url = URL.createObjectURL(new Blob([file.content], { type: file.media_type }))
      const link = document.createElement('a')
      link.href = url
      link.download = file.file_name
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
      toast.success(format === 'csv' ? '表格记录已导出' : '完整记录已导出')
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '记录未能导出。')
    } finally {
      setExporting('')
    }
  }

  return <div className="space-y-6">
    <div className="flex items-center justify-between gap-3"><p className="text-sm text-slate-500">扫描、核对和文件操作都会留下记录。</p><Button variant="secondary" size="small" onClick={() => void load()}><RefreshCw className="h-4 w-4" />刷新</Button></div>

    <section aria-labelledby="execution-history-title">
      <div className="mb-4"><h2 id="execution-history-title" className="text-lg font-semibold text-slate-950 dark:text-white">文件处理记录</h2><p className="mt-1 text-sm text-slate-500">查看每个文件的实际结果，或下载记录留存</p></div>
      {loading ? <Card><div className="p-12 text-center text-sm text-slate-400">正在读取处理记录…</div></Card> : executionJobs.length ? <div className="space-y-4">{executionJobs.map((job) => {
        const failed = ['failed', 'needs_reconciliation', 'interrupted'].includes(job.status)
        const active = ['queued', 'running', 'cancelling'].includes(job.status)
        return <Card key={job.id} className="p-5 sm:p-6">
          <div className="flex flex-col justify-between gap-4 lg:flex-row lg:items-start"><div className="min-w-0"><div className="flex flex-wrap items-center gap-2"><h3 className="font-medium text-slate-900 dark:text-white">处理 {job.total_items} 个文件</h3><Pill tone={failed ? 'rose' : job.status === 'partial_success' ? 'amber' : active ? 'blue' : 'teal'}>{executionStatus[job.status] || '状态待确认'}</Pill></div><p className="mt-2 text-sm text-slate-500">{job.result.message || '正在核对并处理选定文件'}</p><p className="mt-2 flex items-center gap-1 text-xs text-slate-400"><Clock3 className="h-3 w-3" />{formatDate(job.created_at)} · 已记录 {job.processed_items} / {job.total_items} 项</p></div><div className="flex shrink-0 flex-wrap gap-2"><Button variant="secondary" size="small" loading={exporting === `${job.id}-csv`} onClick={() => void exportRecord(job, 'csv')}><Download className="h-4 w-4" />导出表格</Button><Button variant="ghost" size="small" loading={exporting === `${job.id}-json`} onClick={() => void exportRecord(job, 'json')}>导出完整记录</Button></div></div>
          {active && <div className="mt-4"><Meter value={job.progress || 0} label="处理进度" /></div>}
          {job.error_summary && <p className="mt-3 flex items-start gap-2 text-sm leading-6 text-rose-600"><XCircle className="mt-1 h-4 w-4 shrink-0" />{job.error_summary}</p>}
          <details className="mt-4 rounded-xl border border-slate-100 p-3 dark:border-slate-800"><summary className="min-h-11 cursor-pointer select-none py-2 text-sm font-medium text-teal-700 outline-none focus:ring-2 focus:ring-teal-600 dark:text-teal-300">查看每个文件的结果</summary><ul className="mt-2 space-y-2">{job.actions.map((action) => <li key={action.id} className="rounded-lg bg-slate-50 p-3 dark:bg-slate-800"><div className="flex flex-col justify-between gap-2 sm:flex-row"><span className="min-w-0 break-all text-sm text-slate-700 dark:text-slate-200">{actionName[action.action] || '其他处理'}：{action.source_path}</span><Pill tone={action.state === 'done' ? 'teal' : action.state === 'needs_reconciliation' ? 'rose' : 'slate'}>{actionStatus[action.state] || '状态待确认'}</Pill></div>{action.destination_path && <p className="mt-2 break-all text-xs text-slate-400">现在位于：{action.destination_path}</p>}{action.error_message && <p className="mt-2 text-sm text-amber-700 dark:text-amber-300">{action.error_message}</p>}</li>)}</ul></details>
        </Card>
      })}</div> : <Card><EmptyState icon={<ListChecks className="h-6 w-6" />} title="还没有文件处理记录" description="完成移动、隔离或永久删除后，可以在这里逐项核对和导出。" /></Card>}
    </section>

    <section aria-labelledby="general-history-title">
      <div className="mb-4"><h2 id="general-history-title" className="text-lg font-semibold text-slate-950 dark:text-white">扫描与核对记录</h2></div>
      <Card>
        {loading ? <div className="p-12 text-center text-sm text-slate-400">正在读取任务记录…</div> : jobs.length ? <div className="divide-y divide-slate-100 dark:divide-slate-800">{jobs.map((job) => {
          const Icon = jobIcon(job.job_type)
          const active = job.status === 'running' || job.status === 'queued'
          const failed = job.status === 'failed'
          const partial = job.status === 'completed_with_errors' || job.status === 'partial_success'
          return <div key={job.id} className="p-5 sm:p-6"><div className="flex items-start gap-4"><div className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ${failed ? 'bg-rose-50 text-rose-600 dark:bg-rose-950' : active ? 'bg-blue-50 text-blue-600 dark:bg-blue-950' : 'bg-teal-50 text-teal-600 dark:bg-teal-950'}`}><Icon className="h-5 w-5" /></div><div className="min-w-0 flex-1"><div className="flex flex-wrap items-center gap-2"><h3 className="font-medium text-slate-900 dark:text-white">{job.job_type === 'scan' ? '扫描文件夹' : job.job_type === 'duplicate_hash' ? '核对重复内容' : '文件管理任务'}</h3><Pill tone={failed ? 'rose' : partial ? 'amber' : active ? 'blue' : 'teal'}>{active && <RefreshCw className="h-3 w-3 animate-spin" />}{statusLabel(job.status)}</Pill></div><div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-400"><span className="flex items-center gap-1"><Clock3 className="h-3 w-3" />{formatDate(job.created_at)}</span><span>{formatNumber(job.processed_items)}{job.total_items ? ` / ${formatNumber(job.total_items)}` : ''} 个项目</span></div>{active && <div className="mt-4"><Meter value={job.progress || 0} label="任务进度" /></div>}{job.error_summary && <p className="mt-3 flex items-start gap-2 text-sm leading-6 text-rose-600"><XCircle className="mt-1 h-4 w-4 shrink-0" />{job.error_summary}</p>}{partial && <p className="mt-3 text-xs leading-5 text-amber-600">部分内容未能读取，请结合扫描覆盖情况判断结果。</p>}{job.status === 'completed' && <p className="mt-3 flex items-center gap-1 text-xs text-teal-600"><CheckCircle2 className="h-3.5 w-3.5" />任务已顺利完成</p>}</div>{active && <Button variant="ghost" size="small" onClick={() => void cancel(job)}><Square className="h-3.5 w-3.5" />停止</Button>}</div></div>
        })}</div> : <EmptyState icon={<ListChecks className="h-6 w-6" />} title="还没有扫描或核对记录" description="开始扫描或核对重复内容后，进度和结果会显示在这里。" />}
      </Card>
    </section>
  </div>
}
