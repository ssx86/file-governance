import { useCallback, useEffect, useMemo, useState } from 'react'
import { AlertCircle, ArrowDownToLine, CheckCircle2, ChevronRight, CircleHelp, FileStack, FolderGit2, FolderSearch, Info, Layers3, Lightbulb, Package, RefreshCw, Settings2, ShieldCheck } from 'lucide-react'
import { toast } from 'sonner'
import type { GovernancePlan, PlanningExport, PlanningReport, Project, Root } from '../types'
import { api, ApiError, jsonBody } from '../lib/api'
import { formatBytes, formatNumber, fullDate } from '../lib/format'
import { Button, Card, EmptyState, Modal, Pill } from '../components/common'

const categoryMeta: Record<string, { label: string; color: string }> = {
  source_and_unconfirmed: { label: '原始资料与待确认', color: 'bg-slate-300 dark:bg-slate-600' },
  dependency: { label: '项目依赖', color: 'bg-blue-500' },
  build_output: { label: '构建产物', color: 'bg-amber-500' },
  tool_cache: { label: '工具缓存', color: 'bg-teal-500' },
  download_cache: { label: '下载缓存', color: 'bg-cyan-500' },
  nested_projects: { label: '其中包含的子项目', color: 'bg-indigo-400' },
  logs: { label: '日志', color: 'bg-rose-400' },
  unknown: { label: '尚未确认', color: 'bg-slate-300 dark:bg-slate-600' },
}

const ecosystemNames: Record<string, string> = { node: 'Node.js', python: 'Python', rust: 'Rust', go: 'Go' }
const projectStatus: Record<string, { label: string; tone: 'teal' | 'blue' | 'amber' }> = {
  confirmed: { label: '已核对项目配置', tone: 'teal' },
  possible: { label: '仅根据文件信息判断', tone: 'blue' },
  uncertain: { label: '部分信息未能确认', tone: 'amber' },
}

function ProjectCard({ project, report }: { project: Project; report: PlanningReport }) {
  const cause = report.causes.find((item) => item.project_id === project.id)
  const caches = report.caches.filter((item) => item.project_id === project.id)
  const categories = Object.entries(cause?.categories || {}).filter(([, value]) => value > 0)
  const total = categories.reduce((sum, [, value]) => sum + value, 0)
  const status = projectStatus[project.status] || { label: '项目状态待确认', tone: 'amber' as const }
  return <Card className="overflow-hidden">
    <div className="p-5 sm:p-6">
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-start">
        <div className="flex min-w-0 items-start gap-3">
          <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-teal-50 text-teal-700 dark:bg-teal-950 dark:text-teal-300"><FolderGit2 className="h-5 w-5" /></div>
          <div className="min-w-0"><h3 className="break-words font-semibold text-slate-950 dark:text-white">{project.display_name}</h3><p className="mt-1 break-all text-xs leading-5 text-slate-400">{project.relative_path === '.' ? '当前扫描位置' : project.relative_path}</p></div>
        </div>
        <Pill tone={status.tone}>{status.label}</Pill>
      </div>
      <p className="mt-5 text-sm leading-6 text-slate-600 dark:text-slate-300">{cause?.summary || '暂时没有足够的信息分析空间成因。'}</p>
      {total > 0 && <>
        <div className="mt-5 flex h-2.5 w-full gap-0.5 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800" aria-label="项目空间构成">
          {categories.map(([key, value]) => <div key={key} className={categoryMeta[key]?.color || categoryMeta.unknown.color} style={{ width: `${value / total * 100}%` }} title={`${categoryMeta[key]?.label || '其他内容'} ${formatBytes(value)}`} />)}
        </div>
        <div className="mt-4 grid gap-x-5 gap-y-3 sm:grid-cols-2">
          {categories.map(([key, value]) => <div key={key} className="flex items-center justify-between gap-3 text-sm"><span className="flex min-w-0 items-center gap-2 text-slate-500 dark:text-slate-400"><span className={`h-2 w-2 shrink-0 rounded-full ${categoryMeta[key]?.color || categoryMeta.unknown.color}`} />{categoryMeta[key]?.label || '其他内容'}</span><span className="shrink-0 font-medium text-slate-700 dark:text-slate-200">{formatBytes(value)}</span></div>)}
        </div>
      </>}
      <div className="mt-5 flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-slate-100 pt-4 text-xs text-slate-500 dark:border-slate-800 dark:text-slate-400">
        <span>{project.ecosystems.map((item) => ecosystemNames[item] || item).join('、') || '项目类型待确认'}</span>
        <span>已检查 {Math.round(project.coverage_ratio * 100)}% 的内容</span>
        {cause?.growth_bytes !== null && cause?.growth_bytes !== undefined && <span className={cause.growth_bytes > 0 ? 'text-amber-700 dark:text-amber-300' : ''}>与上次扫描相比{cause.growth_bytes > 0 ? '增加' : cause.growth_bytes < 0 ? '减少' : '不变'} {cause.growth_bytes !== 0 && formatBytes(Math.abs(cause.growth_bytes))}</span>}
      </div>
    </div>
    <details className="group border-t border-slate-100 bg-slate-50/60 px-5 py-4 dark:border-slate-800 dark:bg-slate-950/30 sm:px-6">
      <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between gap-3 rounded-lg text-sm font-medium text-slate-600 outline-none focus-visible:ring-2 focus-visible:ring-teal-600 dark:text-slate-300"><span>查看判断依据和注意事项</span><ChevronRight className="h-4 w-4 transition group-open:rotate-90" /></summary>
      <div className="space-y-4 pb-2 pt-4 text-sm leading-6 text-slate-500 dark:text-slate-400">
        {caches.length > 0 && <div><h4 className="font-medium text-slate-700 dark:text-slate-200">发现的依赖、构建或缓存目录</h4><ul className="mt-2 space-y-2">{caches.map((cache) => <li key={cache.id} className="rounded-xl bg-white p-3 dark:bg-slate-900"><div className="flex flex-wrap justify-between gap-2"><span className="break-all">{cache.relative_path}</span><span className="shrink-0">{formatBytes(cache.observed_bytes)}</span></div><p className="mt-1 text-xs">{categoryMeta[cache.purpose]?.label || '用途待确认'}；这里只说明占用，不代表可以直接删除。</p></li>)}</ul></div>}
        {project.uncertainties.length > 0 && <div><h4 className="font-medium text-slate-700 dark:text-slate-200">还不能确定的事情</h4><ul className="mt-2 list-disc space-y-1 pl-5">{project.uncertainties.map((item) => <li key={item}>{item}</li>)}</ul></div>}
        <div><h4 className="font-medium text-slate-700 dark:text-slate-200">项目识别依据</h4><ul className="mt-2 space-y-1">{project.evidence.map((item, index) => <li key={`${item.source_path}-${index}`} className="break-all">{item.source_path} · {item.status === 'parsed' ? '本次已核对' : item.status === 'metadata_only' ? '仅查看文件信息' : item.status === 'changed' ? '扫描后已有变化，未采用' : '未能读取或理解，未采用其中内容'}</li>)}</ul></div>
      </div>
    </details>
  </Card>
}

function PlanDetails({ title, items, ordered = false }: { title: string; items: string[]; ordered?: boolean }) {
  if (!items.length) return null
  const List = ordered ? 'ol' : 'ul'
  return <div><h4 className="text-sm font-medium text-slate-800 dark:text-slate-100">{title}</h4><List className={`mt-2 space-y-2 pl-5 text-sm leading-6 text-slate-500 dark:text-slate-400 ${ordered ? 'list-decimal' : 'list-disc'}`}>{items.map((item) => <li key={item}>{item}</li>)}</List></div>
}

function PlanCard({ plan, report }: { plan: GovernancePlan; report: PlanningReport }) {
  const projects = plan.affected_project_ids.map((id) => report.projects.find((project) => project.id === id)?.display_name).filter(Boolean)
  const blocked = plan.status !== 'ready_for_user_review'
  return <Card className="p-5 sm:p-6">
    <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-start">
      <div className="flex items-start gap-3"><div className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-xl ${blocked ? 'bg-amber-50 text-amber-700 dark:bg-amber-950 dark:text-amber-300' : 'bg-teal-50 text-teal-700 dark:bg-teal-950 dark:text-teal-300'}`}>{plan.plan_type === 'shared_download_cache' ? <Layers3 className="h-5 w-5" /> : <Settings2 className="h-5 w-5" />}</div><div><h3 className="font-semibold text-slate-950 dark:text-white">{plan.title}</h3><p className="mt-1 text-xs text-slate-400">涉及：{projects.join('、')}</p></div></div>
      <Pill tone={blocked ? 'amber' : 'teal'}>{blocked ? '还需确认' : '可以进一步评审'}</Pill>
    </div>
    <p className="mt-5 text-sm leading-6 text-slate-600 dark:text-slate-300">{plan.summary}</p>
    <div className="mt-5 grid gap-3 sm:grid-cols-3">
      <div className="rounded-xl bg-slate-50 p-4 dark:bg-slate-800/70"><p className="text-xs text-slate-500 dark:text-slate-400">现在直接释放</p><p className="mt-2 text-lg font-semibold text-slate-900 dark:text-white">{formatBytes(plan.current_reclaimable_bytes)}</p></div>
      <div className="rounded-xl bg-slate-50 p-4 dark:bg-slate-800/70"><p className="text-xs text-slate-500 dark:text-slate-400">以后清理旧副本</p><p className="mt-2 text-sm font-medium text-slate-700 dark:text-slate-200">{plan.requires_later_cleanup_bytes === null ? '需另行检查，暂不估算' : formatBytes(plan.requires_later_cleanup_bytes)}</p></div>
      <div className="rounded-xl bg-slate-50 p-4 dark:bg-slate-800/70"><p className="text-xs text-slate-500 dark:text-slate-400">未来少占用</p><p className="mt-2 text-sm font-medium text-slate-700 dark:text-slate-200">{plan.future_avoidance_bytes === null ? '取决于实际使用，暂不估算' : formatBytes(plan.future_avoidance_bytes)}</p></div>
    </div>
    {plan.observed_cache_bytes > 0 && <p className="mt-4 text-xs leading-5 text-slate-500 dark:text-slate-400">相关目录当前共占用 {formatBytes(plan.observed_cache_bytes)}。这是观察到的大小，不是可直接释放的空间。</p>}
    {plan.prerequisites.length > 0 && <div className="mt-5 rounded-xl border border-amber-100 bg-amber-50/60 p-4 dark:border-amber-900 dark:bg-amber-950/30"><h4 className="flex items-center gap-2 text-sm font-medium text-amber-900 dark:text-amber-200"><AlertCircle className="h-4 w-4" />调整前必须先确认</h4><ul className="mt-2 list-disc space-y-1 pl-5 text-sm leading-6 text-amber-800 dark:text-amber-200">{plan.prerequisites.map((item) => <li key={item}>{item}</li>)}</ul></div>}
    <details className="group mt-5 border-t border-slate-100 pt-4 dark:border-slate-800"><summary className="flex min-h-11 cursor-pointer list-none items-center justify-between rounded-lg text-sm font-medium text-teal-700 outline-none focus-visible:ring-2 focus-visible:ring-teal-600 dark:text-teal-300"><span>查看实施、验证和恢复步骤</span><ChevronRight className="h-4 w-4 transition group-open:rotate-90" /></summary><div className="grid gap-5 pb-2 pt-5 md:grid-cols-2"><PlanDetails title="建议步骤" items={plan.steps} ordered /><PlanDetails title="怎样确认没有影响项目" items={plan.validation} /><PlanDetails title="出现问题怎样恢复" items={plan.rollback} /><PlanDetails title="还需要你判断" items={plan.open_questions} /></div></details>
  </Card>
}

export default function PlanningPage({ root }: { root: Root | null }) {
  const rootId = root?.id
  const [report, setReport] = useState<PlanningReport | null>(null)
  const [loading, setLoading] = useState(true)
  const [analyzing, setAnalyzing] = useState(false)
  const [choiceOpen, setChoiceOpen] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(async () => {
    if (!rootId) { setReport(null); setLoading(false); return }
    setLoading(true)
    try {
      setReport(await api<PlanningReport>(`/planning?root_id=${encodeURIComponent(rootId)}`))
      setError('')
    } catch (reason) {
      if (reason instanceof ApiError && reason.code === 'NOT_FOUND') { setReport(null); setError('') }
      else setError(reason instanceof Error ? reason.message : '读取治理规划失败。')
    } finally { setLoading(false) }
  }, [rootId])
  useEffect(() => { void load() }, [load])

  const analyze = async (readConfig: boolean) => {
    if (!root) return
    setAnalyzing(true)
    try {
      let confirmationId: string | undefined
      if (readConfig) {
        const confirmation = await api<{ confirmation_id: string }>('/confirmations', { method: 'POST', ...jsonBody({ action: 'analyze_planning', object_id: root.id }) })
        confirmationId = confirmation.confirmation_id
      }
      const result = await api<PlanningReport>('/planning/analyze', { method: 'POST', ...jsonBody({ root_id: root.id, allow_project_config_read: readConfig, confirmation_id: confirmationId }) })
      setReport(result)
      setChoiceOpen(false)
      setError('')
      toast.success(readConfig ? '项目配置已核对，治理规划已更新' : '治理规划已生成，未读取项目配置正文')
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '分析未完成。')
    } finally { setAnalyzing(false) }
  }

  const exportReport = async () => {
    if (!report) return
    try {
      const result = await api<PlanningExport>(`/planning/${encodeURIComponent(report.id)}/export`)
      const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], { type: 'application/json' }))
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = `治理规划-${report.created_at.slice(0, 10)}.json`
      anchor.click()
      URL.revokeObjectURL(url)
      toast.success('规划报告已导出')
    } catch (reason) { toast.error(reason instanceof Error ? reason.message : '导出未完成。') }
  }

  const observedBytes = useMemo(() => report?.caches.reduce((sum, item) => sum + item.observed_bytes, 0) || 0, [report])
  if (!root) return <Card><EmptyState icon={<FolderSearch className="h-6 w-6" />} title="请选择一块磁盘" description="自动扫描完成后，这里会分析项目空间为什么增长，并给出统一安排缓存的建议。" /></Card>
  if (loading) return <div className="space-y-5"><div className="h-32 animate-pulse rounded-2xl bg-white dark:bg-slate-900" /><div className="h-72 animate-pulse rounded-2xl bg-white dark:bg-slate-900" /></div>

  return <div className="space-y-7">
    <section className="rounded-3xl bg-[#123b3c] p-6 text-white sm:p-8">
      <div className="flex flex-col justify-between gap-6 md:flex-row md:items-center"><div className="max-w-3xl"><div className="flex items-center gap-2 text-xs font-medium text-teal-100"><ShieldCheck className="h-4 w-4" />先理解成因，再决定是否调整</div><h2 className="mt-3 text-2xl font-semibold tracking-tight">把项目缓存当作一套系统来安排</h2><p className="mt-3 text-sm leading-6 text-teal-50/75">不仅找出大目录，还区分原始资料、依赖、构建产物和缓存，检查不同项目能否统一设置。这里只提供规划，不会修改项目或清理文件。</p></div>{report && <div className="flex shrink-0 flex-wrap gap-2"><Button variant="secondary" onClick={() => void exportReport()} className="border-white/20 bg-white/10 text-white hover:bg-white/20 dark:border-white/20 dark:bg-white/10 dark:text-white dark:hover:bg-white/20"><ArrowDownToLine className="h-4 w-4" />导出规划报告</Button><Button onClick={() => setChoiceOpen(true)} className="bg-white text-teal-900 hover:bg-teal-50 dark:bg-white dark:text-teal-900 dark:hover:bg-teal-50"><RefreshCw className="h-4 w-4" />更新规划</Button></div>}</div>
    </section>

    {error && <div role="alert" className="flex items-center justify-between gap-4 rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800 dark:border-rose-900 dark:bg-rose-950 dark:text-rose-200"><span>{error}</span><Button variant="ghost" size="small" onClick={() => void load()}>重试</Button></div>}

    {!report ? <Card><EmptyState icon={<FolderGit2 className="h-6 w-6" />} title={root.latest_scan ? '还没有治理规划' : '先完成一次扫描'} description={root.latest_scan ? '可以先只使用文件大小和位置进行分析，不读取项目配置正文；之后你可以再允许一次更准确的核对。' : '扫描只统计文件信息，不会修改内容。完成后即可开始治理分析。'} action={root.latest_scan ? <div className="flex flex-col items-center gap-3"><Button loading={analyzing} onClick={() => void analyze(false)}><Lightbulb className="h-4 w-4" />开始分析</Button><button onClick={() => setChoiceOpen(true)} className="min-h-11 rounded-lg px-3 text-sm text-teal-700 underline decoration-teal-300 underline-offset-4 outline-none hover:text-teal-900 focus-visible:ring-2 focus-visible:ring-teal-600 dark:text-teal-300">需要更准确的项目判断</button></div> : undefined} /></Card> : <>
      <section className="grid gap-4 sm:grid-cols-3">
        <Card className="p-5"><div className="flex items-center gap-2 text-sm text-slate-500 dark:text-slate-400"><FileStack className="h-4 w-4" />识别到的项目</div><p className="mt-2 text-2xl font-semibold text-slate-950 dark:text-white">{formatNumber(report.projects.length)} 个</p></Card>
        <Card className="p-5"><div className="flex items-center gap-2 text-sm text-slate-500 dark:text-slate-400"><Package className="h-4 w-4" />依赖、构建与缓存占用</div><p className="mt-2 text-2xl font-semibold text-slate-950 dark:text-white">{formatBytes(observedBytes)}</p><p className="mt-1 text-xs text-slate-400">观察到的大小不等于可清理空间</p></Card>
        <Card className="p-5"><div className="flex items-center gap-2 text-sm text-slate-500 dark:text-slate-400"><Info className="h-4 w-4" />仅调整设置现在可释放</div><p className="mt-2 text-2xl font-semibold text-slate-950 dark:text-white">0 B</p><p className="mt-1 text-xs text-slate-400">旧副本需要另行检查和授权</p></Card>
      </section>

      {report.warnings.length > 0 && <div className="flex items-start gap-3 rounded-2xl border border-blue-100 bg-blue-50/70 p-5 text-blue-900 dark:border-blue-900 dark:bg-blue-950/40 dark:text-blue-100"><Info className="mt-0.5 h-5 w-5 shrink-0" /><div><h2 className="text-sm font-medium">这份规划的准确程度</h2><ul className="mt-2 list-disc space-y-1 pl-5 text-sm leading-6 opacity-80">{report.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul><p className="mt-3 text-xs opacity-70">生成于 {fullDate(report.created_at)}</p></div></div>}

      <section><div className="mb-4"><h2 className="text-lg font-semibold text-slate-950 dark:text-white">空间为什么产生</h2><p className="mt-1 text-sm text-slate-500 dark:text-slate-400">按项目拆分用途；子项目单独计算，不重复算作父项目的未知资料</p></div>{report.projects.length ? <div className="grid items-start gap-5 xl:grid-cols-2">{report.projects.map((project) => <ProjectCard key={project.id} project={project} report={report} />)}</div> : <Card><EmptyState icon={<CircleHelp className="h-6 w-6" />} title="没有找到足够的项目证据" description="不会仅凭文件夹名称猜测项目或缓存用途。你可以在文件夹管理中告诉我这些内容的用途。" /></Card>}</section>

      <section><div className="mb-4"><h2 className="text-lg font-semibold text-slate-950 dark:text-white">统一安排与后续步骤</h2><p className="mt-1 text-sm text-slate-500 dark:text-slate-400">先核对兼容性，再单项目试运行；确认安全后才考虑逐项目统一</p></div>{report.plans.length ? <div className="space-y-5">{report.plans.map((plan) => <PlanCard key={plan.id} plan={plan} report={report} />)}</div> : <Card><EmptyState icon={<CheckCircle2 className="h-6 w-6" />} title="暂时没有可统一规划的项目缓存" description="当前证据不足以提出可靠的共享或统一设置方案，因此不会为了给出建议而猜测。" /></Card>}</section>
    </>}

    <Modal open={choiceOpen} onClose={() => { if (!analyzing) setChoiceOpen(false) }} title="选择本次分析的详细程度" description="两种方式都只读，不会修改项目设置，也不会移动或删除文件。">
      <div className="space-y-5"><div className="rounded-xl bg-slate-50 p-4 text-sm leading-6 text-slate-600 dark:bg-slate-800 dark:text-slate-300"><p className="font-medium text-slate-800 dark:text-slate-100">允许本次读取后，可以核对什么？</p><p className="mt-2">只读取 package.json、pyproject.toml、Cargo.toml 和 go.mod，单个文件最多 1 MiB。用于确认项目名称、工具版本和项目之间的关系，不读取源代码正文。</p></div><p className="text-xs leading-5 text-slate-500 dark:text-slate-400">即使允许读取，工具版本不兼容、权限不明或扫描覆盖不完整时，也只会给出检查建议，不会直接共享或清理。</p><div className="flex flex-col-reverse gap-3 sm:flex-row sm:justify-end"><Button variant="secondary" disabled={analyzing} onClick={() => void analyze(false)}>只看文件信息</Button><Button loading={analyzing} onClick={() => void analyze(true)}><ShieldCheck className="h-4 w-4" />允许本次读取并分析</Button></div></div>
    </Modal>
  </div>
}
