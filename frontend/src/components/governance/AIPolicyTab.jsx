import { useEffect, useState } from 'react'
import { getAIPolicy, listDatasets, saveAIPolicy } from '../../api/businessHub'
import { Checkbox, Field, Input, Select, TextArea } from '../FormFields'
import { useToast } from '../Toast'

const LEVELS = [
  { value: 'samples', label: 'Schema and sample values' },
  { value: 'schema', label: 'Schema only, no values' },
  { value: 'blocked', label: 'Blocked' },
]

export default function AIPolicyTab() {
  const toast = useToast()
  const [policy, setPolicy] = useState(null)
  const [sensitive, setSensitive] = useState('')
  const [datasets, setDatasets] = useState([])
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    Promise.all([getAIPolicy(), listDatasets()])
      .then(([p, d]) => {
        setPolicy(p)
        setSensitive(p.sensitive_columns.join(', '))
        setDatasets(d)
      })
      .catch((e) => toast.error(e.response?.data?.detail || 'Failed to load the AI policy'))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  if (!policy) return null
  const set = (patch) => setPolicy((p) => ({ ...p, ...patch }))
  const setLevel = (table, level) => {
    const { [table]: _, ...rest } = policy.datasets
    set({ datasets: level ? { ...rest, [table]: level } : rest })
  }

  const save = async () => {
    setSaving(true)
    try {
      setPolicy(await saveAIPolicy({ ...policy, sensitive_columns: sensitive.split(',') }))
      toast.success('AI policy saved')
    } catch (e) {
      toast.error(e.response?.data?.detail || 'Save failed')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 items-start">
      <section className="bh-card p-6 space-y-5">
        <h2 className="text-base font-semibold" style={{ color: 'var(--text-primary)' }}>Use of AI</h2>
        <Checkbox checked={policy.enabled} onChange={(v) => set({ enabled: v })} label="Allow the AI Builder" />
        <Checkbox checked={policy.local_only} onChange={(v) => set({ local_only: v })} label="Only models running on this machine" />
        <Field label="Generations per user per day" hint="0 means no limit. Resets at midnight UTC.">
          <Input type="number" value={policy.daily_limit} onChange={(v) => set({ daily_limit: Math.max(0, parseInt(v, 10) || 0) })} />
        </Field>
        <Field label="Never send values from columns containing" hint="Comma-separated, matched anywhere in the column name. Values that look like emails, card numbers or national IDs are removed from every column.">
          <TextArea value={sensitive} onChange={setSensitive} rows={3} />
        </Field>
        <button onClick={save} disabled={saving} className="bh-btn-primary">{saving ? 'Saving…' : 'Save AI policy'}</button>
      </section>

      <section className="bh-card p-6 space-y-4">
        <h2 className="text-base font-semibold" style={{ color: 'var(--text-primary)' }}>What AI may see</h2>
        <p className="text-[13px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
          Users can only give AI data they can read in full themselves. These limits come on top.
        </p>
        <Field label="Every dataset, unless set below">
          <Select value={policy.default_level} onChange={(v) => set({ default_level: v })} options={LEVELS} />
        </Field>
        {datasets.map((d) => (
          <Field key={d.id} label={d.name}>
            <Select
              value={policy.datasets[d.table_name.toLowerCase()] || ''}
              onChange={(v) => setLevel(d.table_name.toLowerCase(), v)}
              options={[{ value: '', label: 'Same as the default' }, ...LEVELS]}
            />
          </Field>
        ))}
      </section>
    </div>
  )
}
