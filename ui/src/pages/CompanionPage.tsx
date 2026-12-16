import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { Activity, ArrowRight, Check, CheckCircle2, Clipboard, Clock3, Copy, Database, Download, HardDrive, KeyRound, MessageSquareText, RefreshCw, ShieldCheck } from 'lucide-react'
import type { CollectionState, ConnectionInfo, Volume, WorkspaceBrief } from '../types'
import { api, downloadFile, jsonBody } from '../lib/api'
import { formatBytes, formatDate, riskLabel } from '../lib/format'
import { Button, Card, Meter, Pill } from '../components/common'

const normalizePath = (path: string) => path.replace(/[\\/]+$/, '').toLocaleLowerCase()
const joinPath = (root: string, relative: string) => {
  if (relative === '.') return root
  const separator = root.includes('\\') ? '\\' : '/'
  return `${root.replace(/[\\/]+$/, '')}${separator}${relative.replace(/[\\/]/g, separator)}`
}

async function copyText(value: string) {
  try {
    await navigator.clipboard.writeText(value)
    return
  } catch {
    const textArea = document.createElement('textarea')
    textArea.value = value
    textArea.setAttribute('readonly', '')
    textArea.style.position = 'fixed'
    textArea.style.opacity = '0'
    document.body.appendChild(textArea)
    textArea.focus()
    textArea.select()
    const copied = document.execCommand('copy')
    textArea.remove()
    if (!copied) throw new Error('COPY_FAILED')
  }
}

function stateText(state?: CollectionState) {
  if (!state) return { title: '等待自动登记', detail: '不需要手动添加磁盘', tone: 'slate' as const }
  if (state.baseline_status === 'running') return { title: '正在完整检查', detail: '可以离开页面，稍后自动更新', tone: 'blue' as const }
  if (state.baseline_status === 'completed_with_errors') return { title: '部分位置未能读取', detail: '结论会注明数据限制', tone: 'amber' as const }
  if (state.baseline_status === 'completed') return { title: '完整检查已完成', detail: state.observer_status === 'active' ? '同时持续记录文件变化' : '使用定期检查更新', tone: 'teal' as const }
  return { title: '等待首次完整检查', detail: '首次检查后才有空间统计', tone: 'slate' as const }
}

export default function CompanionPage() {
  const navigate = useNavigate()
  const [workspace, setWorkspace] = useState<WorkspaceBrief | null>(null)
  const [connection, setConnection] = useState<ConnectionInfo | null>(null)
  const [error, setError] = useState('')
  const [starting, setStarting] = useState(false)
  const [copied, setCopied] = useState('')
  const [manualCopy, setManualCopy] = useState<{ kind: string; value: string } | null>(null)

  const load = useCallback(async (quiet = false) => {
    try {
      const [brief, info] = await Promise.all([
        api<WorkspaceBrief>('/workspace'), api<ConnectionInfo>('/connection-info'),
      ])
      setWorkspace(brief)
      setConnection(info)
      setError('')
    } catch (reason) {
      if (!quiet) setError(reason instanceof Error ? reason.message : '无法读取本机状态。')
    }
  }, [])

  useEffect(() => { void load() }, [load])
  useEffect(() => {
    const timer = window.setInterval(() => void load(true), 10000)
    return () => window.clearInterval(timer)
  }, [load])

  const copy = async (value: string, kind: string) => {
    try {
      await copyText(value)
      setCopied(kind)
      setManualCopy(null)
      toast.success(kind === 'config' ? '连接配置已复制' : '开场问题已复制')
      window.setTimeout(() => setCopied(''), 1800)
    } catch {
      setManualCopy({ kind, value })
      toast.info('浏览器不允许自动复制，请在出现的文本框中手动复制。')
    }
  }

  const download = async () => {
    try {
      await downloadFile('/connection/skill', 'file-governance-skill.zip')
      toast.success('会话技能包已下载')
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '下载未完成。')
    }
  }

  const start = async () => {
    setStarting(true)
    try {
      await api('/collection/start', { method: 'POST', ...jsonBody() })
      toast.success('已开始更新所有磁盘，可以继续使用会话')
      await load(true)
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '更新未能启动。')
    } finally {
      setStarting(false)
    }
  }

  const volumeFor = (state: CollectionState): Volume | undefined => workspace?.volumes.find(
    (volume) => normalizePath(volume.mountpoint) === normalizePath(state.path),
  )

  if (error && !workspace) return <Card className="p-8"><p className="text-sm text-rose-700">{error}</p><Button className="mt-4" variant="secondary" onClick={() => void load()}>重新连接</Button></Card>
  if (!workspace || !connection) return <div className="grid gap-5 lg:grid-cols-2"><div className="h-72 animate-pulse rounded-3xl bg-white dark:bg-slate-900" /><div className="h-72 animate-pulse rounded-3xl bg-white dark:bg-slate-900" /></div>

  const running = workspace.collection.states.some((state) => state.baseline_status === 'running')
  return <div className="space-y-8">
    <section className="overflow-hidden rounded-3xl border border-teal-800/10 bg-[#eaf3ef] dark:border-teal-900 dark:bg-teal-950/30">
      <div className="grid gap-8 px-6 py-7 sm:px-8 lg:grid-cols-[1.05fr_.95fr] lg:px-10 lg:py-9">
        <div className="flex flex-col justify-center">
          <div className="flex items-center gap-2 text-sm font-medium text-teal-800 dark:text-teal-200"><MessageSquareText className="h-4 w-4" />会话是你的工作台</div>
          <h2 className="mt-4 max-w-xl text-3xl font-semibold leading-tight tracking-tight text-slate-950 dark:text-white">问清磁盘为什么变满，再决定怎么处理</h2>
          <p className="mt-4 max-w-xl text-base leading-7 text-slate-600 dark:text-slate-300">软件自动收集事实，会话助手分析项目、缓存和增长原因。任何真实清理或移动，都必须由你在这里核对并批准。</p>
          <div className="mt-6 flex flex-wrap items-center gap-3 text-sm text-slate-600 dark:text-slate-300"><CheckCircle2 className="h-4 w-4 text-teal-700" />本机服务运行中 <span className="text-slate-400">·</span> 版本 {connection.version}</div>
        </div>
        <Card className="border-white/70 p-5 shadow-sm dark:border-slate-700 sm:p-6">
          <h3 className="text-lg font-semibold text-slate-950 dark:text-white">第一次使用，只需两步</h3>
          <div className="mt-5 space-y-4">
            <div className="flex gap-3"><span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-teal-700 text-sm font-semibold text-white">1</span><div><p className="font-medium text-slate-800 dark:text-slate-100">连接你的会话助手</p><p className="mt-1 text-sm leading-6 text-slate-500 dark:text-slate-400">复制配置，添加到支持 MCP 的助手；再下载并加载会话技能。</p></div></div>
            <div className="flex gap-3"><span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-teal-700 text-sm font-semibold text-white">2</span><div><p className="font-medium text-slate-800 dark:text-slate-100">把下面的问题发给助手</p><p className="mt-1 text-sm leading-6 text-slate-500 dark:text-slate-400">它会先检查数据是否足够，再分析原因，不会直接清理。</p></div></div>
          </div>
          <div className="mt-5 flex flex-wrap gap-2"><Button onClick={() => void copy(connection.config_text, 'config')}>{copied === 'config' ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}复制连接配置</Button><Button variant="secondary" onClick={() => void download()}><Download className="h-4 w-4" />下载会话技能</Button></div>
          {manualCopy && <div className="mt-4 rounded-xl border border-teal-200 bg-white p-4 dark:border-teal-800 dark:bg-slate-900"><div className="flex items-center justify-between gap-3"><label htmlFor="manual-copy" className="text-sm font-medium text-slate-700 dark:text-slate-200">请复制{manualCopy.kind === 'config' ? '连接配置' : '开场问题'}</label><Button variant="ghost" size="small" onClick={() => setManualCopy(null)}>收起</Button></div><textarea id="manual-copy" aria-label="手动复制内容" readOnly value={manualCopy.value} onFocus={(event) => event.currentTarget.select()} className="mt-3 min-h-32 w-full resize-y rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-xs leading-5 text-slate-700 outline-none focus:border-teal-600 focus:ring-2 focus:ring-teal-600/20 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-200" /></div>}
          <div className="mt-4 rounded-xl bg-slate-50 p-4 dark:bg-slate-800/70"><p className="text-sm leading-6 text-slate-600 dark:text-slate-300">“{connection.starter_prompt}”</p><button onClick={() => void copy(connection.starter_prompt, 'prompt')} className="mt-3 inline-flex min-h-11 items-center gap-2 text-sm font-medium text-teal-700 outline-none hover:text-teal-900 focus-visible:ring-2 focus-visible:ring-teal-600 dark:text-teal-300"><Clipboard className="h-4 w-4" />复制这句话</button></div>
        </Card>
      </div>
    </section>

    <section>
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3"><div><h2 className="text-lg font-semibold text-slate-950 dark:text-white">自动采集状态</h2><p className="mt-1 text-sm leading-6 text-slate-500 dark:text-slate-400">{workspace.data_quality.message}</p></div><Button variant="secondary" loading={starting || running} onClick={() => void start()}><RefreshCw className="h-4 w-4" />{running ? '正在更新' : '更新所有磁盘'}</Button></div>
      <div className="grid gap-4 xl:grid-cols-2">
        {workspace.collection.states.map((state) => {
          const volume = volumeFor(state)
          const status = stateText(state)
          const ratio = volume?.used_ratio || 0
          const tone = volume?.risk.level === 'critical' || volume?.risk.level === 'elevated' ? 'rose' : volume?.risk.level === 'notice' ? 'amber' : 'teal'
          return <Card key={state.root_id} className="p-5 sm:p-6">
            <div className="flex items-start gap-4"><div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300"><HardDrive className="h-5 w-5" /></div><div className="min-w-0 flex-1"><div className="flex flex-wrap items-center justify-between gap-2"><h3 className="text-base font-semibold text-slate-900 dark:text-white">{state.path}</h3><Pill tone={tone}>{volume ? riskLabel(volume.risk.level) : status.title}</Pill></div>{volume && <div className="mt-4"><div className="flex items-end justify-between gap-3"><span className="text-2xl font-semibold text-slate-950 dark:text-white">{formatBytes(volume.free_bytes)} <span className="text-sm font-normal text-slate-500">可用</span></span><span className="text-sm text-slate-500">共 {formatBytes(volume.total_bytes)}</span></div><div className="mt-3"><Meter value={ratio} tone={tone} label={`${state.path} 已使用 ${Math.round(ratio * 100)}%`} /></div></div>}</div></div>
            <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4 dark:border-slate-800"><div><p className="text-sm font-medium text-slate-700 dark:text-slate-200">{status.title}</p><p className="mt-1 text-xs leading-5 text-slate-400">{status.detail}{state.last_full_calibration_at ? ` · ${formatDate(state.last_full_calibration_at)}` : ''}</p></div><Activity className={`h-4 w-4 ${state.observer_status === 'active' ? 'text-teal-600' : 'text-slate-300'}`} /></div>
            {state.limitations.length > 0 && <p className="mt-3 text-xs leading-5 text-amber-700 dark:text-amber-300">{state.limitations[0]}</p>}
          </Card>
        })}
      </div>
    </section>

    <section className="grid gap-5 lg:grid-cols-[1.4fr_.6fr]">
      <Card className="p-5 sm:p-6"><div className="flex items-center gap-3"><Database className="h-5 w-5 text-teal-700 dark:text-teal-300" /><div><h2 className="font-semibold text-slate-900 dark:text-white">交给会话分析的最新线索</h2><p className="mt-1 text-xs text-slate-400">父子目录已去重；这些是需要解释的变化，不是直接清理名单</p></div></div>
        {workspace.growth.length ? <div className="mt-5 space-y-4">{workspace.growth.flatMap((item) => item.top_drivers.slice(0, 3).map((driver) => <div key={`${item.root_id}-${driver.path}`} className="flex items-center gap-4 rounded-xl bg-slate-50 px-4 py-3 dark:bg-slate-800/60"><div className="min-w-0 flex-1"><p className="truncate text-sm font-medium text-slate-700 dark:text-slate-200">{joinPath(item.path, driver.path)}</p>{driver.related_project && <p className="mt-1 text-xs text-slate-400">关联项目：{driver.related_project.project_root_relative_path}</p>}</div><span className={`text-sm font-semibold ${driver.byte_change >= 0 ? 'text-amber-700 dark:text-amber-300' : 'text-teal-700 dark:text-teal-300'}`}>{driver.byte_change >= 0 ? '+' : '−'}{formatBytes(Math.abs(driver.byte_change))}</span></div>))}</div> : <div className="mt-5 rounded-xl bg-slate-50 p-5 dark:bg-slate-800/60"><p className="text-sm font-medium text-slate-700 dark:text-slate-200">还不能判断增长原因</p><p className="mt-2 text-sm leading-6 text-slate-500 dark:text-slate-400">{workspace.next_steps[0]}</p></div>}
      </Card>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-1">
        <Card className="p-5"><div className="flex items-center gap-2 text-sm text-slate-500 dark:text-slate-400"><Clock3 className="h-4 w-4" />已保存的分析</div><p className="mt-3 text-2xl font-semibold text-slate-950 dark:text-white">{workspace.saved_analysis.length}</p><p className="mt-1 text-xs leading-5 text-slate-400">后续会话会读取并重新验证</p></Card>
        <Card className="p-5"><div className="flex items-center gap-2 text-sm text-slate-500 dark:text-slate-400"><KeyRound className="h-4 w-4" />等待你授权</div><p className="mt-3 text-2xl font-semibold text-slate-950 dark:text-white">{workspace.pending_authorization_requests}</p><Button className="mt-3 px-0" variant="ghost" size="small" onClick={() => navigate('/permissions')}>去核对<ArrowRight className="h-4 w-4" /></Button></Card>
      </div>
    </section>

    <section className="flex items-start gap-3 rounded-2xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900"><ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-teal-700 dark:text-teal-300" /><div><h2 className="text-sm font-semibold text-slate-800 dark:text-slate-100">你的文件仍由你决定</h2><p className="mt-1 text-sm leading-6 text-slate-500 dark:text-slate-400">{connection.privacy} 会话不能批准自己的清理请求。</p></div></section>
  </div>
}
