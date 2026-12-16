import { useCallback, useState, type SyntheticEvent } from 'react'
import { ClipboardCheck, Play, ShieldCheck } from 'lucide-react'
import { toast } from 'sonner'
import type { CleanupPlan, DryRunReport, ExecutionJob, FileItem, PlanGrant } from '../types'
import { api, jsonBody } from '../lib/api'
import { formatBytes, fullDate } from '../lib/format'
import { Button, Pill } from './common'

type RuleMatches = {
  scan_completed_at: string
  rule_name: string
  files: Array<Pick<FileItem, 'relative_path' | 'name' | 'size_bytes'>>
  truncated: boolean
  message: string
}

const actionLabels: Record<string, string> = { move: '移动到指定位置', quarantine: '移入隔离区' }

export function RuleGrantRunner({ grant, busy, onExecute }: {
  grant: PlanGrant
  busy: boolean
  onExecute: (planId: string, grantId: string) => Promise<ExecutionJob | null>
}) {
  const [matches, setMatches] = useState<RuleMatches | null>(null)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [action, setAction] = useState(grant.actions[0])
  const [plan, setPlan] = useState<CleanupPlan | null>(null)
  const [working, setWorking] = useState('')
  const [error, setError] = useState('')

  const loadMatches = useCallback(async () => {
    setWorking('load')
    setError('')
    try {
      const result = await api<RuleMatches>(`/rule-grants/${grant.id}/matches`)
      setMatches(result)
      setSelected(new Set())
      setPlan(null)
    } catch (reason) {
      setMatches(null)
      setError(reason instanceof Error ? reason.message : '读取规则匹配文件失败。')
    } finally {
      setWorking('')
    }
  }, [grant.id])

  const toggleDetails = (event: SyntheticEvent<HTMLDetailsElement>) => {
    if (event.currentTarget.open && !matches && !working) void loadMatches()
  }
  const toggle = (path: string) => {
    setSelected((current) => {
      const next = new Set(current)
      if (next.has(path)) next.delete(path)
      else next.add(path)
      return next
    })
    setPlan(null)
  }
  const createPlan = async () => {
    if (!selected.size) return
    setWorking('create')
    try {
      const result = await api<CleanupPlan>(`/rule-grants/${grant.id}/plans`, {
        method: 'POST', ...jsonBody({ relative_paths: [...selected], action }),
      })
      setPlan(result)
      toast.success('处理计划已生成，尚未改动文件')
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '计划未能生成。')
    } finally {
      setWorking('')
    }
  }
  const checkPlan = async () => {
    if (!plan) return
    setWorking('check')
    try {
      const latest_dry_run = await api<DryRunReport>(`/plans/${plan.id}/dry-run`, { method: 'POST', ...jsonBody() })
      setPlan({ ...plan, latest_dry_run })
      if (latest_dry_run.status === 'ready') toast.success('检查通过，仍未改动文件')
      else toast.warning('有些项目未通过检查，请查看原因')
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '检查未完成。')
    } finally {
      setWorking('')
    }
  }
  const execute = async () => {
    if (!plan) return
    setWorking('execute')
    const result = await onExecute(plan.id, grant.id)
    if (result?.status === 'completed') {
      setMatches((current) => current ? { ...current, files: current.files.filter((file) => !selected.has(file.relative_path)) } : current)
      setSelected(new Set())
      setPlan(null)
    }
    setWorking('')
  }

  return <details className="mt-4 border-t border-slate-100 pt-3 dark:border-slate-800" onToggle={toggleDetails}>
    <summary className="min-h-11 cursor-pointer select-none py-2 text-sm font-medium text-teal-700 outline-none focus:ring-2 focus:ring-teal-600 dark:text-teal-300">按这条规则选择并处理文件</summary>
    <div className="pt-2">
      <p className="text-sm leading-6 text-slate-500 dark:text-slate-400">每次只处理你勾选的文件，最多 {grant.per_job_item_limit} 个 / {formatBytes(grant.per_job_byte_limit || 0)}。不会自动处理全部匹配内容。</p>
      {working === 'load' && <p className="mt-3 text-sm text-slate-400">正在查找匹配文件…</p>}
      {error && <div className="mt-3 rounded-xl bg-amber-50 p-3 text-sm text-amber-800 dark:bg-amber-950 dark:text-amber-200"><p>{error}</p><Button className="mt-3" size="small" variant="secondary" onClick={() => void loadMatches()}>重试</Button></div>}
      {matches && <>
        <p className="mt-3 text-xs text-slate-400">依据 {fullDate(matches.scan_completed_at)} 的完整扫描；{matches.message}</p>
        {matches.files.length ? <div className="mt-3 max-h-64 space-y-1 overflow-y-auto pr-1">
          {matches.files.map((file) => <label key={file.relative_path} className="flex min-h-11 cursor-pointer items-center gap-3 rounded-xl px-3 py-2 hover:bg-slate-50 dark:hover:bg-slate-800">
            <input type="checkbox" className="h-4 w-4 accent-teal-700" checked={selected.has(file.relative_path)} disabled={Boolean(working) || busy} onChange={() => toggle(file.relative_path)} />
            <span className="min-w-0 flex-1"><span className="block break-all text-sm text-slate-700 dark:text-slate-200">{file.relative_path}</span><span className="mt-0.5 block text-xs text-slate-400">{formatBytes(file.size_bytes)}</span></span>
          </label>)}
        </div> : <p className="mt-3 rounded-xl bg-slate-50 p-4 text-sm text-slate-500 dark:bg-slate-800">当前完整扫描中没有符合规则的文件。</p>}
        {matches.truncated && <p className="mt-2 text-xs text-amber-700 dark:text-amber-300">匹配文件较多，当前只显示前 1000 个。</p>}
        <div className="mt-4 flex flex-wrap items-center gap-3">
          {grant.actions.length > 1 && <select aria-label="本次处理方式" className="h-11 rounded-xl border border-slate-200 bg-white px-3 text-sm dark:border-slate-700 dark:bg-slate-900" value={action} onChange={(event) => { setAction(event.target.value as typeof action); setPlan(null) }}>{grant.actions.map((item) => <option key={item} value={item}>{actionLabels[item] || item}</option>)}</select>}
          <Button variant="secondary" disabled={!selected.size || selected.size > (grant.per_job_item_limit || 0) || Boolean(working) || busy} loading={working === 'create'} onClick={() => void createPlan()}><ClipboardCheck className="h-4 w-4" />为已选 {selected.size} 个文件生成计划</Button>
        </div>
      </>}
      {plan && <div className="mt-4 rounded-xl bg-slate-50 p-4 dark:bg-slate-800">
        <div className="flex flex-wrap items-center gap-2"><Pill tone="teal">尚未执行</Pill><span className="text-sm text-slate-600 dark:text-slate-300">{plan.items.length} 个文件 · {formatBytes(plan.logical_selected_bytes)}</span></div>
        <p className="mt-3 text-sm leading-6 text-slate-500 dark:text-slate-400">{plan.space_explanation}</p>
        {plan.latest_dry_run && <div className={`mt-3 rounded-xl p-3 text-sm ${plan.latest_dry_run.status === 'ready' ? 'bg-teal-50 text-teal-900 dark:bg-teal-950 dark:text-teal-100' : 'bg-amber-50 text-amber-900 dark:bg-amber-950 dark:text-amber-100'}`}><p>{plan.latest_dry_run.message}</p><p className="mt-1 text-xs opacity-80">{plan.latest_dry_run.summary.ready} 项通过，{plan.latest_dry_run.summary.blocked} 项未通过；没有改动文件。</p>{plan.latest_dry_run.items.filter((item) => item.code !== 'READY').map((item) => <p key={item.plan_item_id} className="mt-2 break-all text-xs">{item.relative_path}：{item.message}</p>)}</div>}
        <div className="mt-4 flex flex-col gap-3 sm:flex-row"><Button variant="secondary" loading={working === 'check'} disabled={Boolean(working) || busy} onClick={() => void checkPlan()}><ShieldCheck className="h-4 w-4" />检查并预演</Button><Button disabled={plan.latest_dry_run?.status !== 'ready' || Boolean(working) || busy} loading={working === 'execute'} onClick={() => void execute()}><Play className="h-4 w-4" />开始处理已选文件</Button></div>
      </div>}
    </div>
  </details>
}
