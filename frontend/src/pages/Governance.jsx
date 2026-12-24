import { useEffect, useState } from 'react'
import { listAudit, setupAccessControl, setupDefaultUsers } from '../api/businessHub'
import { CredentialsForm, useAuth } from '../components/Auth'
import { Input } from '../components/FormFields'
import AIPolicyTab from '../components/governance/AIPolicyTab'
import RulesTab from '../components/governance/RulesTab'
import UsersTab from '../components/governance/UsersTab'
import PageHeader from '../components/PageHeader'
import { useToast } from '../components/Toast'

const TABS = [
  { key: 'users', label: 'Users and roles', Component: UsersTab, needsAccessControl: true },
  { key: 'rules', label: 'Dataset rules', Component: RulesTab, needsAccessControl: true },
  { key: 'ai', label: 'AI guardrails', Component: AIPolicyTab },
  { key: 'audit', label: 'Audit log', Component: AuditTab },
]

export default function Governance() {
  const { accessControl } = useAuth()
  const [active, setActive] = useState('users')
  const { Component, needsAccessControl } = TABS.find((t) => t.key === active)

  return (
    <div>
      <PageHeader eyebrow="Business Hub" title="Governance" description="Who can sign in, which data each person sees, what AI may do with it, and a record of all of it." />
      <div role="tablist" className="flex gap-1 mb-8" style={{ borderBottom: '1px solid var(--hairline-strong)' }}>
        {TABS.map((t) => (
          <button
            key={t.key}
            role="tab"
            aria-selected={t.key === active}
            onClick={() => setActive(t.key)}
            className="px-4 py-2.5 text-[13px] font-medium -mb-px"
            style={{
              borderBottom: `2px solid ${t.key === active ? 'var(--accent)' : 'transparent'}`,
              color: t.key === active ? 'var(--text-primary)' : 'var(--text-secondary)',
            }}
          >
            {t.label}
          </button>
        ))}
      </div>
      {needsAccessControl && !accessControl ? <TurnOn /> : <Component />}
    </div>
  )
}

function TurnOn() {
  const { refresh } = useAuth()
  const toast = useToast()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const turnOn = async (setup) => {
    setBusy(true)
    setError('')
    try {
      await setup()
      toast.success('Access control is on. You are signed in as an admin.')
      await refresh()
    } catch (e) {
      setError(e.response?.data?.detail || 'Setup failed')
      setBusy(false)
    }
  }

  return (
    <div className="bh-card p-8 max-w-md">
      <h2 className="text-lg font-semibold" style={{ color: 'var(--text-primary)' }}>Access control is off</h2>
      <p className="text-[13px] mt-2 mb-6 leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
        Anyone who can open this app can do everything. Create the first admin account to require sign-in and start adding users and rules.
      </p>
      <CredentialsForm onSubmit={(body) => turnOn(() => setupAccessControl(body))} busy={busy} error={error} label="Create admin and turn on" isNew />
      <div className="mt-6 pt-5" style={{ borderTop: '1px solid var(--hairline)' }}>
        <p className="text-[13px] mb-3 leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
          Just trying it out? Start with one user per role: admin, engineer, analyst and viewer. Each password is <span className="font-mono-num">hub-</span> plus the username, which anyone can look up, so change them before others can reach this app.
        </p>
        <button onClick={() => turnOn(setupDefaultUsers)} disabled={busy} className="bh-btn-ghost w-full">Use the default users</button>
      </div>
    </div>
  )
}

const OUTCOME_COLOR = { ok: 'var(--text-secondary)', denied: 'var(--danger)', failed: 'var(--warning)' }

function AuditTab() {
  const toast = useToast()
  const [search, setSearch] = useState('')
  const [entries, setEntries] = useState(null)

  useEffect(() => {
    const timer = setTimeout(() => {
      listAudit(search).then(setEntries).catch((e) => toast.error(e.response?.data?.detail || 'Failed to load the audit log'))
    }, 250)
    return () => clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search])

  return (
    <div className="space-y-4">
      <div className="max-w-sm"><Input value={search} onChange={setSearch} placeholder="Search by user, action, table or SQL" /></div>
      {entries?.length === 0 && <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>Nothing recorded{search ? ' that matches' : ' yet'}.</p>}
      {entries?.length > 0 && (
        <div className="bh-card overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr>{['When', 'User', 'Action', 'Outcome', 'Detail'].map((h) => <th key={h} className="text-left px-4 py-3 bh-label">{h}</th>)}</tr>
            </thead>
            <tbody>
              {entries.map((e, i) => (
                <tr key={i} className="align-top" style={{ borderTop: '1px solid var(--hairline)' }}>
                  <td className="px-4 py-2.5 whitespace-nowrap font-mono-num" style={{ color: 'var(--text-secondary)' }}>{new Date(e.at).toLocaleString()}</td>
                  <td className="px-4 py-2.5 font-medium">{e.username}</td>
                  <td className="px-4 py-2.5 whitespace-nowrap">{e.action.split('.').pop().replaceAll('_', ' ')}</td>
                  <td className="px-4 py-2.5" style={{ color: OUTCOME_COLOR[e.outcome] }}>{e.outcome}</td>
                  <td className="px-4 py-2.5 font-mono-num break-words" style={{ color: 'var(--text-secondary)', maxWidth: 520 }}>{e.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
