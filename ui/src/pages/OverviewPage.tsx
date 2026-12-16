import { ArrowRight, CheckCircle2, Database, FolderOpen, HardDrive, Lightbulb, RefreshCw, ShieldCheck } from 'lucide-react'
import type { Overview, Root, Volume } from '../types'
import { fileName, formatBytes, formatDate, formatNumber, riskLabel } from '../lib/format'
import { Button, Card, Meter, Pill } from '../components/common'

const normalizePath = (path: string) => path.replace(/[\\/]+$/, '').toLocaleLowerCase()
const riskRank: Record<string, number> = { normal: 0, unknown: 0, notice: 1, elevated: 2, critical: 3 }

export default function OverviewPage({ overview, loading, scanningRoot, onScan, onOpenRoot }: {
  overview: Overview | null
  loading: boolean
  scanningRoot: string | null
  onScan: (root: Root) => void
  onOpenRoot: (rootId: string, path: string) => void
}) {
  if (loading && !overview) {
    return <div className="grid gap-5 md:grid-cols-2"><div className="h-48 animate-pulse rounded-2xl bg-white dark:bg-slate-900" /><div className="h-48 animate-pulse rounded-2xl bg-white dark:bg-slate-900" /></div>
  }
  if (!overview) return null

  const rootForVolume = (volume: Volume) => overview.roots.find((root) => normalizePath(root.path) === normalizePath(volume.mountpoint)) || null
  const volumeRoots = overview.volumes.map(rootForVolume).filter((root): root is Root => Boolean(root))
  const customRoots = overview.roots.filter((root) => !volumeRoots.some((item) => item.id === root.id))
  const totalScanned = volumeRoots.reduce((sum, root) => sum + (root.latest_scan?.logical_bytes || 0), 0)
  const completedVolumes = volumeRoots.filter((root) => root.latest_scan).length
  const priorityVolume = [...overview.volumes].sort((first, second) => {
    const riskDifference = (riskRank[second.risk.level] || 0) - (riskRank[first.risk.level] || 0)
    if (riskDifference) return riskDifference
    return (first.free_bytes ?? Number.MAX_SAFE_INTEGER) - (second.free_bytes ?? Number.MAX_SAFE_INTEGER)
  })[0]
  const priorityRoot = priorityVolume ? rootForVolume(priorityVolume) : null
  const priorityRisk = priorityVolume?.risk.level || 'unknown'
  const needsAttention = ['notice', 'elevated', 'critical'].includes(priorityRisk)
  const openPriority = (path: string) => {
    if (priorityRoot) onOpenRoot(priorityRoot.id, path)
  }

  return <div className="space-y-7">
    <section className={`rounded-3xl border px-6 py-6 sm:px-8 ${needsAttention ? 'border-rose-200 bg-rose-50 dark:border-rose-950 dark:bg-rose-950/30' : 'border-teal-200 bg-teal-50 dark:border-teal-900 dark:bg-teal-950/30'}`}>
      <div className="flex flex-col justify-between gap-6 lg:flex-row lg:items-center">
        <div className="max-w-3xl">
          <div className={`flex items-center gap-2 text-xs font-medium ${needsAttention ? 'text-rose-700 dark:text-rose-300' : 'text-teal-700 dark:text-teal-300'}`}><ShieldCheck className="h-4 w-4" />所有磁盘已纳入自动监控</div>
          <h2 className="mt-3 text-2xl font-semibold tracking-tight text-slate-950 dark:text-white sm:text-3xl">{priorityVolume ? needsAttention ? `${priorityVolume.mountpoint} 只剩 ${formatBytes(priorityVolume.free_bytes)}，建议尽快处理` : '磁盘空间目前充足' : '正在读取磁盘信息'}</h2>
          <p className="mt-3 text-sm leading-6 text-slate-600 dark:text-slate-300">{priorityVolume ? needsAttention ? '先看最占空间的内容和清理建议。工具只提供方案，实际处理前仍会逐项核对并由你批准。' : '持续记录容量变化，并在后台更新文件信息。你可以直接查看任何一块盘的空间去向。' : '不需要添加磁盘，也不需要填写名称。'}</p>
        </div>
        {priorityRoot && <div className="flex shrink-0 flex-wrap gap-3"><Button onClick={() => openPriority('/cleanup')}>查看清理方案<ArrowRight className="h-4 w-4" /></Button><Button variant="secondary" onClick={() => openPriority('/space')}>分析空间去向</Button></div>}
      </div>
    </section>

    <section className="grid gap-4 md:grid-cols-3">
      <Card className="p-5"><div className="flex items-center gap-3"><Database className="h-5 w-5 text-teal-700 dark:text-teal-300" /><p className="text-sm text-slate-500 dark:text-slate-400">已统计的磁盘内容</p></div><p className="mt-3 text-2xl font-semibold text-slate-950 dark:text-white">{formatBytes(totalScanned)}</p><p className="mt-1 text-xs text-slate-400">扫描完成后持续更新</p></Card>
      <Card className="p-5"><div className="flex items-center gap-3"><RefreshCw className={`h-5 w-5 text-blue-600 ${overview.active_jobs ? 'animate-spin' : ''}`} /><p className="text-sm text-slate-500 dark:text-slate-400">自动文件扫描</p></div><p className="mt-3 text-2xl font-semibold text-slate-950 dark:text-white">{overview.active_jobs ? `${overview.active_jobs} 个任务进行中` : `${completedVolumes} / ${overview.volumes.length} 块盘已统计`}</p><p className="mt-1 text-xs text-slate-400">顺序执行，不需要手动添加</p></Card>
      <Card className="cursor-pointer p-5 transition hover:shadow-md" onClick={() => priorityRoot && openPriority('/cleanup')}><div className="flex items-center gap-3"><Lightbulb className="h-5 w-5 text-amber-600" /><p className="text-sm text-slate-500 dark:text-slate-400">值得检查的内容</p></div><p className="mt-3 text-2xl font-semibold text-slate-950 dark:text-white">{formatNumber(overview.active_recommendations)} 条建议</p><p className="mt-1 text-xs text-slate-400">查看原因和预计可释放空间</p></Card>
    </section>

    <section>
      <div className="mb-4"><h2 className="text-lg font-semibold text-slate-950 dark:text-white">每块盘的空间去向</h2><p className="mt-1 text-sm text-slate-500 dark:text-slate-400">容量、风险、扫描进度和最占空间的文件夹集中显示</p></div>
      <div className="grid gap-5 xl:grid-cols-2">
        {overview.volumes.map((volume) => {
          const root = rootForVolume(volume)
          const ratio = volume.used_ratio || 0
          const tone = volume.risk.level === 'critical' || volume.risk.level === 'elevated' ? 'rose' : volume.risk.level === 'notice' ? 'amber' : 'teal'
          const scanning = Boolean(root?.active_scan) || scanningRoot === root?.id
          return <Card key={volume.mountpoint} className="p-5 sm:p-6">
            <div className="flex items-start gap-4">
              <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300"><HardDrive className="h-5 w-5" /></div>
              <div className="min-w-0 flex-1"><div className="flex flex-wrap items-center justify-between gap-2"><h3 className="font-semibold text-slate-900 dark:text-white">{volume.mountpoint} <span className="ml-1 text-xs font-normal text-slate-400">{volume.filesystem}</span></h3><Pill tone={tone}>{riskLabel(volume.risk.level)}</Pill></div><div className="mt-4 flex items-end justify-between gap-4"><div><span className="text-2xl font-semibold text-slate-950 dark:text-white">{formatBytes(volume.free_bytes)}</span><span className="ml-2 text-sm text-slate-500">可用</span></div><span className="text-sm text-slate-500">共 {formatBytes(volume.total_bytes)}</span></div><Meter value={ratio} tone={tone} label={`${volume.mountpoint} 已使用 ${Math.round(ratio * 100)}%`} /><div className="mt-2 flex items-center justify-between text-xs text-slate-500"><span>已使用 {formatBytes(volume.used_bytes)}</span><span>{Math.round(ratio * 100)}%</span></div></div>
            </div>

            <div className="mt-5 border-t border-slate-100 pt-4 dark:border-slate-800">
              <div className="flex flex-wrap items-center justify-between gap-2"><p className="text-sm font-medium text-slate-800 dark:text-slate-100">最占空间的文件夹</p>{root?.latest_scan && <span className="text-xs text-slate-400">{formatBytes(root.latest_scan.logical_bytes)} · {formatNumber(root.latest_scan.file_count)} 个文件</span>}</div>
              {root?.top_directories?.length ? <div className="mt-3 space-y-2">{root.top_directories.map((directory) => <button key={directory.relative_path} onClick={() => onOpenRoot(root.id, '/space')} className="flex min-h-9 w-full items-center gap-3 rounded-lg px-2 text-left text-sm transition hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal-600 dark:hover:bg-slate-800"><FolderOpen className="h-4 w-4 shrink-0 text-slate-400" /><span className="min-w-0 flex-1 truncate text-slate-600 dark:text-slate-300">{fileName(directory.relative_path)}</span><span className="shrink-0 font-medium text-slate-700 dark:text-slate-200">{formatBytes(directory.total_bytes)}</span></button>)}</div> : <div className="mt-3 flex min-h-20 items-center gap-3 rounded-xl bg-slate-50 px-4 py-3 text-sm text-slate-500 dark:bg-slate-800/60 dark:text-slate-400"><RefreshCw className={`h-4 w-4 shrink-0 ${scanning ? 'animate-spin text-blue-600' : 'text-slate-400'}`} />{scanning ? '正在自动扫描，空间去向会在这里出现。' : root?.latest_scan ? '没有可显示的子文件夹。' : '等待自动扫描，不需要手动添加。'}</div>}
              <div className="mt-4 flex flex-wrap items-center justify-between gap-3"><p className="text-xs text-slate-400">{root?.latest_scan ? `更新于 ${formatDate(root.latest_scan.completed_at)}` : scanning ? '扫描期间仍可查看磁盘容量' : '文件信息尚未统计'}</p><div className="flex gap-2">{root && <Button size="small" variant="ghost" loading={scanningRoot === root.id} disabled={scanning} onClick={() => onScan(root)} aria-label={`更新 ${volume.mountpoint} 文件信息`}><RefreshCw className="h-3.5 w-3.5" /></Button>}{root && <Button size="small" variant="secondary" onClick={() => onOpenRoot(root.id, '/space')}>空间去向</Button>}{root && <Button size="small" variant="ghost" onClick={() => onOpenRoot(root.id, '/cleanup')}>清理方案<ArrowRight className="h-3.5 w-3.5" /></Button>}</div></div>
            </div>
          </Card>
        })}
      </div>
    </section>

    <section>
      <div className="mb-4 flex items-end justify-between gap-3"><div><h2 className="text-lg font-semibold text-slate-950 dark:text-white">优先检查</h2><p className="mt-1 text-sm text-slate-500 dark:text-slate-400">按预计占用排序，建议本身不会改动文件</p></div>{overview.active_recommendations > 3 && priorityRoot && <Button variant="ghost" size="small" onClick={() => openPriority('/cleanup')}>查看全部<ArrowRight className="h-4 w-4" /></Button>}</div>
      {overview.top_recommendations?.length ? <div className="grid gap-4 lg:grid-cols-3">{overview.top_recommendations.map((item) => <Card key={item.id} className="flex flex-col p-5"><div className="flex items-center justify-between gap-3"><Lightbulb className="h-5 w-5 text-amber-600" /><Pill tone="amber">{formatBytes(item.estimated_bytes)}</Pill></div><h3 className="mt-4 font-semibold text-slate-900 dark:text-white">{item.title}</h3><p className="mt-2 line-clamp-3 flex-1 text-sm leading-6 text-slate-500 dark:text-slate-400">{item.explanation}</p>{item.root_id && <Button className="mt-4 self-start" variant="ghost" size="small" onClick={() => onOpenRoot(item.root_id!, '/cleanup')}>核对这条建议<ArrowRight className="h-4 w-4" /></Button>}</Card>)}</div> : <Card className="flex items-center gap-3 p-5 text-sm text-slate-500 dark:text-slate-400"><CheckCircle2 className="h-5 w-5 shrink-0 text-teal-600" />{completedVolumes ? '暂时没有需要优先检查的建议。可以在清理中心重新分析。' : '扫描完成后，这里会直接列出值得检查的内容。'}</Card>}
    </section>

    {customRoots.length > 0 && <details className="rounded-2xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900"><summary className="min-h-11 cursor-pointer select-none py-2 text-sm font-medium text-slate-700 dark:text-slate-200">额外扫描的指定文件夹（{customRoots.length}）</summary><div className="mt-3 divide-y divide-slate-100 dark:divide-slate-800">{customRoots.map((root) => <div key={root.id} className="flex items-center gap-3 py-3"><FolderOpen className="h-4 w-4 text-slate-400" /><button className="min-w-0 flex-1 truncate text-left text-sm text-slate-600 hover:text-teal-700 dark:text-slate-300" onClick={() => onOpenRoot(root.id, '/space')}>{root.path}</button><span className="text-sm text-slate-500">{root.latest_scan ? formatBytes(root.latest_scan.logical_bytes) : '等待扫描'}</span></div>)}</div></details>}
  </div>
}
