import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router'
import { Ban, Clock3, FileClock, HardDrive, History, Info, KeyRound, LockKeyhole, Pause, Play, RotateCcw, ShieldCheck } from 'lucide-react'
import { toast } from 'sonner'
import type { ApprovalChallenge, AuthorizationRequest, Capabilities, CleanupPlan, ExecutionJob, PlanGrant, QuarantineRoot, RecoveryRecord } from '../types'
import { api, jsonBody } from '../lib/api'
import { formatBytes, fullDate } from '../lib/format'
import { Button, Card, EmptyState, Field, Modal, Pill, inputClass } from '../components/common'
import { RuleGrantForm } from '../components/RuleGrantForm'
import { RuleGrantRunner } from '../components/RuleGrantRunner'
import { RiskSettings } from '../components/RiskSettings'
import { ServiceStatus } from '../components/ServiceStatus'

const requestStatus: Record<string, string> = { pending: '等待我核对', approved: '已批准', expired: '已过期', rejected: '未批准' }
const grantStatus: Record<string, string> = { active: '可以使用', paused: '已暂停', revoked: '已撤销', expired: '已过期', rule_changed: '规则已变化，许可失效' }
const jobStatus: Record<string, string> = { queued: '等待开始', running: '正在处理', cancelling: '正在安全停止', completed: '全部完成', partial_success: '部分完成', failed: '未处理', cancelled_safe: '已安全停止', needs_reconciliation: '需要核对，已停止操作', interrupted: '任务中断，需要核对' }
const actionStatus: Record<string, string> = { done: '已完成', failed_safe: '未处理', needs_reconciliation: '需要核对', not_started: '未开始', validated: '等待处理', intent_committed: '正在处理', cancelled_safe: '已停止' }
const actionNamesForGrant: Record<string, string> = { move: '移动到指定位置', quarantine: '移入隔离区', recycle: '移入可恢复回收区', delete_permanently: '永久删除' }
const grantActions = (actions?: string[]) => actions?.map((action) => actionNamesForGrant[action] || '其他处理方式').join('、')

export function PermissionsPage() {
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null)
  const [requests, setRequests] = useState<AuthorizationRequest[]>([])
  const [grants, setGrants] = useState<PlanGrant[]>([])
  const [challenge, setChallenge] = useState<ApprovalChallenge | null>(null)
  const [executionJobs, setExecutionJobs] = useState<ExecutionJob[]>([])
  const [busy, setBusy] = useState('')
  const load = useCallback(async () => {
    try {
      const [capabilityData, requestData, grantData] = await Promise.all([
        api<Capabilities>('/capabilities'), api<AuthorizationRequest[]>('/authorization-requests'), api<PlanGrant[]>('/grants'),
      ])
      setCapabilities(capabilityData)
      setRequests(requestData)
      setGrants(grantData)
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '读取操作许可失败。')
    }
  }, [])
  useEffect(() => { void load() }, [load])

  const review = async (request: AuthorizationRequest) => {
    setBusy(request.id)
    try {
      const result = await api<ApprovalChallenge>(`/authorization-requests/${request.id}/challenge`, { method: 'POST', ...jsonBody() })
      setChallenge(result)
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '无法开始核对，请刷新后重试。')
    } finally {
      setBusy('')
    }
  }
  const approve = async () => {
    if (!challenge) return
    setBusy(challenge.challenge_id)
    try {
      await api(`/authorization-requests/${challenge.request_id}/approve`, {
        method: 'POST', ...jsonBody({ challenge_id: challenge.challenge_id, display_hash: challenge.display_hash }),
      })
      setChallenge(null)
      toast.success(challenge.display.uses ? '重复许可已按你核对的上限批准' : '已批准使用一次，不会自动处理文件')
      await load()
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '许可未能批准。')
      setChallenge(null)
      await load()
    } finally {
      setBusy('')
    }
  }
  const changeState = async (grant: PlanGrant, state: 'paused' | 'active' | 'revoked') => {
    setBusy(grant.id)
    try {
      await api(`/grants/${grant.id}/state`, { method: 'POST', ...jsonBody({ state }) })
      toast.success(state === 'paused' ? '许可已暂停' : state === 'active' ? '许可已恢复' : '许可已撤销')
      await load()
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '许可状态未能更改。')
    } finally {
      setBusy('')
    }
  }

  const runPlan = async (planId: string, grantId: string): Promise<ExecutionJob | null> => {
    setBusy(grantId)
    try {
      const queued = await api<ExecutionJob>(`/plans/${planId}/execute`, {
        method: 'POST', ...jsonBody({ grant_id: grantId }),
      })
      setExecutionJobs((current) => [queued, ...current.filter((item) => item.id !== queued.id)])
      toast.success('任务已开始，可以暂停许可阻止后续文件')
      setBusy('')
      await load()
      let current = queued
      for (let count = 0; count < 600 && ['queued', 'running', 'cancelling'].includes(current.status); count += 1) {
        await new Promise((resolve) => window.setTimeout(resolve, 700))
        current = await api<ExecutionJob>(`/execution-jobs/${queued.id}`)
        setExecutionJobs((items) => items.map((item) => item.id === current.id ? current : item))
      }
      if (current.status === 'completed') toast.success('全部文件已处理完成')
      else if (current.status === 'partial_success') toast.warning('部分文件已处理，请查看每项结果')
      else toast.warning(current.result.message || '任务已停止，请查看每项结果')
      await load()
      return current
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '任务未能完成。')
      setBusy('')
      await load()
      return null
    }
  }

  return <div className="space-y-6">
    <Card className="p-6 sm:p-8"><div className="flex items-start gap-4"><div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-teal-50 text-teal-700 dark:bg-teal-950 dark:text-teal-300"><LockKeyhole className="h-6 w-6" /></div><div><Pill tone="teal">不会自动处理文件</Pill><h2 className="mt-4 text-xl font-semibold text-slate-950 dark:text-white">每次处理，都由你明确决定</h2><p className="mt-2 max-w-2xl text-sm leading-6 text-slate-500 dark:text-slate-400">你可以逐项核对实际文件、处理方式和后果。一次性许可只能用于指定计划；重复许可只适用于明确的缓存规则和限额。暂停或撤销不需要智能助手参与。</p></div></div></Card>

    <RuleGrantForm onCreated={load} />

    <section><div className="mb-4"><h2 className="text-lg font-semibold text-slate-950 dark:text-white">等待我决定的申请</h2><p className="mt-1 text-sm text-slate-500">批准许可不会立即改动文件，仍需在下方明确开始处理</p></div>
      {requests.length ? <div className="space-y-4">{requests.map((request) => <Card key={request.id} className="p-5 sm:p-6"><div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-start"><div className="min-w-0"><div className="flex flex-wrap items-center gap-2"><h3 className="font-semibold text-slate-900 dark:text-white">{request.display.title}</h3><Pill tone={request.effective_status === 'pending' ? 'amber' : request.effective_status === 'approved' ? 'teal' : 'slate'}>{requestStatus[request.effective_status] || '状态待确认'}</Pill></div><p className="mt-2 text-sm text-slate-500">{request.request_type === 'rule' ? `${request.display.root_name} · 最多 ${request.display.uses} 次 · 每次 ${request.display.per_job_item_limit} 个文件 / ${formatBytes(request.display.per_job_byte_limit || 0)}` : `${request.display.root_name} · ${formatBytes(request.display.total_bytes)} · 预计当前释放 ${formatBytes(request.display.estimated_release_bytes)}`}</p><p className="mt-1 text-xs text-slate-400">申请于 {fullDate(request.created_at)} · {fullDate(request.expires_at)} 前有效</p></div>{request.effective_status === 'pending' && <Button disabled={!request.display_valid} loading={busy === request.id} onClick={() => void review(request)}>{request.request_type === 'rule' ? '核对范围' : '逐项核对'}</Button>}</div>{!request.display_valid && <p className="mt-4 rounded-xl bg-amber-50 p-3 text-sm text-amber-800 dark:bg-amber-950 dark:text-amber-200">申请内容已经变化，不能批准。请回到会话中，让助手重新生成计划。</p>}<details className="mt-4"><summary className="min-h-11 cursor-pointer select-none py-2 text-sm font-medium text-teal-700 outline-none focus:ring-2 focus:ring-teal-600 dark:text-teal-300">{request.request_type === 'rule' ? '查看许可范围' : '查看涉及的实际文件'}</summary>{request.request_type === 'rule' && <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">{grantActions(request.display.actions)} · 累计最多 {request.display.lifetime_item_limit} 个文件 / {formatBytes(request.display.lifetime_byte_limit || 0)}</p>}<ul className="mt-2 space-y-2">{(request.display.files || []).map((file, index) => <li key={`${index}-${file}`} className="break-all rounded-lg bg-slate-50 px-3 py-2 text-sm text-slate-600 dark:bg-slate-800 dark:text-slate-300">{file}</li>)}</ul><p className={`mt-3 text-sm leading-6 ${request.display.permanent_delete ? 'text-rose-600 dark:text-rose-300' : 'text-slate-500'}`}>{request.display.consequence}</p></details></Card>)}</div> : <Card><EmptyState icon={<KeyRound className="h-6 w-6" />} title="没有许可申请" description="在会话中让助手生成计划并完成预演后，可以到这里核对。" /></Card>}
    </section>

    {executionJobs.length > 0 && <section><div className="mb-4"><h2 className="text-lg font-semibold text-slate-950 dark:text-white">本次处理结果</h2><p className="mt-1 text-sm text-slate-500">逐项显示实际结果；未处理的项目不会被算作成功</p></div><div className="space-y-4">{executionJobs.map((job) => <Card key={job.id} className="p-5 sm:p-6"><div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center"><div><Pill tone={job.status === 'completed' ? 'teal' : ['failed', 'needs_reconciliation'].includes(job.status) ? 'rose' : 'amber'}>{jobStatus[job.status] || '状态待确认'}</Pill><h3 className="mt-3 font-medium text-slate-900 dark:text-white">{job.result.message || '正在核对并处理选定文件'}</h3><p className="mt-1 text-sm text-slate-500">已记录 {job.processed_items} / {job.total_items} 项</p></div><span className="text-sm text-slate-400">{Math.round(job.progress * 100)}%</span></div><div className="mt-4 h-2 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800"><div className="h-full rounded-full bg-teal-600 transition-all" style={{ width: `${Math.round(job.progress * 100)}%` }} /></div><details className="mt-4"><summary className="min-h-11 cursor-pointer select-none py-2 text-sm font-medium text-teal-700 outline-none focus:ring-2 focus:ring-teal-600 dark:text-teal-300">查看每个文件的结果</summary><ul className="mt-2 space-y-2">{job.actions.map((action) => <li key={action.id} className="rounded-xl bg-slate-50 p-3 dark:bg-slate-800"><div className="flex flex-col justify-between gap-2 sm:flex-row"><span className="min-w-0 break-all text-sm text-slate-700 dark:text-slate-200">{action.source_path}</span><Pill tone={action.state === 'done' ? 'teal' : action.state === 'needs_reconciliation' ? 'rose' : 'slate'}>{actionStatus[action.state] || '状态待确认'}</Pill></div>{action.destination_path && <p className="mt-2 break-all text-xs text-slate-400">现在位于：{action.destination_path}</p>}{action.error_message && <p className="mt-2 text-sm text-amber-700 dark:text-amber-300">{action.error_message}</p>}</li>)}</ul></details></Card>)}</div></section>}

    {grants.length > 0 && <section><div className="mb-4"><h2 className="text-lg font-semibold text-slate-950 dark:text-white">已经批准的许可</h2><p className="mt-1 text-sm text-slate-500">你可以随时暂停或撤销；已经到期或使用过的许可不能再次使用</p></div><div className="space-y-4">{grants.map((grant) => <Card key={grant.id} className="p-5 sm:p-6"><div className="flex flex-col justify-between gap-4 md:flex-row md:items-center"><div><div className="flex flex-wrap items-center gap-2"><h3 className="font-medium text-slate-900 dark:text-white">{grant.logical_name} · {grant.grant_type === 'rule' ? `重复许可，剩余 ${grant.remaining_uses} 次` : `${grant.max_items} 个文件`}</h3><Pill tone={grant.effective_status === 'active' ? 'teal' : 'slate'}>{grant.effective_status === 'active' && grant.remaining_uses === 0 ? '已使用' : grantStatus[grant.effective_status] || '状态待确认'}</Pill></div><p className="mt-2 text-sm text-slate-500">{grant.grant_type === 'rule' ? `每次最多 ${grant.per_job_item_limit} 个文件 / ${formatBytes(grant.per_job_byte_limit || 0)} · 已处理 ${grant.used_items || 0} / ${grant.lifetime_item_limit} 个` : `范围上限 ${formatBytes(grant.max_bytes)} · 剩余 ${grant.remaining_uses} 次`}</p><p className="mt-1 text-xs text-slate-400">批准于 {fullDate(grant.approved_at)} · {fullDate(grant.expires_at)} 到期</p></div><div className="flex flex-wrap gap-2">{grant.grant_type !== 'rule' && grant.effective_status === 'active' && grant.remaining_uses === 1 && <Button size="small" variant={grant.actions.includes('delete_permanently') ? 'danger' : 'primary'} loading={busy === grant.id} onClick={() => void runPlan(grant.plan_id, grant.id)}>开始处理</Button>}{grant.effective_status === 'active' && grant.remaining_uses > 0 && <Button variant="secondary" size="small" loading={busy === grant.id} onClick={() => void changeState(grant, 'paused')}><Pause className="h-4 w-4" />暂停</Button>}{grant.status === 'paused' && <Button variant="secondary" size="small" loading={busy === grant.id} onClick={() => void changeState(grant, 'active')}><Play className="h-4 w-4" />恢复</Button>}{['active', 'paused'].includes(grant.status) && <Button variant="ghost" size="small" disabled={busy === grant.id} onClick={() => void changeState(grant, 'revoked')}><Ban className="h-4 w-4" />撤销</Button>}</div></div>{grant.grant_type === 'rule' && grant.effective_status === 'active' && grant.remaining_uses > 0 && <RuleGrantRunner grant={grant} busy={busy === grant.id} onExecute={runPlan} />}</Card>)}</div></section>}

    <div className="grid gap-4 md:grid-cols-3">{[
      { title: '扫描与查看', detail: '自动读取所有磁盘的文件信息，也可扫描指定文件夹', enabled: capabilities?.scan ?? true, icon: HardDrive },
      { title: '实际清理与移动', detail: '通过安全验证后开放；许可申请现已可用', enabled: capabilities?.cleanup ?? false, icon: KeyRound },
      { title: '恢复文件', detail: '仅针对工具实际执行过的可恢复操作', enabled: capabilities?.recovery ?? false, icon: RotateCcw },
    ].map((item) => <Card key={item.title} className="p-5"><item.icon className={`h-5 w-5 ${item.enabled ? 'text-teal-600' : 'text-slate-400'}`} /><div className="mt-4 flex items-center justify-between gap-2"><h3 className="font-medium text-slate-900 dark:text-white">{item.title}</h3><Pill tone={item.enabled ? 'teal' : 'slate'}>{item.enabled ? '可用' : '尚未开放'}</Pill></div><p className="mt-2 text-sm leading-6 text-slate-500">{item.detail}</p></Card>)}</div>

    <Modal open={Boolean(challenge)} onClose={() => { if (!busy) setChallenge(null) }} title={challenge?.display.title || '核对许可'} description="请确认下面就是你想允许的范围。许可不会扩大到其他文件。" wide>
      {challenge && <div className="space-y-5"><div className="grid gap-3 sm:grid-cols-2"><div className="rounded-xl bg-slate-50 p-4 dark:bg-slate-800"><p className="text-xs text-slate-400">位置与范围</p><p className="mt-1 text-sm font-medium text-slate-800 dark:text-slate-100">{challenge.display.root_name} · {challenge.display.uses ? `最多 ${challenge.display.uses} 次` : `${challenge.display.item_count} 个文件`}</p></div><div className="rounded-xl bg-slate-50 p-4 dark:bg-slate-800"><p className="text-xs text-slate-400">{challenge.display.uses ? '每次数量 / 容量上限' : '文件总大小 / 预计当前释放'}</p><p className="mt-1 text-sm font-medium text-slate-800 dark:text-slate-100">{challenge.display.uses ? `${challenge.display.per_job_item_limit} 个 / ${formatBytes(challenge.display.per_job_byte_limit || 0)}` : `${formatBytes(challenge.display.total_bytes)} / ${formatBytes(challenge.display.estimated_release_bytes)}`}</p></div></div><div><h3 className="text-sm font-medium text-slate-800 dark:text-slate-100">{challenge.display.uses ? '许可范围' : '实际文件与处理方式'}</h3>{challenge.display.uses && <p className="mt-3 text-sm text-slate-600 dark:text-slate-300">{grantActions(challenge.display.actions)} · 累计最多 {challenge.display.lifetime_item_limit} 个文件 / {formatBytes(challenge.display.lifetime_byte_limit || 0)}</p>}<ul className="mt-3 max-h-72 space-y-2 overflow-y-auto">{(challenge.display.files || []).map((file, index) => <li key={`${index}-${file}`} className="break-all rounded-lg bg-slate-50 px-3 py-2 text-sm text-slate-600 dark:bg-slate-800 dark:text-slate-300">{file}</li>)}</ul></div><div className={`rounded-xl p-4 text-sm leading-6 ${challenge.display.permanent_delete ? 'bg-rose-50 text-rose-800 dark:bg-rose-950 dark:text-rose-200' : 'bg-amber-50 text-amber-800 dark:bg-amber-950 dark:text-amber-200'}`}>{challenge.display.consequence}<br />本次确认在 {fullDate(challenge.expires_at)} 前有效，{challenge.display.uses ? '规则或限额变化后会立即失效。' : '只能使用一次。'}</div><div className="flex flex-col-reverse gap-3 sm:flex-row sm:justify-end"><Button variant="secondary" disabled={Boolean(busy)} onClick={() => setChallenge(null)}>不批准</Button><Button variant={challenge.display.permanent_delete ? 'danger' : 'primary'} loading={Boolean(busy)} onClick={() => void approve()}>{challenge.display.uses ? '按这些上限批准' : '只允许这一次'}</Button></div></div>}
    </Modal>
  </div>
}

export function RecoveryPage() {
  const navigate = useNavigate()
  const [records, setRecords] = useState<RecoveryRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState('')
  const load = useCallback(async () => {
    setLoading(true)
    try {
      setRecords(await api<RecoveryRecord[]>('/recovery'))
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '读取恢复记录失败。')
    } finally {
      setLoading(false)
    }
  }, [])
  useEffect(() => { void load() }, [load])
  const requestRecovery = async (record: RecoveryRecord) => {
    setBusy(record.id)
    try {
      const plan = await api<CleanupPlan>(`/recovery/${record.id}/plans`, { method: 'POST', ...jsonBody() })
      await api('/authorization-requests', {
        method: 'POST', ...jsonBody({ plan_id: plan.id, reason: '将已移动或隔离的文件恢复到原位置' }),
      })
      toast.success('恢复计划已生成，请核对并授予新的一次性许可')
      navigate('/permissions')
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '恢复计划未能生成。')
    } finally {
      setBusy('')
    }
  }
  if (loading) return <Card><EmptyState icon={<FileClock className="h-6 w-6" />} title="正在读取恢复记录" description="请稍候。" /></Card>
  if (!records.length) return <Card><EmptyState icon={<FileClock className="h-6 w-6" />} title="没有需要恢复的文件操作" description="由本工具完成的移动和隔离会记录在这里。永久删除不会出现在可恢复列表中。" /></Card>
  return <div className="space-y-5"><div className="rounded-2xl border border-teal-100 bg-teal-50 p-5 text-sm leading-6 text-teal-900 dark:border-teal-900 dark:bg-teal-950 dark:text-teal-100">恢复会重新检查当前文件和原位置，生成新计划，并要求新的一次性许可。原位置已有新内容时不会覆盖。</div>{records.map((record) => <Card key={record.id} className="p-5 sm:p-6"><div className="flex flex-col justify-between gap-4 md:flex-row md:items-start"><div className="min-w-0"><div className="flex flex-wrap items-center gap-2"><h2 className="font-semibold text-slate-900 dark:text-white">{record.action === 'quarantine' ? '从隔离区恢复' : record.action === 'recycle' ? '从回收区恢复' : '撤销这次移动'}</h2><Pill tone="teal">可以申请恢复</Pill></div><div className="mt-4 grid gap-3 text-sm sm:grid-cols-2"><div className="rounded-xl bg-slate-50 p-4 dark:bg-slate-800"><p className="text-xs text-slate-400">原位置</p><p className="mt-1 break-all leading-6 text-slate-700 dark:text-slate-200">{record.original_path}</p></div><div className="rounded-xl bg-slate-50 p-4 dark:bg-slate-800"><p className="text-xs text-slate-400">当前位置</p><p className="mt-1 break-all leading-6 text-slate-700 dark:text-slate-200">{record.current_path}</p></div></div><p className="mt-3 text-xs text-slate-400">处理记录于 {fullDate(record.created_at)}</p></div><Button loading={busy === record.id} onClick={() => void requestRecovery(record)}><RotateCcw className="h-4 w-4" />申请恢复</Button></div></Card>)}</div>
}

type AuditItem = { id: string; actor: string; entry_point: string; object_type: string; action: string; result: string; created_at: string }
const actionNames: Record<string, string> = {
  'scan_root.add': '登记磁盘或扫描位置', 'quarantine_root.add': '添加隔离位置', 'scan.start': '开始扫描',
  'cleanup_plan.create': '生成文件处理计划', 'cleanup_plan.dry_run': '检查并预演处理计划',
  'authorization_request.request': '申请一次性许可', 'authorization_request.create_approval_challenge': '打开许可核对窗口',
  'plan_grant.approve': '批准一次性许可', 'cleanup_job.start': '开始处理文件', 'cleanup_job.finish': '文件处理结束',
  'quarantine_root.test': '测试隔离位置安全性', 'quarantine_root.enable': '启用隔离位置', 'quarantine_root.disable': '停用隔离位置',
  classify: '确认文件夹用途', answer: '回答问题', dismiss: '暂不处理建议', enable: '启用扫描位置',
  disable: '停用扫描位置', remove_configuration: '移除扫描位置配置', read_file_content_for_hash: '读取候选文件以核对重复内容',
}

function QuarantineSettings() {
  const [roots, setRoots] = useState<QuarantineRoot[]>([])
  const [path, setPath] = useState('')
  const [busy, setBusy] = useState('')
  const load = useCallback(() => api<QuarantineRoot[]>('/quarantine-roots').then(setRoots).catch((reason) => {
    toast.error(reason instanceof Error ? reason.message : '读取隔离位置失败。')
  }), [])
  useEffect(() => { void load() }, [load])
  const add = async (event: FormEvent) => {
    event.preventDefault()
    if (!path.trim()) return
    setBusy('add')
    try {
      await api('/quarantine-roots', { method: 'POST', ...jsonBody({ path: path.trim() }) })
      setPath('')
      toast.success('隔离位置已添加，请进行一次安全测试')
      await load()
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '隔离位置未能添加。')
    } finally { setBusy('') }
  }
  const test = async (root: QuarantineRoot) => {
    setBusy(root.id)
    try {
      const result = await api<{ safe_same_volume_quarantine: boolean; message: string }>(`/quarantine-roots/${root.id}/test`, { method: 'POST', ...jsonBody() })
      if (result.safe_same_volume_quarantine) toast.success('这个位置已通过基础安全测试')
      else toast.warning(result.message)
      await load()
    } catch (reason) { toast.error(reason instanceof Error ? reason.message : '测试未完成。') }
    finally { setBusy('') }
  }
  const toggle = async (root: QuarantineRoot) => {
    setBusy(root.id)
    try {
      await api(`/quarantine-roots/${root.id}`, { method: 'PATCH', ...jsonBody({ enabled: !root.enabled }) })
      await load()
    } catch (reason) { toast.error(reason instanceof Error ? reason.message : '状态未能更改。') }
    finally { setBusy('') }
  }
  return <Card className="p-5 sm:p-6"><div className="flex items-start gap-3"><ShieldCheck className="mt-0.5 h-5 w-5 text-teal-600" /><div><h2 className="font-semibold text-slate-900 dark:text-white">安全隔离区</h2><p className="mt-1 text-sm leading-6 text-slate-500">把不确定的文件先移到独立位置，之后可以申请恢复。同盘隔离不会释放磁盘空间。</p></div></div><form onSubmit={add} className="mt-5 grid gap-3 lg:grid-cols-[1fr_auto]"><Field label="已有文件夹的完整位置" hint="直接使用文件夹名称，不需要另外起名。"><input className={inputClass} value={path} onChange={(event) => setPath(event.target.value)} placeholder="例如：D:\\安全隔离区" required /></Field><div className="flex items-end"><Button type="submit" loading={busy === 'add'}>添加位置</Button></div></form>{roots.length > 0 && <div className="mt-5 space-y-3">{roots.map((root) => <div key={root.id} className="flex flex-col justify-between gap-3 rounded-xl bg-slate-50 p-4 dark:bg-slate-800 md:flex-row md:items-center"><div className="min-w-0"><div className="flex flex-wrap items-center gap-2"><p className="font-medium text-slate-800 dark:text-slate-100">{root.logical_name}</p><Pill tone={root.enabled ? 'teal' : 'slate'}>{root.enabled ? '已启用' : '已停用'}</Pill>{root.capabilities.safe_same_volume_quarantine !== undefined && <Pill tone={root.capabilities.safe_same_volume_quarantine ? 'teal' : 'amber'}>{root.capabilities.safe_same_volume_quarantine ? '安全测试通过' : '暂不支持安全操作'}</Pill>}</div><p className="mt-1 break-all text-xs text-slate-400">{root.path}</p>{root.capabilities.message && <p className="mt-2 text-xs leading-5 text-slate-500">{root.capabilities.message}</p>}</div><div className="flex gap-2"><Button variant="secondary" size="small" loading={busy === root.id} onClick={() => void test(root)}>测试安全性</Button><Button variant="ghost" size="small" disabled={Boolean(busy)} onClick={() => void toggle(root)}>{root.enabled ? '停用' : '启用'}</Button></div></div>)}</div>}</Card>
}

export function SettingsPage() {
  const [audit, setAudit] = useState<AuditItem[]>([])
  useEffect(() => { api<AuditItem[]>('/audit?limit=50').then(setAudit).catch(() => undefined) }, [])
  return <div className="space-y-5">
    <ServiceStatus />
    <RiskSettings />
    <QuarantineSettings />
    <div className="grid gap-4 md:grid-cols-2"><Card className="p-5 sm:p-6"><HardDrive className="h-5 w-5 text-teal-600" /><h2 className="mt-4 font-semibold text-slate-900 dark:text-white">所有磁盘自动检查</h2><p className="mt-2 text-sm leading-6 text-slate-500">启动后自动登记可用磁盘，记录容量并检查文件信息。无需添加磁盘或填写名称；项目用途和保留方式可以在会话中说明。</p></Card><Card className="p-5 sm:p-6"><Info className="h-5 w-5 text-blue-600" /><h2 className="mt-4 font-semibold text-slate-900 dark:text-white">数据保存在这台电脑</h2><p className="mt-2 text-sm leading-6 text-slate-500">检查结果、分类、问题和规则保存在本机。除非你主动使用会话助手，核心分析不需要联网。</p></Card></div>
    <Card><div className="flex items-center gap-3 border-b border-slate-100 px-5 py-4 dark:border-slate-800 sm:px-6"><History className="h-5 w-5 text-slate-400" /><div><h2 className="font-semibold text-slate-900 dark:text-white">最近操作</h2><p className="mt-1 text-xs text-slate-500">只记录管理行为，不记录文件正文</p></div></div>{audit.length ? <div className="divide-y divide-slate-100 dark:divide-slate-800">{audit.map((item) => <div key={item.id} className="flex items-center gap-4 px-5 py-4 sm:px-6"><Clock3 className="h-4 w-4 shrink-0 text-slate-300" /><div className="min-w-0 flex-1"><p className="text-sm text-slate-700 dark:text-slate-200">{actionNames[`${item.object_type}.${item.action}`] || actionNames[item.action] || '其他管理操作'}</p><p className="mt-1 text-xs text-slate-400">{item.actor === 'local_ui_user' ? '我在本机页面操作' : item.actor === 'automatic_monitor' ? '自动监控' : item.entry_point === 'mcp' ? '智能助手提交' : '命令行操作'}</p></div><span className="shrink-0 text-xs text-slate-400">{fullDate(item.created_at)}</span></div>)}</div> : <div className="px-6 py-8 text-center text-sm text-slate-400">还没有操作记录</div>}</Card>
  </div>
}
