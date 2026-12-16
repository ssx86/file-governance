import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { BellRing, RotateCcw } from 'lucide-react'
import { toast } from 'sonner'
import type { Overview } from '../types'
import { api, jsonBody } from '../lib/api'
import { Button, Card, Field, Pill, inputClass } from './common'

type Level = 'notice' | 'elevated' | 'critical'
type Thresholds = Record<Level, { free_ratio: number; free_bytes: number; days: number }>
type RiskConfig = { mountpoint: string; thresholds: Thresholds; saved_override: boolean; updated_at?: string | null }
const labels: Record<Level, string> = { notice: '提前提醒', elevated: '较高风险', critical: '紧急风险' }
const gib = 1024 ** 3

export function RiskSettings() {
  const [volumes, setVolumes] = useState<Overview['volumes']>([])
  const [selected, setSelected] = useState('*')
  const [config, setConfig] = useState<RiskConfig | null>(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const load = useCallback(async () => {
    setError('')
    try {
      const query = selected === '*' ? '' : `?mountpoint=${encodeURIComponent(selected)}`
      setConfig(await api<RiskConfig>(`/risk-config${query}`))
    } catch (reason) {
      setConfig(null)
      setError(reason instanceof Error ? reason.message : '读取风险提醒设置失败。')
    }
  }, [selected])
  useEffect(() => { api<Overview>('/overview').then((data) => setVolumes(data.volumes)).catch(() => undefined) }, [])
  useEffect(() => { void load() }, [load])

  const update = (level: Level, field: 'free_ratio' | 'free_bytes' | 'days', value: number) => {
    setConfig((current) => current ? { ...current, thresholds: { ...current.thresholds, [level]: { ...current.thresholds[level], [field]: value } } } : current)
  }
  const save = async (event: FormEvent) => {
    event.preventDefault()
    if (!config) return
    setBusy('save')
    try {
      const confirmation = await api<{ confirmation_id: string }>('/confirmations', { method: 'POST', ...jsonBody({ action: 'set_risk_config', object_id: selected }) })
      const saved = await api<RiskConfig>('/risk-config', { method: 'PUT', ...jsonBody({
        mountpoint: selected === '*' ? null : selected, thresholds: config.thresholds, confirmation_id: confirmation.confirmation_id,
      }) })
      setConfig(saved)
      toast.success('风险提醒设置已保存')
    } catch (reason) { toast.error(reason instanceof Error ? reason.message : '设置未能保存。') }
    finally { setBusy('') }
  }
  const reset = async () => {
    setBusy('reset')
    try {
      const confirmation = await api<{ confirmation_id: string }>('/confirmations', { method: 'POST', ...jsonBody({ action: 'reset_risk_config', object_id: selected }) })
      const restored = await api<RiskConfig>('/risk-config/reset', { method: 'POST', ...jsonBody({ mountpoint: selected === '*' ? null : selected, confirmation_id: confirmation.confirmation_id }) })
      setConfig(restored)
      toast.success('已恢复默认提醒设置')
    } catch (reason) { toast.error(reason instanceof Error ? reason.message : '默认设置未能恢复。') }
    finally { setBusy('') }
  }

  return <Card className="p-5 sm:p-6">
    <div className="flex items-start gap-3"><BellRing className="mt-1 h-5 w-5 shrink-0 text-teal-600" /><div><h2 className="font-semibold text-slate-900 dark:text-white">磁盘空间风险提醒</h2><p className="mt-1 text-sm leading-6 text-slate-500">任一条件达到对应级别就会提醒。趋势预测需要持续积累磁盘记录，数据不足时不会猜测过满日期。</p></div></div>
    <div className="mt-5 max-w-md"><Field label="设置应用于"><select className={inputClass} value={selected} onChange={(event) => setSelected(event.target.value)}><option value="*">所有磁盘（默认设置）</option>{volumes.map((volume) => <option key={volume.mountpoint} value={volume.mountpoint}>{volume.name || volume.mountpoint}（{volume.mountpoint}）</option>)}</select></Field></div>
    {error && <p role="alert" className="mt-4 text-sm text-rose-600">{error}</p>}
    {config && <form onSubmit={save} className="mt-5 space-y-4">
      <div className="flex items-center gap-2"><Pill tone={config.saved_override ? 'teal' : 'slate'}>{config.saved_override ? '使用自定义设置' : '使用默认设置'}</Pill></div>
      <div className="grid gap-4 lg:grid-cols-3">{(Object.keys(labels) as Level[]).map((level) => <fieldset key={level} className="rounded-xl border border-slate-100 p-4 dark:border-slate-800"><legend className="px-1 text-sm font-medium text-slate-800 dark:text-slate-100">{labels[level]}</legend><div className="space-y-3"><Field label="剩余空间低于（%）"><input className={inputClass} type="number" min="0.1" max="100" step="0.1" value={config.thresholds[level].free_ratio * 100} onChange={(event) => update(level, 'free_ratio', Number(event.target.value) / 100)} required /></Field><Field label="或剩余容量低于（GB）"><input className={inputClass} type="number" min="0" step="0.1" value={config.thresholds[level].free_bytes / gib} onChange={(event) => update(level, 'free_bytes', Math.round(Number(event.target.value) * gib))} required /></Field><Field label="或预计多少天内达到"><input className={inputClass} type="number" min="0" step="1" value={config.thresholds[level].days} onChange={(event) => update(level, 'days', Number(event.target.value))} required /></Field></div></fieldset>)}</div>
      <div className="flex flex-wrap gap-3"><Button type="submit" loading={busy === 'save'}>保存提醒设置</Button><Button type="button" variant="ghost" loading={busy === 'reset'} onClick={() => void reset()}><RotateCcw className="h-4 w-4" />恢复默认</Button></div>
    </form>}
  </Card>
}
