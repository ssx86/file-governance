import { useEffect, useState } from 'react'
import { Navigate, Route, Routes, useLocation, useNavigate } from 'react-router'
import { Toaster } from './components/ui/sonner'
import { CheckCircle2, HardDrive, History, KeyRound, Menu, MessageSquareText, Moon, RefreshCw, RotateCcw, Settings, ShieldCheck, Sun, X } from 'lucide-react'
import CompanionPage from './pages/CompanionPage'
import JobsPage from './pages/JobsPage'
import { PermissionsPage, RecoveryPage, SettingsPage } from './pages/InfoPages'

const navigation = [
  { path: '/', label: '会话与采集', icon: MessageSquareText },
  { path: '/jobs', label: '任务记录', icon: History },
]
const secondaryNavigation = [
  { path: '/permissions', label: '操作许可', icon: KeyRound },
  { path: '/recovery', label: '恢复中心', icon: RotateCcw },
  { path: '/settings', label: '设置', icon: Settings },
]
const pageTitles: Record<string, { title: string; description: string }> = {
  '/': { title: '会话与采集', description: '在会话中分析原因；在这里连接、查看采集状态并保留最终决定' },
  '/jobs': { title: '任务记录', description: '查看自动检查和文件处理的实际进度与结果' },
  '/permissions': { title: '操作许可', description: '核对并控制每一次真实文件处理' },
  '/recovery': { title: '恢复中心', description: '恢复由本工具移动、隔离或回收的文件' },
  '/settings': { title: '设置', description: '管理风险提醒、本机数据和安全选项' },
}

export default function App() {
  const location = useLocation()
  const navigate = useNavigate()
  const [refreshKey, setRefreshKey] = useState(0)
  const [mobileOpen, setMobileOpen] = useState(false)
  const [dark, setDark] = useState(() => localStorage.getItem('file-governance-theme') === 'dark' || (!localStorage.getItem('file-governance-theme') && window.matchMedia('(prefers-color-scheme: dark)').matches))

  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark)
    localStorage.setItem('file-governance-theme', dark ? 'dark' : 'light')
  }, [dark])
  useEffect(() => {
    if (!mobileOpen) return
    const closeOnEscape = (event: KeyboardEvent) => { if (event.key === 'Escape') setMobileOpen(false) }
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [mobileOpen])

  const page = pageTitles[location.pathname] || pageTitles['/']
  const renderNavigation = (items: typeof navigation) => items.map((item) => {
    const active = location.pathname === item.path
    return <button key={item.path} onClick={() => { setMobileOpen(false); navigate(item.path) }} className={`group flex h-11 w-full items-center gap-3 rounded-xl px-3 text-sm font-medium outline-none transition focus-visible:ring-2 focus-visible:ring-teal-600 ${active ? 'bg-teal-50 text-teal-800 dark:bg-teal-950 dark:text-teal-200' : 'text-slate-500 hover:bg-slate-50 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800/70 dark:hover:text-white'}`}><item.icon className={`h-[18px] w-[18px] ${active ? 'text-teal-700 dark:text-teal-300' : 'text-slate-400 group-hover:text-slate-600'}`} /><span>{item.label}</span></button>
  })

  return <div className="min-h-screen bg-[#f5f7f7] text-slate-900 dark:bg-slate-950 dark:text-slate-100">
    <Toaster position="top-right" richColors closeButton />
    {mobileOpen && <button aria-label="关闭导航" className="fixed inset-0 z-30 bg-slate-950/30 backdrop-blur-sm lg:hidden" onClick={() => setMobileOpen(false)} />}
    <aside className={`fixed inset-y-0 left-0 z-40 flex w-64 flex-col border-r border-slate-200/80 bg-white transition-transform dark:border-slate-800 dark:bg-slate-900 lg:translate-x-0 ${mobileOpen ? 'translate-x-0' : '-translate-x-full'}`}>
      <div className="flex h-20 items-center gap-3 px-5"><div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#123b3c] text-teal-100"><HardDrive className="h-5 w-5" /></div><div><div className="font-semibold tracking-tight text-slate-950 dark:text-white">File Governance</div><div className="mt-0.5 text-[11px] tracking-wide text-slate-400">文件与磁盘管理</div></div><button className="ml-auto rounded-lg p-2 text-slate-400 hover:bg-slate-100 lg:hidden" onClick={() => setMobileOpen(false)} aria-label="关闭"><X className="h-5 w-5" /></button></div>
      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4" aria-label="主要导航">{renderNavigation(navigation)}<div className="px-3 pb-2 pt-6 text-[11px] font-medium tracking-wider text-slate-400">安全控制</div>{renderNavigation(secondaryNavigation)}</nav>
      <div className="m-4 rounded-2xl bg-slate-50 p-4 dark:bg-slate-800/60"><div className="flex items-center gap-2 text-xs font-medium text-slate-700 dark:text-slate-200"><ShieldCheck className="h-4 w-4 text-teal-600" />自动管理所有磁盘</div><p className="mt-2 text-xs leading-5 text-slate-400">只读取文件信息；任何真实处理都要你批准。</p></div>
    </aside>

    <div className="min-h-screen lg:pl-64">
      <header className="sticky top-0 z-20 border-b border-slate-200/70 bg-[#f5f7f7]/90 backdrop-blur-xl dark:border-slate-800 dark:bg-slate-950/90">
        <div className="flex min-h-20 items-center gap-3 px-4 py-3 sm:px-6 lg:px-8"><button className="rounded-xl p-2 text-slate-500 hover:bg-white dark:hover:bg-slate-900 lg:hidden" onClick={() => setMobileOpen(true)} aria-label="打开导航"><Menu className="h-5 w-5" /></button><div className="min-w-0 flex-1"><h1 className="truncate text-xl font-semibold tracking-tight text-slate-950 dark:text-white">{page.title}</h1><p className="mt-1 hidden truncate text-xs text-slate-500 sm:block">{page.description}</p></div>
          <button onClick={() => setRefreshKey((value) => value + 1)} className="rounded-xl p-2.5 text-slate-500 outline-none transition hover:bg-white hover:text-slate-900 focus:ring-2 focus:ring-teal-600 dark:hover:bg-slate-900 dark:hover:text-white" aria-label="刷新数据"><RefreshCw className="h-[18px] w-[18px]" /></button>
          <button onClick={() => setDark(!dark)} className="rounded-xl p-2.5 text-slate-500 outline-none transition hover:bg-white hover:text-slate-900 focus:ring-2 focus:ring-teal-600 dark:hover:bg-slate-900 dark:hover:text-white" aria-label={dark ? '切换到浅色模式' : '切换到深色模式'}>{dark ? <Sun className="h-[18px] w-[18px]" /> : <Moon className="h-[18px] w-[18px]" />}</button>
        </div>
      </header>
      <main className="mx-auto max-w-[1440px] p-4 sm:p-6 lg:p-8">
        <Routes key={refreshKey}>
          <Route path="/" element={<CompanionPage />} />
          <Route path="/jobs" element={<JobsPage />} />
          <Route path="/permissions" element={<PermissionsPage />} />
          <Route path="/recovery" element={<RecoveryPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
      <footer className="flex items-center justify-center gap-2 px-4 pb-8 pt-2 text-xs text-slate-400"><CheckCircle2 className="h-3.5 w-3.5 text-teal-600" />自动检查只读取信息，文件不会因一条建议而被改动</footer>
    </div>
  </div>
}
