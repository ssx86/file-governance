import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { BookOpenCheck, Check, ChevronRight, CircleHelp, FolderCog, Search, Tags } from 'lucide-react'
import { toast } from 'sonner'
import type { Directory, Profile, Question, Root, Rule } from '../types'
import { api, jsonBody } from '../lib/api'
import { fileName, formatBytes, importanceLabel, retentionLabel, sensitivityLabel, sourceLabel } from '../lib/format'
import { Button, Card, EmptyState, Field, Modal, Pill, inputClass } from '../components/common'

type ProfileForm = {
  purpose: string
  origin: string
  importance: string
  sensitivity: string
  retention_policy: string
}

const emptyForm: ProfileForm = { purpose: '', origin: '', importance: 'unknown', sensitivity: 'unknown', retention_policy: 'unspecified' }

function QuestionCard({ question, rootName, onAnswered }: { question: Question; rootName: string; onAnswered: () => void }) {
  const [answer, setAnswer] = useState('')
  const [note, setNote] = useState('')
  const [saving, setSaving] = useState(false)
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!answer.trim()) return
    setSaving(true)
    try {
      const confirmation = await api<{ confirmation_id: string }>('/confirmations', {
        method: 'POST', ...jsonBody({ action: 'answer_question', object_id: question.id }),
      })
      await api(`/questions/${question.id}/answer`, {
        method: 'POST', ...jsonBody({ answer, note: note || null, confirmation_id: confirmation.confirmation_id }),
      })
      toast.success('回答已保存')
      onAnswered()
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '回答未保存，请重试。')
    } finally {
      setSaving(false)
    }
  }
  return <Card className="p-5 sm:p-6">
    <div className="flex items-start gap-3"><div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-blue-600 dark:bg-blue-950"><CircleHelp className="h-4 w-4" /></div><div><Pill tone="blue">{rootName} · {fileName(question.relative_path)}</Pill><h3 className="mt-3 font-medium leading-6 text-slate-900 dark:text-white">{question.question}</h3></div></div>
    <form onSubmit={submit} className="mt-5 space-y-4">
      <Field label="你的回答">
        {question.options.length ? <div className="flex flex-wrap gap-2">{question.options.map((option) => <button type="button" key={option} onClick={() => setAnswer(option)} className={`rounded-xl border px-3 py-2 text-sm ${answer === option ? 'border-teal-600 bg-teal-50 text-teal-800 dark:bg-teal-950 dark:text-teal-200' : 'border-slate-200 text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800'}`}>{option}</button>)}</div> : <input autoComplete="off" className={inputClass} value={answer} onChange={(event) => setAnswer(event.target.value)} placeholder="用你自己的话说明即可" required />}
      </Field>
      {question.options.length > 0 && <input aria-label="其他回答" className={inputClass} value={answer} onChange={(event) => setAnswer(event.target.value)} placeholder="也可以输入其他回答" required />}
      <Field label="补充说明（可不填）"><textarea className={`${inputClass} h-20 resize-none py-3`} value={note} onChange={(event) => setNote(event.target.value)} placeholder="例如：这些文件需要保留到项目结束" /></Field>
      <div className="flex justify-end"><Button type="submit" loading={saving} disabled={!answer.trim()}><Check className="h-4 w-4" />保存回答</Button></div>
    </form>
  </Card>
}

export default function FoldersPage({ root, mode, onChanged }: { root: Root | null; mode: 'folders' | 'questions'; onChanged: () => void }) {
  const rootId = root?.id
  const latestScanId = root?.latest_scan?.id
  const [directories, setDirectories] = useState<Directory[]>([])
  const [profiles, setProfiles] = useState<Profile[]>([])
  const [questions, setQuestions] = useState<Question[]>([])
  const [rules, setRules] = useState<Rule[]>([])
  const [search, setSearch] = useState('')
  const [selected, setSelected] = useState<Directory | null>(null)
  const [form, setForm] = useState<ProfileForm>(emptyForm)
  const [saving, setSaving] = useState(false)

  const load = useCallback(async () => {
    if (!rootId) return
    try {
      const [directoryData, profileData, questionData, ruleData] = await Promise.all([
        latestScanId ? api<Directory[]>(`/directories?root_id=${encodeURIComponent(rootId)}&limit=200`) : Promise.resolve([]),
        api<Profile[]>(`/profiles?root_id=${encodeURIComponent(rootId)}`),
        api<Question[]>(`/questions?root_id=${encodeURIComponent(rootId)}&status=pending`),
        api<Rule[]>('/rules'),
      ])
      setDirectories(directoryData)
      setProfiles(profileData)
      setQuestions(questionData)
      setRules(ruleData)
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '读取文件夹信息失败。')
    }
  }, [rootId, latestScanId])
  useEffect(() => { void load() }, [load])

  const filtered = useMemo(() => directories.filter((item) => item.relative_path.toLowerCase().includes(search.toLowerCase())), [directories, search])
  const openProfile = (directory: Directory) => {
    const profile = profiles.find((item) => item.relative_path === directory.relative_path)
    setSelected(directory)
    setForm(profile ? { purpose: profile.purpose || '', origin: profile.origin || '', importance: profile.importance, sensitivity: profile.sensitivity, retention_policy: profile.retention_policy } : emptyForm)
  }
  const saveProfile = async (event: FormEvent) => {
    event.preventDefault()
    if (!root || !selected) return
    setSaving(true)
    try {
      const objectId = `${root.id}:${selected.relative_path}`
      const confirmation = await api<{ confirmation_id: string }>('/confirmations', { method: 'POST', ...jsonBody({ action: 'confirm_profile', object_id: objectId }) })
      const previous = profiles.find((item) => item.relative_path === selected.relative_path)
      await api(`/profiles/${root.id}`, { method: 'PUT', ...jsonBody({
        relative_path: selected.relative_path, ...form, confirmation_id: confirmation.confirmation_id,
        allowed_actions: previous?.allowed_actions || [], forbidden_actions: previous?.forbidden_actions || [],
      }) })
      toast.success('文件夹用途已确认')
      setSelected(null)
      await load()
      onChanged()
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '分类未保存，请重试。')
    } finally {
      setSaving(false)
    }
  }

  if (!root) return <Card><EmptyState title="先添加一个扫描位置" description="添加并扫描后，就可以逐个记录文件夹的用途和保留方式。" /></Card>

  if (mode === 'questions') {
    return <div className="space-y-5">
      <div className="rounded-2xl border border-blue-100 bg-blue-50/70 px-5 py-4 text-sm leading-6 text-blue-800 dark:border-blue-900 dark:bg-blue-950/50 dark:text-blue-200">这些问题来自工具分析或智能助手。你的回答只用于理解文件夹用途，不会直接触发清理。</div>
      {questions.length ? questions.map((question) => <QuestionCard key={question.id} question={question} rootName={root.logical_name} onAnswered={() => { void load(); onChanged() }} />) : <Card><EmptyState icon={<BookOpenCheck className="h-6 w-6" />} title="没有等待回答的问题" description="需要进一步了解某个文件夹时，问题会出现在这里。" /></Card>}
    </div>
  }

  return <div className="space-y-5">
    <Card className="p-5">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between"><div><h2 className="font-semibold text-slate-900 dark:text-white">记录用途，以后少走弯路</h2><p className="mt-1 text-sm text-slate-500">分类只是管理信息，不会改变文件本身。</p></div><div className="relative sm:w-72"><Search className="absolute left-3.5 top-3.5 h-4 w-4 text-slate-400" /><input aria-label="搜索文件夹" className={`${inputClass} pl-10`} placeholder="搜索文件夹" value={search} onChange={(event) => setSearch(event.target.value)} /></div></div>
    </Card>
    <Card>
      {filtered.length ? <div className="divide-y divide-slate-100 dark:divide-slate-800">{filtered.map((directory) => {
        const profile = profiles.find((item) => item.relative_path === directory.relative_path)
        return <div key={directory.relative_path} className="flex flex-col gap-3 p-5 sm:flex-row sm:items-center sm:px-6">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400"><FolderCog className="h-5 w-5" /></div>
          <div className="min-w-0 flex-1"><div className="flex flex-wrap items-center gap-2"><h3 className="truncate text-sm font-medium text-slate-900 dark:text-white">{fileName(directory.relative_path)}</h3>{profile ? <Pill tone={profile.status === 'confirmed' ? 'teal' : 'amber'}>{profile.status === 'confirmed' ? '我已确认' : '待我确认'}</Pill> : <Pill>未分类</Pill>}</div><p className="mt-1 truncate text-xs text-slate-400" title={directory.relative_path}>{directory.relative_path === '.' ? root.path : directory.relative_path}</p>{profile?.purpose && <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">{profile.purpose} · {retentionLabel(profile.retention_policy)}</p>}</div>
          <div className="text-sm text-slate-500 sm:text-right"><p>{formatBytes(directory.total_bytes)}</p><p className="mt-1 text-xs text-slate-400">{profile ? `${importanceLabel(profile.importance)} · ${sensitivityLabel(profile.sensitivity)}` : '尚未记录用途'}</p></div>
          <Button size="small" variant="secondary" onClick={() => openProfile(directory)}>{profile ? '查看并修改' : '填写用途'}<ChevronRight className="h-3.5 w-3.5" /></Button>
        </div>
      })}</div> : <EmptyState icon={<Tags className="h-6 w-6" />} title={search ? '没有找到匹配的文件夹' : '扫描后即可分类'} description={search ? '试试更短的名称。' : '请先完成一次扫描，再记录各个文件夹的用途。'} />}
    </Card>

    {rules.length > 0 && <Card className="p-5 sm:p-6"><div className="mb-4"><h2 className="font-semibold text-slate-900 dark:text-white">已保存的处理规则</h2><p className="mt-1 text-xs text-slate-500">规则可以重复使用，但每次实际操作仍需符合你的许可。</p></div><div className="grid gap-3 md:grid-cols-2">{rules.map((rule) => <div key={rule.id} className="rounded-xl border border-slate-100 p-4 dark:border-slate-800"><div className="flex items-center justify-between gap-3"><h3 className="font-medium text-slate-800 dark:text-slate-100">{rule.logical_name}</h3><Pill tone={rule.enabled ? 'teal' : 'slate'}>{rule.enabled ? '已启用' : '已停用'}</Pill></div><p className="mt-2 text-sm text-slate-500">{rule.retention_policy ? retentionLabel(rule.retention_policy) : '未指定保留期限'} · {sourceLabel(rule.source)}</p><p className="mt-2 text-xs text-slate-400">第 {rule.version} 版</p></div>)}</div></Card>}

    <Modal open={Boolean(selected)} onClose={() => setSelected(null)} title={selected ? `记录「${fileName(selected.relative_path)}」的用途` : ''} description="这些信息会保存在本机，供以后分析和询问时使用。">
      <form onSubmit={saveProfile} className="space-y-5">
        <Field label="这个文件夹主要存放什么？"><textarea autoFocus className={`${inputClass} h-24 resize-none py-3`} value={form.purpose} onChange={(event) => setForm({ ...form, purpose: event.target.value })} placeholder="例如：家庭照片、工作项目资料、软件缓存" /></Field>
        <Field label="文件从哪里来？（可不填）"><input className={inputClass} value={form.origin} onChange={(event) => setForm({ ...form, origin: event.target.value })} placeholder="例如：手机导入、工作过程中产生" /></Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="重要程度"><select className={inputClass} value={form.importance} onChange={(event) => setForm({ ...form, importance: event.target.value })}><option value="unknown">尚未判断</option><option value="high">重要</option><option value="normal">一般</option><option value="low">不重要</option></select></Field>
          <Field label="隐私程度"><select className={inputClass} value={form.sensitivity} onChange={(event) => setForm({ ...form, sensitivity: event.target.value })}><option value="unknown">尚未判断</option><option value="normal">普通</option><option value="high">私密或敏感</option><option value="public">可公开</option></select></Field>
        </div>
        <Field label="希望怎样保留"><select className={inputClass} value={form.retention_policy} onChange={(event) => setForm({ ...form, retention_policy: event.target.value })}><option value="unspecified">尚未决定</option><option value="keep">长期保留</option><option value="temporary">只保留一段时间</option><option value="review">定期检查</option><option value="delete_when_possible">不再需要时可清理</option></select></Field>
        <div className="flex items-center justify-between border-t border-slate-100 pt-5 dark:border-slate-800"><span className="text-xs text-slate-400">保存分类不会移动或删除文件</span><Button type="submit" loading={saving}><Check className="h-4 w-4" />确认并保存</Button></div>
      </form>
    </Modal>
  </div>
}
