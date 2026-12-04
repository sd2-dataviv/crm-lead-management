import { useState, type FormEvent } from 'react'
import { LogIn, Target } from 'lucide-react'
import { useAuth } from '../lib/auth'
import { Spinner } from './ui'

/**
 * Shown only when the CRM is opened without a WorkflowHub session — normally
 * the platform signs people in before the page loads. It checks the PLATFORM
 * email and password; the CRM itself stores no passwords.
 */
export default function SignIn() {
  const { login } = useAuth()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      await login(email.trim(), password)
    } catch (err) {
      setError((err as Error).message)
      setBusy(false)
    }
  }

  return (
    <div className="grid h-full place-items-center p-6">
      <form onSubmit={submit} className="card w-full max-w-sm space-y-4 p-6">
        <div className="flex items-center gap-2.5">
          <div className="grid h-9 w-9 place-items-center rounded-xl bg-gradient-to-br from-brand-400 to-brand-600 shadow-glow">
            <Target className="h-4 w-4 text-white" />
          </div>
          <div>
            <p className="font-display text-heading font-bold text-ink-900">Lead CRM</p>
            <p className="text-xs text-ink-500">Sign in with your WorkflowHub account</p>
          </div>
        </div>
        <div>
          <label className="label" htmlFor="si_email">Email</label>
          <input id="si_email" className="input" type="email" autoComplete="username" required
            value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div>
          <label className="label" htmlFor="si_password">Password</label>
          <input id="si_password" className="input" type="password" autoComplete="current-password" required
            value={password} onChange={(e) => setPassword(e.target.value)} />
        </div>
        {error && <p role="alert" className="text-sm text-red-600 dark:text-red-400">{error}</p>}
        <button type="submit" className="btn-primary w-full" disabled={busy}>
          {busy ? <Spinner /> : <LogIn className="h-4 w-4" />} Sign in
        </button>
        <p className="text-xs text-ink-400">
          When you open the CRM from WorkflowHub, you are signed in automatically.
        </p>
      </form>
    </div>
  )
}
