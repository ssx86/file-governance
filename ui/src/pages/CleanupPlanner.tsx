import { useCallback, useEffect, useMemo, useState } from 'react'
import { ArrowRight, CheckCircle2, ClipboardCheck, FileInput, FolderOutput, ListChecks, ShieldCheck } from 'lucide-react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import type { AuthorizationRequest, CleanupPlan, DryRunReport, FileItem, QuarantineRoot, Root } from '../types'
import { api, jsonBody } from '../lib/api'
import { formatBytes, fullDate } from '../lib/format'
import { Button, Card, EmptyState, Field, Pill, inputClass } from '../components/common'

export default function CleanupPlanner({ root }: { root: Root }) {
  const rootId = root.id
  const latestScanId = root.latest_scan?.id
  const navigate = useNavigate()
  const [files, setFiles] = useState<FileItem[]>([])
  const [roots, setRoots] = useState<Root[]>([])
  const [quarantineRoots, setQuarantineRoots] = useState<QuarantineRoot[]>([])
  const [plans, setPlans] = useState<CleanupPlan[]>([])
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [action, setAction] = useState<'move' | 'quarantine' | 'recycle' | 'delete_permanently'>('move')
  const [destinationRoot, setDestinationRoot] = useState('')
  const [destinationFolder, setDestinationFolder] = useState('整理后')
  const [activePlan, setActivePlan] = useState<CleanupPlan | null>(null)
  const [loading, setLoading] = useState(true)
  const [working, setWorking] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [fileData, rootData, planData, quarantineData] = await Promise.all([
        latestScanId ? api<FileItem[]>(`/files?root_id=${encodeURIComponent(rootId)}&limit=200`) : Promise.resolve([]),
        api<Root[]>('/roots?include_disabled=false'),
        api<CleanupPlan[]>(`/plans?root_id=${encodeURIComponent(rootId)}&limit=20`),
        api<QuarantineRoot[]>('/quarantine-roots?include_disabled=false'),
      ])
      setFiles(fileData.filter((item) => item.kind === 'file'))
      setRoots(rootData)
      setPlans(planData)
      setQuarantineRoots(quarantineData)
      setActivePlan((current) => current ? planData.find((item) => item.id === current.id) || current : planData[0] || null)
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '读取处理计划失败。')
    } finally {
      setLoading(false)
    }
  }, [rootId, latestScanId])
  useEffect(() => { setSelected(new Set()); setActivePlan(null); void load() }, [load])
  useEffect(() => {
    if (action === 'quarantine' || action === 'recycle') {
      setDestinationRoot((current) => quarantineRoots.some((item) => item.id === current) ? current : quarantineRoots[0]?.id || '')
    } else if (action === 'move') {
      setDestinationRoot((current) => roots.some((item) => item.id === current && item.id !== rootId)
        ? current
        : roots.find((item) => item.id !== rootId)?.id || '')
    }
  }, [action, quarantineRoots, roots, rootId])

  const selectedFiles = useMemo(() => files.filter((file) => selected.has(file.relative_path)), [files, selected])
  const toggle = (path: string) => setSelected((current) => {
    const next = new Set(current)
    if (next.has(path)) next.delete(path)
    else next.add(path)
    return next
  })

  const createPlan = async () => {
    if (!selectedFiles.length) return
    setWorking('create')
    try {
      const items = selectedFiles.map((file) => ({
        relative_path: file.relative_path,
        action,
        ...(action !== 'delete_permanently' ? {
          destination_root_id: destinationRoot,
          destination_path: !destinationFolder.trim()
            ? file.name
            : `${destinationFolder.trim().replace(/^[\\/]+|[\\/]+$/g, '')}/${file.name}`,
        } : {}),
      }))
      const plan = await api<CleanupPlan>('/plans', { method: 'POST', ...jsonBody({ root_id: root.id, items }) })
      setPlans((current) => [plan, ...current])
      setActivePlan(plan)
      toast.success('处理计划已生成，尚未改动任何文件')
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '计划未能生成。')
    } finally {
      setWorking('')
    }
  }

  const checkPlan = async () => {
    if (!activePlan) return
    setWorking('check')
    try {
      const latest_dry_run = await api<DryRunReport>(`/plans/${activePlan.id}/dry-run`, { method: 'POST', ...jsonBody() })
      const updated = { ...activePlan, latest_dry_run }
      setActivePlan(updated)
      setPlans((current) => current.map((item) => item.id === updated.id ? updated : item))
      if (latest_dry_run.status === 'ready') toast.success('检查通过，仍未改动文件')
      else toast.warning('有些项目未通过检查，请查看原因')
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '检查未完成。')
    } finally {
      setWorking('')
    }
  }

  const requestPermission = async () => {
    if (!activePlan) return
    setWorking('request')
    try {
      await api<AuthorizationRequest>('/authorization-requests', {
        method: 'POST', ...jsonBody({ plan_id: activePlan.id, reason: '已在清理中心选择文件并完成预演' }),
      })
      toast.success('许可申请已提交，请到“操作许可”逐项核对')
      navigate('/permissions')
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '申请未能提交。')
    } finally {
      setWorking('')
    }
  }

  const canCreate = selectedFiles.length > 0 && (action === 'delete_permanently' ||
    Boolean(destinationRoot))
  return <section aria-label="文件处理计划">
    <div className="mb-4"><h2 className="text-lg font-semibold text-slate-950 dark:text-white">由我指定文件，生成处理计划</h2><p className="mt-1 text-sm text-slate-500">先核对范围和后果；生成、预演和申请许可都不会改动文件</p></div>
    <Card className="overflow-hidden">
      <div className="grid gap-0 lg:grid-cols-[1.1fr_1fr]">
        <div className="border-b border-slate-100 p-5 dark:border-slate-800 lg:border-b-0 lg:border-r sm:p-6">
          <div className="flex items-center justify-between gap-3"><div className="flex items-center gap-2"><FileInput className="h-5 w-5 text-teal-600" /><h3 className="font-medium text-slate-900 dark:text-white">1. 选择文件</h3></div><span className="text-xs text-slate-400">已选 {selected.size} 个</span></div>
          {loading ? <p className="py-10 text-center text-sm text-slate-400">正在读取文件清单…</p> : files.length ? <div className="mt-4 max-h-80 space-y-1 overflow-y-auto pr-1">
            {files.map((file) => <label key={file.relative_path} className="flex min-h-11 cursor-pointer items-center gap-3 rounded-xl px-3 py-2 hover:bg-slate-50 dark:hover:bg-slate-800">
              <input type="checkbox" className="h-4 w-4 accent-teal-700" checked={selected.has(file.relative_path)} onChange={() => toggle(file.relative_path)} />
              <span className="min-w-0 flex-1"><span className="block truncate text-sm text-slate-700 dark:text-slate-200" title={file.relative_path}>{file.relative_path}</span><span className="mt-0.5 block text-xs text-slate-400">{formatBytes(file.size_bytes)}</span></span>
            </label>)}
          </div> : <EmptyState title="没有可选择的普通文件" description={root.latest_scan ? '这次扫描中没有找到普通文件。' : '先完成一次完整扫描，再指定文件。'} />}
          {files.length >= 200 && <p className="mt-3 text-xs leading-5 text-slate-400">当前显示前 200 个文件。更多文件可通过命令行或会话工具精确指定。</p>}
        </div>
        <div className="p-5 sm:p-6">
          <div className="flex items-center gap-2"><FolderOutput className="h-5 w-5 text-teal-600" /><h3 className="font-medium text-slate-900 dark:text-white">2. 选择处理方式</h3></div>
          <div className="mt-4 space-y-4">
            <Field label="准备怎样处理"><select className={inputClass} value={action} onChange={(event) => setAction(event.target.value as typeof action)}><option value="move">移动到另一个位置</option><option value="quarantine">移入安全隔离区（可申请恢复）</option><option value="recycle">移入可恢复回收区（使用安全隔离位置）</option><option value="delete_permanently">永久删除（以后需单独许可）</option></select></Field>
            {action !== 'delete_permanently' && <>
              <Field label={action === 'move' ? '接收位置' : '隔离位置'}><select className={inputClass} value={destinationRoot} onChange={(event) => setDestinationRoot(event.target.value)}>{(action === 'move' ? roots.filter((item) => item.id !== root.id) : quarantineRoots).map((item) => <option key={item.id} value={item.id}>{item.logical_name}</option>)}</select></Field>
              <Field label="目标子文件夹" hint={action === 'quarantine' ? '留空则放在隔离区根目录；目标文件夹必须已经存在，不会覆盖同名文件。' : '留空则直接放在接收位置根目录；目标文件夹必须已经存在，不会覆盖同名文件。'}><input className={inputClass} value={destinationFolder} onChange={(event) => setDestinationFolder(event.target.value)} placeholder={action === 'quarantine' ? '可留空' : '例如：整理后'} /></Field>
              {action === 'move' && !roots.some((item) => item.id !== root.id) && <p className="rounded-xl bg-amber-50 p-3 text-sm leading-6 text-amber-800 dark:bg-amber-950 dark:text-amber-200">还没有其他接收位置。请先到“设置”中的“扫描指定文件夹”加入另一个文件夹，再回来移动文件。</p>}
              {(action === 'quarantine' || action === 'recycle') && !quarantineRoots.length && <p className="rounded-xl bg-amber-50 p-3 text-sm leading-6 text-amber-800 dark:bg-amber-950 dark:text-amber-200">还没有隔离位置。请先到“设置”中添加并测试。</p>}
            </>}
            {action === 'recycle' && <div className="rounded-xl border border-blue-100 bg-blue-50 p-4 text-sm leading-6 text-blue-800 dark:border-blue-900 dark:bg-blue-950 dark:text-blue-200">这里使用你选择的安全隔离位置作为回收区，不写入系统回收站。文件可由本工具申请恢复；同盘回收不会释放磁盘空间，也不会改成永久删除。</div>}
            {action === 'delete_permanently' && <div className="rounded-xl border border-rose-100 bg-rose-50 p-4 text-sm leading-6 text-rose-800 dark:border-rose-900 dark:bg-rose-950 dark:text-rose-200">永久删除后无法由本工具恢复。这里只生成计划，不会立刻删除。</div>}
            <Button className="w-full" disabled={!canCreate} loading={working === 'create'} onClick={createPlan}><ListChecks className="h-4 w-4" />生成处理计划</Button>
          </div>
        </div>
      </div>
    </Card>

    {plans.length > 0 && <Card className="mt-4 p-5 sm:p-6">
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center"><div className="flex items-center gap-2"><ClipboardCheck className="h-5 w-5 text-teal-600" /><h3 className="font-medium text-slate-900 dark:text-white">3. 检查并申请许可</h3></div>{plans.length > 1 && <select aria-label="选择处理计划" className="h-11 rounded-xl border border-slate-200 bg-white px-3 text-sm dark:border-slate-700 dark:bg-slate-900" value={activePlan?.id || ''} onChange={(event) => setActivePlan(plans.find((item) => item.id === event.target.value) || null)}>{plans.map((plan) => <option key={plan.id} value={plan.id}>{plan.items.length} 个文件 · {fullDate(plan.created_at)}</option>)}</select>}</div>
      {activePlan && <div className="mt-5">
        <div className="grid gap-3 sm:grid-cols-3"><div className="rounded-xl bg-slate-50 p-4 dark:bg-slate-800"><p className="text-xs text-slate-400">计划处理</p><p className="mt-1 font-semibold text-slate-900 dark:text-white">{activePlan.items.length} 个文件 · {formatBytes(activePlan.logical_selected_bytes)}</p></div><div className="rounded-xl bg-slate-50 p-4 dark:bg-slate-800"><p className="text-xs text-slate-400">预计当前释放</p><p className="mt-1 font-semibold text-teal-700 dark:text-teal-300">{formatBytes(activePlan.estimated_bytes)}</p></div><div className="rounded-xl bg-slate-50 p-4 dark:bg-slate-800"><p className="text-xs text-slate-400">计划有效期至</p><p className="mt-1 text-sm font-medium text-slate-700 dark:text-slate-200">{fullDate(activePlan.expires_at)}</p></div></div>
        <p className="mt-4 text-sm leading-6 text-slate-500 dark:text-slate-400">{activePlan.space_explanation}</p>
        <details className="mt-3 rounded-xl border border-slate-100 p-4 dark:border-slate-800"><summary className="min-h-11 cursor-pointer select-none py-2 text-sm font-medium text-teal-700 outline-none focus:ring-2 focus:ring-teal-600 dark:text-teal-300">查看计划中的实际文件</summary><ul className="mt-2 space-y-2">{activePlan.items.map((item) => <li key={item.id} className="rounded-lg bg-slate-50 p-3 text-sm dark:bg-slate-800"><span className="break-all text-slate-700 dark:text-slate-200">{item.relative_path}</span><span className="mt-1 block text-xs text-slate-400">{item.action === 'delete_permanently' ? '永久删除' : `${item.action === 'quarantine' ? '移入隔离区' : item.action === 'recycle' ? '移入可恢复回收区' : '移动到'} ${item.destination_path}`} · {formatBytes(item.size_bytes)}</span></li>)}</ul></details>
        {activePlan.latest_dry_run && <div className={`mt-4 rounded-xl p-4 ${activePlan.latest_dry_run.status === 'ready' ? 'bg-teal-50 text-teal-900 dark:bg-teal-950 dark:text-teal-100' : 'bg-amber-50 text-amber-900 dark:bg-amber-950 dark:text-amber-100'}`}><div className="flex items-start gap-2"><CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0" /><div><p className="text-sm font-medium">{activePlan.latest_dry_run.message}</p><p className="mt-1 text-xs opacity-75">{activePlan.latest_dry_run.summary.ready} 项通过，{activePlan.latest_dry_run.summary.blocked} 项未通过；没有改动文件。</p></div></div>{activePlan.latest_dry_run.items.some((item) => item.code !== 'READY') && <ul className="mt-3 space-y-2 border-t border-current/10 pt-3 text-xs">{activePlan.latest_dry_run.items.filter((item) => item.code !== 'READY').map((item) => <li key={item.plan_item_id}><span className="break-all font-medium">{item.relative_path}</span>：{item.message}</li>)}</ul>}</div>}
        <div className="mt-5 flex flex-col gap-3 sm:flex-row"><Button variant="secondary" loading={working === 'check'} onClick={checkPlan}><ShieldCheck className="h-4 w-4" />检查并预演（不会改动文件）</Button><Button disabled={activePlan.latest_dry_run?.status !== 'ready'} loading={working === 'request'} onClick={requestPermission}>申请一次性许可<ArrowRight className="h-4 w-4" /></Button></div>
        {activePlan.latest_dry_run?.status === 'ready' && <p className="mt-3 flex items-center gap-2 text-xs text-slate-400"><Pill tone="teal">尚未执行</Pill>获得许可也不会自动处理文件；请到“操作许可”点击“开始处理”。</p>}
      </div>}
    </Card>}
  </section>
}
