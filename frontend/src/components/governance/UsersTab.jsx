import { Pencil, Plus, Trash2, TriangleAlert } from 'lucide-react'
import { useEffect, useState } from 'react'
import { createRole, createUser, deleteRole, deleteUser, listRoles, listUsers, updateRole, updateUser } from '../../api/businessHub'
import { useAuth } from '../Auth'
import { Checkbox, Field, Input, Select } from '../FormFields'
import Modal from '../Modal'
import { useToast } from '../Toast'

export default function UsersTab() {
  const toast = useToast()
  const { allPermissions, refresh } = useAuth()
  const [users, setUsers] = useState([])
  const [roles, setRoles] = useState([])
  const [editing, setEditing] = useState(null) // { kind: 'user' | 'role', item: object | null }

  const load = () => {
    Promise.all([listUsers(), listRoles()])
      .then(([u, r]) => {
        setUsers(u)
        setRoles(r)
      })
      .catch((e) => toast.error(e.response?.data?.detail || 'Failed to load users'))
  }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(load, [])

  const remove = async (kind, item, name) => {
    if (!window.confirm(`Delete ${kind} "${name}"?`)) return
    try {
      await (kind === 'user' ? deleteUser : deleteRole)(item.id)
      load()
    } catch (e) {
      toast.error(e.response?.data?.detail || 'Delete failed')
    }
  }

  const saved = () => {
    setEditing(null)
    load()
    refresh() // the admin may have changed their own account
  }

  const withDefaultPassword = users.filter((u) => u.default_password && u.active).map((u) => u.username)

  return (
    <>
    <div className="space-y-10">
      {withDefaultPassword.length > 0 && (
        <p className="flex items-start gap-2 text-[13px] px-4 py-3 rounded-md" style={{ background: 'rgba(201,138,6,0.1)', color: 'var(--text-primary)' }}>
          <TriangleAlert size={15} className="flex-shrink-0 mt-0.5" style={{ color: 'var(--warning)' }} />
          Still using a publicly known default password: {withDefaultPassword.join(', ')}. Change these before anyone else can reach this app.
        </p>
      )}
      <section>
        <SectionHeader title="Users" action="New user" onAction={() => setEditing({ kind: 'user', item: null })} />
        <div className="space-y-2">
          {users.map((u) => (
            <Row
              key={u.id}
              title={u.display_name}
              subtitle={`${u.username} · ${u.role_name} · ${u.last_login_at ? `last signed in ${new Date(`${u.last_login_at}Z`).toLocaleString()}` : 'never signed in'}`}
              badge={!u.active && 'Deactivated'}
              onEdit={() => setEditing({ kind: 'user', item: u })}
              onDelete={() => remove('user', u, u.username)}
            />
          ))}
        </div>
      </section>

      <section>
        <SectionHeader title="Roles" action="New role" onAction={() => setEditing({ kind: 'role', item: null })} />
        <div className="space-y-2">
          {roles.map((r) => (
            <Row
              key={r.id}
              title={r.name}
              subtitle={`${r.description ? `${r.description} ` : ''}${r.user_count} user${r.user_count === 1 ? '' : 's'}.`}
              badge={r.is_admin && 'Fixed'}
              onEdit={r.is_admin ? null : () => setEditing({ kind: 'role', item: r })}
              onDelete={r.is_admin ? null : () => remove('role', r, r.name)}
            />
          ))}
        </div>
      </section>
    </div>
    {editing?.kind === 'user' && <UserModal user={editing.item} roles={roles} onClose={() => setEditing(null)} onSaved={saved} />}
    {editing?.kind === 'role' && <RoleModal role={editing.item} allPermissions={allPermissions} onClose={() => setEditing(null)} onSaved={saved} />}
    </>
  )
}

function SectionHeader({ title, action, onAction }) {
  return (
    <div className="flex items-center justify-between mb-3">
      <h2 className="text-lg font-semibold" style={{ color: 'var(--text-primary)' }}>{title}</h2>
      <button onClick={onAction} className="bh-btn-ghost flex items-center gap-1.5"><Plus size={13} /> {action}</button>
    </div>
  )
}

function Row({ title, subtitle, badge, onEdit, onDelete }) {
  return (
    <div className="bh-card flex items-center justify-between gap-3 px-5 py-3.5">
      <div className="min-w-0">
        <p className="font-medium text-sm truncate" style={{ color: 'var(--text-primary)' }}>
          {title}
          {badge && <span className="ml-2 text-[11px] font-normal px-1.5 py-0.5 rounded-[3px]" style={{ background: 'var(--fill-2)', color: 'var(--text-secondary)' }}>{badge}</span>}
        </p>
        <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>{subtitle}</p>
      </div>
      <div className="flex items-center gap-1 flex-shrink-0">
        {onEdit && <IconButton icon={Pencil} label={`Edit ${title}`} onClick={onEdit} />}
        {onDelete && <IconButton icon={Trash2} label={`Delete ${title}`} onClick={onDelete} />}
      </div>
    </div>
  )
}

function IconButton({ icon: Icon, label, onClick }) {
  return (
    <button onClick={onClick} className="p-1.5 rounded-lg hover:bg-ink/5" title={label} aria-label={label}>
      <Icon size={13} style={{ color: 'var(--text-tertiary)' }} />
    </button>
  )
}

function useSave(action, onSaved) {
  const toast = useToast()
  const [saving, setSaving] = useState(false)
  const save = async () => {
    setSaving(true)
    try {
      await action()
      onSaved()
    } catch (e) {
      toast.error(e.response?.data?.detail || 'Save failed')
      setSaving(false)
    }
  }
  return [save, saving]
}

function ModalActions({ onClose, onSave, saving }) {
  return (
    <div className="flex justify-end gap-2 pt-2">
      <button onClick={onClose} className="bh-btn-ghost">Cancel</button>
      <button onClick={onSave} disabled={saving} className="bh-btn-primary">{saving ? 'Saving…' : 'Save'}</button>
    </div>
  )
}

function UserModal({ user, roles, onClose, onSaved }) {
  const [form, setForm] = useState({
    username: '', display_name: user?.display_name || '', role_id: user?.role_id || roles.find((r) => !r.is_admin)?.id || 'admin',
    active: user?.active ?? true, password: '',
  })
  const set = (key) => (value) => setForm((f) => ({ ...f, [key]: value }))
  const [save, saving] = useSave(() => (user ? updateUser(user.id, form) : createUser(form)), onSaved)

  return (
    <Modal open onClose={onClose} title={user ? `Edit ${user.username}` : 'New user'} width={460}>
      <div className="space-y-4">
        {!user && <Field label="Username *"><Input value={form.username} onChange={set('username')} placeholder="ana" /></Field>}
        <Field label="Name"><Input value={form.display_name} onChange={set('display_name')} placeholder="Ana Souza" /></Field>
        <Field label="Role"><Select value={form.role_id} onChange={set('role_id')} options={roles.map((r) => ({ value: r.id, label: r.name }))} /></Field>
        <Field label={user ? 'New password' : 'Password *'} hint={user ? 'Leave blank to keep the current one. Setting one signs them out everywhere.' : 'At least 8 characters. They can change it after signing in.'}>
          <Input type="password" value={form.password} onChange={set('password')} />
        </Field>
        {user && <Checkbox checked={form.active} onChange={set('active')} label="Can sign in" />}
        <ModalActions onClose={onClose} onSave={save} saving={saving} />
      </div>
    </Modal>
  )
}

function RoleModal({ role, allPermissions, onClose, onSaved }) {
  const [form, setForm] = useState({ name: role?.name || '', description: role?.description || '', permissions: role?.permissions || [] })
  const set = (key) => (value) => setForm((f) => ({ ...f, [key]: value }))
  const [save, saving] = useSave(() => (role ? updateRole(role.id, form) : createRole(form)), onSaved)

  return (
    <Modal open onClose={onClose} title={role ? `Edit ${role.name}` : 'New role'} width={460}>
      <div className="space-y-4">
        <Field label="Name *"><Input value={form.name} onChange={set('name')} placeholder="Finance" /></Field>
        <Field label="Description"><Input value={form.description} onChange={set('description')} /></Field>
        <Field label="Can" hint="Everyone who is signed in can view dashboards. Which data they see is set under Dataset rules.">
          <div className="space-y-2 pt-1">
            {Object.entries(allPermissions).map(([key, label]) => (
              <Checkbox
                key={key}
                label={label}
                checked={form.permissions.includes(key)}
                onChange={(on) => set('permissions')(on ? [...form.permissions, key] : form.permissions.filter((p) => p !== key))}
              />
            ))}
          </div>
        </Field>
        <ModalActions onClose={onClose} onSave={save} saving={saving} />
      </div>
    </Modal>
  )
}
