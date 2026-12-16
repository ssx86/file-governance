import { useCallback, useEffect, useState } from 'react'
import { Archive, ArrowRight, CheckCircle2, Copy, FileCheck2, Files, Info, Lightbulb, ShieldCheck, Trash2, X } from 'lucide-react'
import { toast } from 'sonner'
import type { Capabilities, DuplicateCandidate, DuplicateGroups, Recommendation, Root } from '../types'
import { api, jsonBody } from '../lib/api'
import { formatBytes, fullDate, recommendationRiskLabel, recoverabilityLabel, sourceLabel } from '../lib/format'
import { Button, Card, EmptyState, Pill } from '../components/common'
import CleanupPlanner from './CleanupPlanner'

export default function CleanupPage({ root, onChanged }: { root: Root | null; onChanged: () => void }) {
  const rootId = root?.id
  const latestScanId = root?.latest_scan?.id
  const [recommendations, setRecommendations] = useState<Recommendation[]>([])
  const [candidates, setCandidates] = useState<DuplicateCandidate[]>([])
  const [groups, setGroups] = useState<DuplicateGroups>({ duplicate_groups: [], hardlink_groups: [] })
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null)
  const [generating, setGenerating] = useState(false)
  const [verifying, setVerifying] = useState(false)

  const load = useCallback(async () => {
    if (!rootId) return
    try {
      const [recommendationData, candidateData, groupData, capabilityData] = await Promise.all([
        api<Recommendation[]>(`/recommendations?root_id=${encodeURIComponent(rootId)}&status=active`),
        latestScanId ? api<DuplicateCandidate[]>(`/duplicates/candidates?root_id=${encodeURIComponent(rootId)}`) : Promise.resolve([]),
        latestScanId ? api<DuplicateGroups>(`/duplicates/groups?root_id=${encodeURIComponent(rootId)}`) : Promise.resolve({ duplicate_groups: [], hardlink_groups: [] }),
        api<Capabilities>('/capabilities'),
      ])
      setRecommendations(recommendationData)
      setCandidates(candidateData)
      setGroups(groupData)
      setCapabilities(capabilityData)
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '读取清理建议失败。')
    }
  }, [rootId, latestScanId])
  useEffect(() => { void load() }, [load])

  const generate = async () => {
    if (!root) return
    setGenerating(true)
    try {
      const result = await api<Recommendation[]>('/recommendations/generate', { method: 'POST', ...jsonBody({ root_id: root.id }) })
      setRecommendations(result)
      toast.success('清理建议已更新')
      onChanged()
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '分析未完成。')
    } finally {
      setGenerating(false)
    }
  }

  const dismiss = async (id: string) => {
    try {
      await api(`/recommendations/${id}`, { method: 'DELETE' })
      setRecommendations((items) => items.filter((item) => item.id !== id))
      toast.success('已暂不处理这条建议')
      onChanged()
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '操作未完成。')
    }
  }

  const verify = async () => {
    if (!root) return
    setVerifying(true)
    try {
      await api('/duplicates/verify', { method: 'POST', ...jsonBody({ root_id: root.id }) })
      const result = await api<DuplicateGroups>(`/duplicates/groups?root_id=${encodeURIComponent(root.id)}`)
      setGroups(result)
      toast.success('重复内容核对完成')
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '核对未完成。')
    } finally {
      setVerifying(false)
    }
  }

  if (!root) return <Card><EmptyState title="正在准备清理分析" description="所有磁盘会自动扫描，完成后这里会列出大文件、重复内容和值得检查的项目。" /></Card>
  return <div className="space-y-6">
    {!capabilities?.cleanup && <div className="flex items-start gap-3 rounded-2xl border border-teal-100 bg-teal-50/70 p-5 text-teal-900 dark:border-teal-900 dark:bg-teal-950/40 dark:text-teal-100"><ShieldCheck className="mt-0.5 h-5 w-5 shrink-0" /><div><h2 className="font-medium">先分析、再决定，不会直接删除</h2><p className="mt-1 text-sm leading-6 opacity-80">{capabilities?.message || '当前提供只读分析和清理建议。实际文件操作尚未开放。'}</p></div></div>}

    <CleanupPlanner root={root} />

    <section>
      <div className="mb-4 flex flex-col justify-between gap-3 sm:flex-row sm:items-end"><div><h2 className="text-lg font-semibold text-slate-950 dark:text-white">值得检查的内容</h2><p className="mt-1 text-sm text-slate-500">建议会说明原因，你可以随时暂不处理</p></div><Button variant="secondary" size="small" loading={generating} disabled={!root.latest_scan} onClick={generate}><Lightbulb className="h-4 w-4" />更新清理建议</Button></div>
      {recommendations.length ? <div className="grid gap-4 lg:grid-cols-2">{recommendations.map((item) => <Card key={item.id} className="flex flex-col p-5"><div className="flex items-start justify-between gap-3"><div className="flex h-10 w-10 items-center justify-center rounded-xl bg-amber-50 text-amber-600 dark:bg-amber-950"><Archive className="h-5 w-5" /></div><Pill tone="amber">{formatBytes(item.estimated_bytes)}</Pill></div><h3 className="mt-4 font-semibold text-slate-900 dark:text-white">{item.title}</h3><p className="mt-2 flex-1 text-sm leading-6 text-slate-500 dark:text-slate-400">{item.explanation}</p>{item.relative_path && <p className="mt-3 truncate rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-500 dark:bg-slate-800 dark:text-slate-400" title={item.relative_path}>{item.relative_path}</p>}<dl className="mt-4 grid gap-2 text-xs leading-5 text-slate-500 dark:text-slate-400"><div className="flex justify-between gap-3"><dt>风险</dt><dd>{recommendationRiskLabel(item.risk)}</dd></div><div className="flex justify-between gap-3"><dt>恢复</dt><dd className="text-right">{recoverabilityLabel(item.recoverability)}</dd></div><div className="flex justify-between gap-3"><dt>生成时间</dt><dd>{fullDate(item.generated_at)}</dd></div></dl><div className="mt-5 flex items-center justify-between border-t border-slate-100 pt-4 dark:border-slate-800"><span className="text-xs text-slate-400">{sourceLabel(item.source)}</span><Button variant="ghost" size="small" onClick={() => dismiss(item.id)}><X className="h-3.5 w-3.5" />暂不处理</Button></div></Card>)}</div> : <Card><EmptyState icon={<Lightbulb className="h-6 w-6" />} title="暂时没有清理建议" description={root.latest_scan ? '点击“更新清理建议”，检查占用较大的文件和已确认的重复内容线索。' : '完成一次扫描后即可分析。'} action={root.latest_scan ? <Button loading={generating} onClick={generate}>开始分析</Button> : undefined} /></Card>}
    </section>

    <section>
      <div className="mb-4 flex flex-col justify-between gap-3 sm:flex-row sm:items-end"><div><h2 className="text-lg font-semibold text-slate-950 dark:text-white">重复文件核对</h2><p className="mt-1 text-sm text-slate-500">先比较大小，再读取内容确认，避免误判</p></div><Button variant="secondary" size="small" loading={verifying} disabled={!candidates.length} onClick={verify}><FileCheck2 className="h-4 w-4" />核对重复内容</Button></div>
      <Card>
        {candidates.length ? <div className="divide-y divide-slate-100 dark:divide-slate-800">{candidates.map((candidate, index) => <div key={`${candidate.size_bytes}-${index}`} className="p-5 sm:px-6"><div className="flex items-center gap-4"><div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-blue-600 dark:bg-blue-950"><Copy className="h-5 w-5" /></div><div className="min-w-0 flex-1"><h3 className="text-sm font-medium text-slate-900 dark:text-white">{candidate.path_count} 个大小相同的文件</h3><p className="mt-1 text-xs text-slate-400">{candidate.message}</p></div><span className="text-sm font-medium text-slate-700 dark:text-slate-200">{formatBytes(candidate.size_bytes)} / 个</span></div><details className="mt-3 text-xs text-slate-500"><summary className="cursor-pointer select-none rounded-lg py-1 text-teal-700 outline-none focus:ring-2 focus:ring-teal-600 dark:text-teal-300">查看文件位置</summary><ul className="mt-2 space-y-2 rounded-xl bg-slate-50 p-3 dark:bg-slate-800">{candidate.paths.map((path) => <li key={path} className="break-all">{path}</li>)}</ul></details></div>)}</div> : <EmptyState icon={<Files className="h-6 w-6" />} title="没有发现大小相同的候选文件" description="这不代表一定没有重复内容；当前只把相同大小的普通文件列为候选。" />}
      </Card>
    </section>

    {(groups.duplicate_groups.length > 0 || groups.hardlink_groups.length > 0) && <section><div className="mb-4"><h2 className="text-lg font-semibold text-slate-950 dark:text-white">内容核对结果</h2><p className="mt-1 text-sm text-slate-500">只有内容完全一致的文件才会出现在这里</p></div><div className="space-y-4">{groups.duplicate_groups.map((group) => <Card key={group.sha256} className="p-5 sm:p-6"><div className="flex items-center justify-between gap-4"><div className="flex items-center gap-3"><CheckCircle2 className="h-5 w-5 text-teal-600" /><h3 className="font-medium text-slate-900 dark:text-white">确认 {group.copies.length} 份相同内容</h3></div><Pill tone="teal">多余副本约 {formatBytes(group.potential_bytes)}</Pill></div><div className="mt-4 space-y-2">{group.copies.map((copy) => <div key={copy.path} className="flex items-center justify-between gap-4 rounded-xl bg-slate-50 px-4 py-3 text-sm dark:bg-slate-800"><span className="min-w-0 break-all text-slate-600 dark:text-slate-300">{copy.path}</span><span className="shrink-0 text-xs text-slate-400">{formatBytes(copy.size_bytes)}</span></div>)}</div><p className="mt-4 flex items-start gap-2 text-xs leading-5 text-slate-500"><Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />处理前需要指定保留哪一份。这里不会替你自动选择。</p></Card>)}{groups.hardlink_groups.map((group, index) => <Card key={index} className="p-5"><div className="flex items-start gap-3"><Files className="mt-0.5 h-5 w-5 text-blue-600" /><div><h3 className="font-medium text-slate-900 dark:text-white">多个名称指向同一份数据</h3><p className="mt-2 text-sm leading-6 text-slate-500">{group.message}，不能按普通重复副本计算可释放空间。</p><ul className="mt-3 space-y-1 text-xs text-slate-400">{group.paths.map((path) => <li key={path}>{path}</li>)}</ul></div></div></Card>)}</div></section>}
    <div className="flex items-center justify-center gap-2 py-2 text-xs text-slate-400"><Trash2 className="h-3.5 w-3.5" />任何清理建议都不会自行执行 <ArrowRight className="h-3 w-3" /></div>
  </div>
}
