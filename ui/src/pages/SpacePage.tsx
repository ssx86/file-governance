import { useCallback, useEffect, useState } from 'react'
import { ArrowLeft, ArrowUpRight, ChevronRight, File, Folder, FolderOpen, RefreshCw, TrendingUp } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, Cell, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { Directory, FileItem, Root } from '../types'
import { api } from '../lib/api'
import { fileDate, fileName, formatBytes, formatNumber, fullDate, statusLabel } from '../lib/format'
import { Button, Card, EmptyState, Field, Pill, inputClass } from '../components/common'

const CHART_COLORS = ['#0f766e', '#2a9d8f', '#68b9ae', '#94cfc4', '#386fa4', '#6d9dc5', '#a1bdd4', '#cbd5e1']

type Growth = { comparable: boolean; warning?: string | null; changes: Array<{ path: string; byte_change: number; file_change: number }> }

export default function SpacePage({ root, onScan, scanning }: { root: Root | null; onScan: (root: Root) => void; scanning: boolean }) {
  const rootId = root?.id
  const latestScanId = root?.latest_scan?.id
  const [parent, setParent] = useState('.')
  const [directories, setDirectories] = useState<Directory[]>([])
  const [topDirectories, setTopDirectories] = useState<Directory[]>([])
  const [distribution, setDistribution] = useState<Array<{ name: string; value: number; files: number }>>([])
  const [files, setFiles] = useState<FileItem[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [growth, setGrowth] = useState<Growth | null>(null)
  const [growthMessage, setGrowthMessage] = useState('')
  const [query, setQuery] = useState('')
  const [sort, setSort] = useState<'size' | 'name' | 'newest' | 'oldest'>('size')

  const load = useCallback(async () => {
    if (!rootId || !latestScanId) return
    setLoading(true)
    setError('')
    try {
      const [childData, fileData, allData, context] = await Promise.all([
        api<Directory[]>(`/directories?root_id=${encodeURIComponent(rootId)}&parent=${encodeURIComponent(parent)}`),
        api<FileItem[]>(`/files?root_id=${encodeURIComponent(rootId)}&directory=${encodeURIComponent(parent)}&limit=50`),
        api<Directory[]>(`/directories?root_id=${encodeURIComponent(rootId)}&limit=30`),
        api<{ type_distribution: Array<{ extension: string; bytes: number; files: number }> }>(`/folders/context?root_id=${encodeURIComponent(rootId)}&path=${encodeURIComponent(parent)}&sample_limit=1`),
      ])
      setDirectories(childData)
      setFiles(fileData)
      setTopDirectories(allData.filter((item) => item.relative_path !== '.').slice(0, 7))
      setDistribution(context.type_distribution.map((item) => ({ name: item.extension === '（无扩展名）' ? '无扩展名' : item.extension, value: item.bytes, files: item.files })).slice(0, 8))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '读取空间分析失败。')
    } finally {
      setLoading(false)
    }
  }, [rootId, latestScanId, parent])

  useEffect(() => { setParent('.') }, [rootId])
  useEffect(() => { void load() }, [load])
  useEffect(() => {
    if (!rootId || !latestScanId) return
    setGrowth(null)
    setGrowthMessage('')
    api<Growth>(`/growth?root_id=${encodeURIComponent(rootId)}`).then(setGrowth).catch((reason: Error) => setGrowthMessage(reason.message))
  }, [rootId, latestScanId])

  if (!root) return <Card><EmptyState title="正在准备磁盘信息" description="所有磁盘会自动扫描，不需要添加位置。扫描完成后即可查看空间去向。" /></Card>
  if (!root.latest_scan) return <Card><EmptyState icon={<FolderOpen className="h-6 w-6" />} title={`「${root.logical_name}」还没有扫描结果`} description="扫描只读取文件名称、大小和修改时间，不会改动文件。" action={<Button loading={scanning} onClick={() => onScan(root)}><RefreshCw className="h-4 w-4" />开始扫描</Button>} /></Card>

  const breadcrumbs = parent === '.' ? [] : parent.split('/')
  const visibleFiles = files.filter((file) => file.relative_path.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())).sort((first, second) => {
    if (sort === 'name') return first.name.localeCompare(second.name, 'zh-CN')
    if (sort === 'newest') return (second.mtime_ns || 0) - (first.mtime_ns || 0)
    if (sort === 'oldest') return (first.mtime_ns || 0) - (second.mtime_ns || 0)
    return second.size_bytes - first.size_bytes
  })
  return (
    <div className="space-y-5">
      <Card className="p-5 sm:p-6">
        <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
          <div className="min-w-0">
            <div className="flex items-center gap-2 text-sm text-slate-500 dark:text-slate-400"><FolderOpen className="h-4 w-4 text-teal-700 dark:text-teal-400" /><span className="truncate">{root.path}</span></div>
            <div className="mt-3 flex flex-wrap items-center gap-1 text-sm">
              <button className="rounded-md px-2 py-1 font-medium text-teal-700 hover:bg-teal-50 dark:text-teal-300 dark:hover:bg-teal-950" onClick={() => setParent('.')}>{root.logical_name}</button>
              {breadcrumbs.map((part, index) => <span key={`${part}-${index}`} className="flex items-center gap-1"><ChevronRight className="h-3.5 w-3.5 text-slate-300" /><button className={`rounded-md px-2 py-1 ${index === breadcrumbs.length - 1 ? 'font-medium text-slate-900 dark:text-white' : 'text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800'}`} onClick={() => setParent(breadcrumbs.slice(0, index + 1).join('/'))}>{part}</button></span>)}
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-3"><div className="text-right"><p className="text-xl font-semibold text-slate-950 dark:text-white">{formatBytes(root.latest_scan.logical_bytes)}</p><p className="mt-1 text-xs text-slate-400">{formatNumber(root.latest_scan.file_count)} 个项目</p></div><Button variant="secondary" size="small" loading={scanning} onClick={() => onScan(root)}><RefreshCw className="h-4 w-4" />更新</Button></div>
        </div>
      </Card>

      <div className="flex flex-col justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-sm dark:border-slate-800 dark:bg-slate-900 sm:flex-row sm:items-center">
        <p className="text-slate-500 dark:text-slate-400">结果更新于 {fullDate(root.latest_scan.completed_at)}；文件此后可能有变化，操作前会再次核对。</p>
        <div className="flex shrink-0 flex-wrap gap-2">
          <Pill tone={root.latest_scan.status === 'completed' ? 'teal' : 'amber'}>{statusLabel(root.latest_scan.status)}</Pill>
          <Pill tone={root.latest_scan.error_count > 0 ? 'amber' : 'slate'}>{root.latest_scan.error_count > 0 ? `${formatNumber(root.latest_scan.error_count)} 项未能读取` : `已检查 ${Math.round(root.latest_scan.coverage_ratio * 100)}% 的内容`}</Pill>
        </div>
      </div>
      {root.latest_scan.error_summary && <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm leading-6 text-amber-800 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200">{root.latest_scan.error_summary} 未读取的内容没有计入统计，请更新扫描或检查访问权限。</div>}

      {error && <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700 dark:border-rose-900 dark:bg-rose-950 dark:text-rose-300">{error}</div>}

      <div className="grid gap-5 xl:grid-cols-[1.5fr_1fr]">
        <Card className="p-5 sm:p-6">
          <div className="mb-5"><h2 className="font-semibold text-slate-900 dark:text-white">哪些文件夹最占空间</h2><p className="mt-1 text-xs text-slate-500">按整个位置中的文件夹大小排序</p></div>
          {topDirectories.length ? <div className="h-64 w-full"><ResponsiveContainer width="100%" height="100%"><BarChart data={topDirectories} layout="vertical" margin={{ top: 0, right: 12, bottom: 0, left: 0 }}><CartesianGrid horizontal={false} stroke="#e2e8f0" strokeDasharray="3 3" /><XAxis type="number" tickFormatter={(value) => formatBytes(value, 0)} tick={{ fontSize: 11, fill: '#64748b' }} axisLine={false} tickLine={false} /><YAxis type="category" dataKey="relative_path" width={100} tickFormatter={(value) => fileName(value).slice(0, 14)} tick={{ fontSize: 11, fill: '#475569' }} axisLine={false} tickLine={false} /><Tooltip formatter={(value) => [formatBytes(Number(value)), '占用空间']} labelFormatter={(label) => fileName(String(label))} cursor={{ fill: '#f1f5f9' }} /><Bar dataKey="total_bytes" fill="#0f766e" radius={[0, 6, 6, 0]} maxBarSize={20} /></BarChart></ResponsiveContainer></div> : <EmptyState title="没有子文件夹" description="这个位置的文件都直接放在顶层。" />}
        </Card>
        <Card className="p-5 sm:p-6">
          <div className="mb-5"><h2 className="font-semibold text-slate-900 dark:text-white">文件类型</h2><p className="mt-1 text-xs text-slate-500">当前扫描结果的类型分布</p></div>
          {distribution.length ? <><div className="h-44"><ResponsiveContainer width="100%" height="100%"><PieChart><Pie data={distribution} dataKey="value" nameKey="name" innerRadius={52} outerRadius={76} paddingAngle={3} stroke="none">{distribution.map((entry, index) => <Cell key={entry.name} fill={CHART_COLORS[index % CHART_COLORS.length]} />)}</Pie><Tooltip formatter={(value) => formatBytes(Number(value))} /></PieChart></ResponsiveContainer></div><div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2">{distribution.slice(0, 6).map((entry, index) => <div key={entry.name} className="flex items-center justify-between gap-2 text-xs"><span className="flex min-w-0 items-center gap-2 text-slate-600 dark:text-slate-300"><i className="h-2 w-2 shrink-0 rounded-full" style={{ background: CHART_COLORS[index % CHART_COLORS.length] }} /><span className="truncate">{entry.name}</span></span><span className="text-slate-400">{formatBytes(entry.value, 0)}</span></div>)}</div></> : <EmptyState title="暂无类型统计" description="文件信息不足，暂时无法生成类型分布。" />}
        </Card>
      </div>

      <Card>
        <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4 dark:border-slate-800 sm:px-6"><div><h2 className="font-semibold text-slate-900 dark:text-white">当前位置的文件夹</h2><p className="mt-1 text-xs text-slate-500">点击名称可逐层查看</p></div>{parent !== '.' && <Button size="small" variant="ghost" onClick={() => setParent(parent.split('/').slice(0, -1).join('/') || '.')}><ArrowLeft className="h-4 w-4" />上一级</Button>}</div>
        {loading ? <div className="p-8 text-center text-sm text-slate-400">正在读取…</div> : directories.length ? <div className="divide-y divide-slate-100 dark:divide-slate-800">{directories.map((directory) => <button key={directory.relative_path} onClick={() => setParent(directory.relative_path)} className="group flex w-full items-center gap-3 px-5 py-4 text-left hover:bg-slate-50 focus:outline-none focus:bg-teal-50 dark:hover:bg-slate-800/60 sm:px-6"><div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-slate-100 text-slate-500 group-hover:bg-teal-50 group-hover:text-teal-700 dark:bg-slate-800 dark:text-slate-400"><Folder className="h-4 w-4" /></div><div className="min-w-0 flex-1"><p className="truncate text-sm font-medium text-slate-800 dark:text-slate-100">{fileName(directory.relative_path)}</p><p className="mt-1 text-xs text-slate-400">{formatNumber(directory.file_count)} 个文件{directory.error_count > 0 ? ` · ${directory.error_count} 项未能读取` : ''}</p></div><div className="text-right"><p className="text-sm font-medium text-slate-700 dark:text-slate-200">{formatBytes(directory.total_bytes)}</p><p className="mt-1 text-xs text-slate-400">{directory.coverage_ratio >= 1 ? '读取完整' : '部分数据'}</p></div><ChevronRight className="h-4 w-4 text-slate-300 group-hover:text-teal-600" /></button>)}</div> : <div className="px-6 py-8 text-center text-sm text-slate-400">当前位置没有子文件夹</div>}
      </Card>

      <Card>
        <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-800 sm:px-6"><h2 className="font-semibold text-slate-900 dark:text-white">文件清单</h2><p className="mt-1 text-xs text-slate-500">包含当前位置及其子文件夹，先读取最多 50 项，再按你的条件筛选和排序</p><div className="mt-4 grid gap-3 sm:grid-cols-2"><Field label="按名称筛选"><input className={inputClass} value={query} onChange={(event) => setQuery(event.target.value)} placeholder="输入文件名的一部分" /></Field><Field label="排序方式"><select className={inputClass} value={sort} onChange={(event) => setSort(event.target.value as typeof sort)}><option value="size">从大到小</option><option value="name">按名称</option><option value="newest">最近修改优先</option><option value="oldest">最早修改优先</option></select></Field></div></div>
        {visibleFiles.length ? <div className="divide-y divide-slate-100 dark:divide-slate-800">{visibleFiles.map((file) => <div key={file.relative_path} className="flex items-center gap-3 px-5 py-3.5 sm:px-6"><File className="h-4 w-4 shrink-0 text-slate-400" /><div className="min-w-0 flex-1"><p className="truncate text-sm text-slate-700 dark:text-slate-200" title={file.relative_path}>{file.name}</p><p className="mt-1 truncate text-xs text-slate-400 sm:hidden">{file.relative_path}</p><p className="mt-1 hidden text-xs text-slate-400 sm:block">{fileDate(file.mtime_ns)}</p></div><span className="shrink-0 text-sm font-medium text-slate-700 dark:text-slate-200">{formatBytes(file.size_bytes)}</span></div>)}</div> : <div className="px-6 py-8 text-center text-sm text-slate-400">{query ? '没有符合筛选条件的文件' : '没有文件'}</div>}
      </Card>

      <Card className="p-5 sm:p-6">
        <div className="flex items-center gap-3"><div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-50 text-blue-600 dark:bg-blue-950"><TrendingUp className="h-5 w-5" /></div><div><h2 className="font-semibold text-slate-900 dark:text-white">空间变化</h2><p className="mt-1 text-xs text-slate-500">比较最近两次完整扫描</p></div></div>
        {growth ? <div className="mt-5 divide-y divide-slate-100 dark:divide-slate-800">{growth.changes.length ? growth.changes.slice(0, 8).map((change) => <div key={change.path} className="flex items-center gap-4 py-3"><span className="min-w-0 flex-1 truncate text-sm text-slate-600 dark:text-slate-300">{fileName(change.path)}</span><Pill tone={change.byte_change > 0 ? 'amber' : 'teal'}><ArrowUpRight className={`h-3 w-3 ${change.byte_change < 0 ? 'rotate-90' : ''}`} />{change.byte_change > 0 ? '+' : ''}{formatBytes(change.byte_change)}</Pill></div>) : <p className="py-4 text-sm text-slate-500">最近两次扫描之间没有发现大小变化。</p>}</div> : <p className="mt-4 rounded-xl bg-slate-50 px-4 py-3 text-sm leading-6 text-slate-500 dark:bg-slate-800/70 dark:text-slate-400">{growthMessage || '正在比较…'}</p>}
      </Card>
    </div>
  )
}
