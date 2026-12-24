import { SlidersHorizontal } from 'lucide-react'
import { useEffect, useState } from 'react'
import { deleteRule, getAccess, getDatasetSchema, listRoles, listUsers, saveRule } from '../../api/businessHub'
import { Field, Input, Select } from '../FormFields'
import Modal from '../Modal'
import { useToast } from '../Toast'

const SCOPE_LABEL = { '*': 'All datasets', 'layer:bronze': 'Bronze layer', 'layer:silver': 'Silver layer', 'layer:gold': 'Gold layer' }
const ACCESS_LABEL = { none: 'No access', read: 'Read', write: 'Write' }
const ACCESS_OPTIONS = [
  { value: '', label: 'No rule here' },
  { value: 'none', label: 'No access' },
  { value: 'read', label: 'Read' },
  { value: 'write', label: 'Read, replace and delete' },
]

export default function RulesTab() {
  const toast = useToast()
  const [subjects, setSubjects] = useState([]) // [{ value: 'role:analyst', label }]
  const [subject, setSubject] = useState('')
  const [access, setAccess] = useState(null)
  const [restricting, setRestricting] = useState(null)

  const [type, id] = subject.split(':')

  useEffect(() => {
    Promise.all([listRoles(), listUsers()])
      .then(([roles, users]) => {
        const options = [
          ...roles.filter((r) => !r.is_admin).map((r) => ({ value: `role:${r.id}`, label: `Role: ${r.name}` })),
          ...users.filter((u) => u.role_id !== 'admin').map((u) => ({ value: `user:${u.id}`, label: `User: ${u.display_name} (${u.role_name})` })),
        ]
        setSubjects(options)
        setSubject(options[0]?.value || '')
      })
      .catch((e) => toast.error(e.response?.data?.detail || 'Failed to load users and roles'))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const load = () => {
    if (!subject) return undefined
    let current = true // ignore a slow answer for a subject no longer selected
    getAccess(type, id)
      .then((a) => current && setAccess(a))
      .catch((e) => toast.error(e.response?.data?.detail || 'Failed to load rules'))
    return () => { current = false }
  }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(load, [subject])

  const change = async (scope, level, restrictions = {}) => {
    try {
      if (level) await saveRule({ subject_type: type, subject_id: id, scope, access: level, ...restrictions })
      else await deleteRule(type, id, scope)
      load()
      return true
    } catch (e) {
      toast.error(e.response?.data?.detail || 'Save failed')
      return false
    }
  }

  const row = (item, title, detail, effective) => (
    <div key={item.scope} className="bh-card flex items-center gap-4 px-5 py-3 flex-wrap">
      <div className="min-w-0 flex-1 basis-48">
        <p className="text-sm font-medium truncate" style={{ color: 'var(--text-primary)' }}>{title}</p>
        {detail && <p className="text-[11px] font-mono-num truncate" style={{ color: 'var(--text-secondary)' }}>{detail}</p>}
      </div>
      {effective && <p className="text-xs flex-1 basis-56" style={{ color: 'var(--text-secondary)' }}>{effective}</p>}
      <div className="w-52" aria-label={`Rule for ${title}`} role="group">
        <Select value={item.rule?.access || ''} onChange={(level) => change(item.scope, level)} options={ACCESS_OPTIONS} />
      </div>
      <button
        onClick={() => setRestricting({ ...item, title })}
        disabled={item.rule?.access !== 'read'}
        title="Mask columns or filter rows (read access only)"
        className="bh-btn-ghost flex items-center gap-1.5"
      >
        <SlidersHorizontal size={13} /> {restrictionLabel(item.rule)}
      </button>
    </div>
  )

  if (!subject) return null
  return (
    <>
    <div className="space-y-8">
      <div className="flex items-end gap-6 flex-wrap">
        <div className="w-80">
          <Field label="Rules for"><Select value={subject} onChange={setSubject} options={subjects} /></Field>
        </div>
        <p className="text-[13px] max-w-xl leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
          The most specific rule decides: dataset, then layer, then all datasets. At the same level, a user's own rule beats their role's. No rule means no access.
        </p>
      </div>

      {access && (
        <>
          <section className="space-y-2">
            <h2 className="bh-label">Defaults</h2>
            {access.scopes.map((s) => row(s, SCOPE_LABEL[s.scope]))}
          </section>
          <section className="space-y-2">
            <h2 className="bh-label">Datasets</h2>
            {access.datasets.length === 0 && <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>No datasets yet.</p>}
            {access.datasets.map((d) => row(d, d.name, `${d.scope} · ${d.layer}`, describe(d.effective)))}
          </section>
        </>
      )}
    </div>
    {restricting && (
      <RestrictModal
        item={restricting}
        onClose={() => setRestricting(null)}
        onSave={async (restrictions) => (await change(restricting.scope, 'read', restrictions)) && setRestricting(null)}
      />
    )}
    </>
  )
}

function restrictionLabel(rule) {
  const parts = []
  if (rule?.masked_columns.length) parts.push(`${rule.masked_columns.length} masked`)
  if (rule?.row_filter) parts.push('filtered')
  return parts.join(', ') || 'Restrict'
}

function describe(effective) {
  if (!effective) return 'Result: no access (no rule matches)'
  const from = `${effective.subject_type}'s rule on ${SCOPE_LABEL[effective.scope]?.toLowerCase() || 'this dataset'}`
  const restricted = restrictionLabel(effective)
  return `Result: ${ACCESS_LABEL[effective.access].toLowerCase()}${restricted === 'Restrict' ? '' : ` (${restricted})`}, from the ${from}`
}

function RestrictModal({ item, onClose, onSave }) {
  const [masked, setMasked] = useState(item.rule.masked_columns.join(', '))
  const [filter, setFilter] = useState(item.rule.row_filter)
  const [columns, setColumns] = useState([])
  const list = masked.split(',').map((c) => c.trim()).filter(Boolean)

  useEffect(() => {
    if (item.id) getDatasetSchema(item.id).then((s) => setColumns(s.columns.map((c) => c.name))).catch(() => {})
  }, [item.id])

  const toggle = (c) => setMasked((list.includes(c) ? list.filter((x) => x !== c) : [...list, c]).join(', '))

  return (
    <Modal open onClose={onClose} title={`Restrict ${item.title}`} width={520}>
      <div className="space-y-4">
        <Field label="Masked columns" hint="Comma-separated. Text shows as ***, anything else as empty. This applies to the column name here only: mask copies in other tables too.">
          <Input value={masked} onChange={setMasked} placeholder="email, phone" />
          {columns.length > 0 && (
            <div className="flex flex-wrap gap-1.5 mt-2">
              {columns.map((c) => {
                const on = list.includes(c)
                return (
                  <button key={c} onClick={() => toggle(c)} aria-pressed={on} className="text-[11px] font-mono-num px-2 py-1 rounded" style={on ? { background: 'var(--accent-soft)', color: 'var(--accent-ink)' } : { background: 'var(--fill-2)', color: 'var(--text-secondary)' }}>
                    {c}
                  </button>
                )
              })}
            </div>
          )}
        </Field>
        {item.id && (
          <Field label="Only rows where" hint="A SQL condition on this dataset's columns. Leave empty for every row.">
            <Input value={filter} onChange={setFilter} placeholder="country = 'BR'" />
          </Field>
        )}
        <p className="text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
          With a mask or filter, they can query this data but not build transforms or AI plans from it, since a copy would escape the restriction.
        </p>
        <div className="flex justify-end gap-2 pt-2">
          <button onClick={onClose} className="bh-btn-ghost">Cancel</button>
          <button onClick={() => onSave({ masked_columns: list, row_filter: filter })} className="bh-btn-primary">Save</button>
        </div>
      </div>
    </Modal>
  )
}
