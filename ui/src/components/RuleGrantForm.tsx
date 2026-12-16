import { useEffect, useMemo, useState, type FormEvent } from 'react'
import { Repeat2 } from 'lucide-react'
import { toast } from 'sonner'
import type { QuarantineRoot, Root, Rule } from '../types'
import { api, jsonBody } from '../lib/api'
import { Button, Card, Field, inputClass } from './common'

export function RuleGrantForm({ onCreated }: { onCreated: () => Promise<void> }) {
  const [rules, setRules] = useState<Rule[]>([])
  const [roots, setRoots] = useState<Root[]>([])
  const [quarantineRoots, setQuarantineRoots] = useState<QuarantineRoot[]>([])
  const [ruleId, setRuleId] = useState('')
  const [action, setAction] = useState<'move' | 'quarantine'>('move')
  const [target, setTarget] = useState('')
  const [uses, setUses] = useState(5)
  const [days, setDays] = useState(7)
  const [perItems, setPerItems] = useState(20)
  const [totalItems, setTotalItems] = useState(100)
  const [perGb, setPerGb] = useState(1)
  const [totalGb, setTotalGb] = useState(5)
  const [busy, setBusy] = useState(false)
  const [creating, setCreating] = useState(false)
  const [newName, setNewName] = useState('项目缓存')
  const [newRoot, setNewRoot] = useState('')
  const [newPattern, setNewPattern] = useState('.cache')
  const eligible = useMemo(() => rules.filter((rule) => rule.enabled && ['cache', 'temporary', 'logs', 'generated', 'build_cache'].includes(rule.rule_type)), [rules])
  const targets = action === 'move' ? roots : quarantineRoots

  useEffect(() => {
    Promise.all([api<Rule[]>('/rules'), api<Root[]>('/roots'), api<QuarantineRoot[]>('/quarantine-roots')])
      .then(([ruleData, rootData, quarantineData]) => {
        setRules(ruleData)
        setRoots(rootData.filter((root) => root.enabled))
        setQuarantineRoots(quarantineData.filter((root) => root.enabled))
      }).catch((reason) => toast.error(reason instanceof Error ? reason.message : '读取规则失败。'))
  }, [])
  useEffect(() => { if (!eligible.some((rule) => rule.id === ruleId)) setRuleId(eligible[0]?.id || '') }, [eligible, ruleId])
  useEffect(() => { if (!targets.some((root) => root.id === target)) setTarget(targets[0]?.id || '') }, [targets, target])
  useEffect(() => { if (!roots.some((root) => root.id === newRoot)) setNewRoot(roots[0]?.id || '') }, [roots, newRoot])

  const createRule = async (event: FormEvent) => {
    event.preventDefault()
    const suffix = newPattern.trim()
    if (!/^\.[A-Za-z0-9._-]+$/.test(suffix)) {
      toast.error('请输入类似 .cache 的文件后缀。')
      return
    }
    setCreating(true)
    try {
      const created = await api<Rule>('/rules', { method: 'POST', ...jsonBody({
        logical_name: newName, rule_type: 'cache', root_id: newRoot, path_glob: `**/*${suffix}`, actions: ['move', 'quarantine'],
      }) })
      setRules((current) => [...current, created])
      setRuleId(created.id)
      toast.success('缓存规则已保存，现在可以设置许可上限')
    } catch (reason) { toast.error(reason instanceof Error ? reason.message : '规则未能保存。') }
    finally { setCreating(false) }
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!ruleId || !target) return
    setBusy(true)
    try {
      await api('/rule-authorization-requests', { method: 'POST', ...jsonBody({
        rule_id: ruleId, source_root_id: eligible.find((rule) => rule.id === ruleId)?.condition.root_id,
        target_root_id: target, actions: [action], per_job_item_limit: perItems,
        per_job_byte_limit: Math.round(perGb * 1024 ** 3), lifetime_item_limit: totalItems,
        lifetime_byte_limit: Math.round(totalGb * 1024 ** 3), uses, ttl_minutes: days * 1440,
        reason: '在本机页面设置重复处理范围',
      }) })
      toast.success('重复许可申请已生成，请在下方核对后批准')
      await onCreated()
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : '申请未能生成。')
    } finally { setBusy(false) }
  }

  return <Card className="p-5 sm:p-6">
    <div className="flex items-start gap-3"><Repeat2 className="mt-1 h-5 w-5 shrink-0 text-teal-600" /><div><h2 className="font-semibold text-slate-900 dark:text-white">为明确的缓存规则设置重复许可</h2><p className="mt-1 text-sm leading-6 text-slate-500">适合可重新生成的缓存。每次仍要生成计划并检查；个人文件和永久删除不能使用重复许可。</p></div></div>
    <details className="mt-5 rounded-xl bg-slate-50 p-4 dark:bg-slate-800"><summary className="min-h-11 cursor-pointer py-2 text-sm font-medium text-teal-700 dark:text-teal-300">新建缓存规则</summary><form onSubmit={createRule} className="mt-3 grid gap-4 md:grid-cols-[1fr_1fr_1fr_auto]"><Field label="规则名称"><input className={inputClass} value={newName} onChange={(event) => setNewName(event.target.value)} required /></Field><Field label="管理哪个位置"><select className={inputClass} value={newRoot} onChange={(event) => setNewRoot(event.target.value)}>{roots.map((root) => <option key={root.id} value={root.id}>{root.logical_name}</option>)}</select></Field><Field label="文件后缀" hint="例如 .cache；只匹配以这个后缀结尾的缓存文件，不含其他文档"><input className={inputClass} value={newPattern} onChange={(event) => setNewPattern(event.target.value)} required /></Field><div className="flex items-end"><Button type="submit" variant="secondary" disabled={!newRoot} loading={creating}>保存规则</Button></div></form></details>
    {eligible.length ? <form onSubmit={submit} className="mt-5 space-y-4">
      <div className="grid gap-4 md:grid-cols-3">
        <Field label="使用哪条规则"><select className={inputClass} value={ruleId} onChange={(event) => setRuleId(event.target.value)}>{eligible.map((rule) => <option key={rule.id} value={rule.id}>{rule.logical_name}</option>)}</select></Field>
        <Field label="允许的处理方式"><select className={inputClass} value={action} onChange={(event) => setAction(event.target.value as 'move' | 'quarantine')}><option value="move">移动到指定位置</option><option value="quarantine">移入隔离区</option></select></Field>
        <Field label="接收位置"><select className={inputClass} value={target} onChange={(event) => setTarget(event.target.value)}>{targets.map((root) => <option key={root.id} value={root.id}>{root.logical_name}</option>)}</select></Field>
        <Field label="每次最多文件数"><input className={inputClass} type="number" min="1" max="1000" value={perItems} onChange={(event) => setPerItems(Number(event.target.value))} required /></Field>
        <Field label="累计最多文件数"><input className={inputClass} type="number" min={perItems} value={totalItems} onChange={(event) => setTotalItems(Number(event.target.value))} required /></Field>
        <Field label="最多使用次数"><input className={inputClass} type="number" min="1" max="100" value={uses} onChange={(event) => setUses(Number(event.target.value))} required /></Field>
        <Field label="每次最多容量（GB）"><input className={inputClass} type="number" min="0.001" step="0.001" value={perGb} onChange={(event) => setPerGb(Number(event.target.value))} required /></Field>
        <Field label="累计最多容量（GB）"><input className={inputClass} type="number" min={perGb} step="0.001" value={totalGb} onChange={(event) => setTotalGb(Number(event.target.value))} required /></Field>
        <Field label="有效天数"><input className={inputClass} type="number" min="1" max="30" value={days} onChange={(event) => setDays(Number(event.target.value))} required /></Field>
      </div>
      {!target && <p className="text-sm text-amber-700 dark:text-amber-300">请先添加一个可用的接收位置。</p>}
      <Button type="submit" disabled={!ruleId || !target} loading={busy}>生成重复许可申请</Button>
    </form> : <p className="mt-4 rounded-xl bg-slate-50 p-4 text-sm leading-6 text-slate-500 dark:bg-slate-800">还没有可用于重复许可的缓存规则。请先展开上方“新建缓存规则”，选择位置和文件后缀。</p>}
  </Card>
}
