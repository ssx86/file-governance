import { useCallback, useEffect, useState } from 'react'
import { CheckCircle2, RefreshCw } from 'lucide-react'
import { api } from '../lib/api'
import { fullDate } from '../lib/format'
import { Button, Card, Pill } from './common'

type Status = { status: string; version: string; schema_version: number; database_path: string; data_directory: string; platform: string; active_jobs: number; database_check: string; checked_at: string }

export function ServiceStatus() {
  const [status, setStatus] = useState<Status | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const load = useCallback(async () => {
    setBusy(true)
    setError('')
    try { setStatus(await api<Status>('/service-status')) }
    catch (reason) { setError(reason instanceof Error ? reason.message : '暂时无法读取运行状态。') }
    finally { setBusy(false) }
  }, [])
  useEffect(() => { void load() }, [load])
  return <Card className="p-5 sm:p-6">
    <div className="flex items-start justify-between gap-4"><div className="flex items-start gap-3"><CheckCircle2 className="mt-1 h-5 w-5 shrink-0 text-teal-600" /><div><h2 className="font-semibold text-slate-900 dark:text-white">运行状态与数据位置</h2><p className="mt-1 text-sm text-slate-500">用于确认程序是否正常工作，以及备份或排查时该找哪个位置。</p></div></div><Button variant="ghost" size="small" loading={busy} onClick={() => void load()}><RefreshCw className="h-4 w-4" />刷新</Button></div>
    {error && <p role="alert" className="mt-4 text-sm text-rose-600">{error}</p>}
    {status && <><div className="mt-4 flex flex-wrap gap-2"><Pill tone={status.status === 'ok' ? 'teal' : 'amber'}>{status.status === 'ok' ? '服务正常，数据检查通过' : '需要检查数据'}</Pill><Pill tone="slate">版本 {status.version}</Pill><Pill tone="slate">{status.platform}</Pill><Pill tone="slate">{status.active_jobs} 个进行中的任务</Pill></div><dl className="mt-5 grid gap-4 text-sm md:grid-cols-2"><div className="rounded-xl bg-slate-50 p-4 dark:bg-slate-800"><dt className="text-xs text-slate-400">数据文件</dt><dd className="mt-1 break-all leading-6 text-slate-700 dark:text-slate-200">{status.database_path}</dd></div><div className="rounded-xl bg-slate-50 p-4 dark:bg-slate-800"><dt className="text-xs text-slate-400">数据目录</dt><dd className="mt-1 break-all leading-6 text-slate-700 dark:text-slate-200">{status.data_directory}</dd></div></dl><p className="mt-3 text-xs text-slate-400">检查时间：{fullDate(status.checked_at)}</p></>}
  </Card>
}
