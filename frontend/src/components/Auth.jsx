import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { getMe, login } from '../api/businessHub'
import { SIGNED_OUT_EVENT } from '../api/client'
import Logo from './Logo'

const AuthCtx = createContext(null)

export function useAuth() {
  return useContext(AuthCtx)
}

/** Loads who is signed in and shows the sign-in page when nobody is.
 *  The server enforces every permission; `can` only decides what to show. */
export function AuthProvider({ children }) {
  const [me, setMe] = useState(null)
  const [unreachable, setUnreachable] = useState(false)

  const refresh = useCallback(() => {
    setUnreachable(false)
    return getMe().then(setMe).catch(() => setUnreachable(true))
  }, [])

  useEffect(() => {
    refresh()
    window.addEventListener(SIGNED_OUT_EVENT, refresh)
    return () => window.removeEventListener(SIGNED_OUT_EVENT, refresh)
  }, [refresh])

  if (unreachable) {
    return (
      <div className="h-full flex flex-col items-center justify-center gap-4 text-sm" style={{ color: 'var(--text-secondary)' }}>
        <p>Can't reach the Business Hub server.</p>
        <button onClick={refresh} className="bh-btn-ghost">Try again</button>
      </div>
    )
  }
  if (!me) return null
  if (!me.user) return <SignIn onSignedIn={refresh} />

  const can = (...permissions) => me.user.is_admin || permissions.some((p) => me.user.permissions.includes(p))
  return (
    <AuthCtx.Provider value={{ user: me.user, accessControl: me.access_control, allPermissions: me.all_permissions, can, refresh }}>
      {children}
    </AuthCtx.Provider>
  )
}

function SignIn({ onSignedIn }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async (credentials) => {
    setBusy(true)
    setError('')
    try {
      await login(credentials)
      await onSignedIn()
    } catch (e) {
      setError(e.response?.data?.detail || 'Sign-in failed')
      setBusy(false)
    }
  }

  return (
    <div className="relative min-h-full flex items-center justify-center p-4">
      <div className="bh-backdrop" aria-hidden />
      <main className="bh-card relative z-10 p-8 w-full max-w-sm">
        <Logo size={32} />
        <h1 className="text-xl font-semibold mt-5 mb-5" style={{ color: 'var(--text-primary)' }}>Sign in to Business Hub</h1>
        <CredentialsForm onSubmit={submit} busy={busy} error={error} label="Sign in" />
      </main>
    </div>
  )
}

/** A real <form> with autocomplete names, so password managers work. */
export function CredentialsForm({ onSubmit, busy, error, label, isNew = false }) {
  const submit = (e) => {
    e.preventDefault()
    onSubmit(Object.fromEntries(new FormData(e.currentTarget)))
  }
  return (
    <form onSubmit={submit} className="space-y-4">
      {isNew && (
        <label className="block">
          <span className="bh-label block mb-1.5">Your name</span>
          <input name="display_name" className="bh-input" autoComplete="name" />
        </label>
      )}
      <label className="block">
        <span className="bh-label block mb-1.5">Username</span>
        <input name="username" className="bh-input" autoComplete="username" autoCapitalize="none" required autoFocus={!isNew} />
      </label>
      <label className="block">
        <span className="bh-label block mb-1.5">Password{isNew && ' (at least 8 characters)'}</span>
        <input name="password" type="password" className="bh-input" autoComplete={isNew ? 'new-password' : 'current-password'} minLength={isNew ? 8 : undefined} required />
      </label>
      {error && <p role="alert" className="text-xs" style={{ color: 'var(--danger)' }}>{error}</p>}
      <button type="submit" disabled={busy} className="bh-btn-primary w-full">{busy ? 'One moment…' : label}</button>
    </form>
  )
}
