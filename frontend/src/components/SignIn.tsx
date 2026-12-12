import { FormEvent, useState } from 'react'
import { signIn } from '../auth'

const FIELD =
  'bg-surface-container-lowest border border-outline rounded-lg px-3 py-2 placeholder:text-on-surface-variant'

// No sign-up option: CloudOps creates Customer logins.
export default function SignIn({ onSignedIn, notice }: { onSignedIn: () => void; notice?: string }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await signIn(email, password)
      onSignedIn()
    } catch {
      setError('Those credentials did not work. Check your email and password and try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex min-h-dvh items-center justify-center bg-surface px-6 py-8">
      <form
        onSubmit={submit}
        className="w-full max-w-sm bg-surface-container-lowest border border-outline-variant rounded-xl p-8 flex flex-col gap-4"
      >
        <h1 className="text-headline-md font-bold text-primary">Verity</h1>
        <p className="text-body-sm text-on-surface-variant">Sign in to chat with CloudOps support.</p>
        {notice && (
          <p role="alert" className="text-body-sm bg-error-container text-on-error-container p-3 rounded-lg">
            {notice}
          </p>
        )}
        <label className="flex flex-col gap-1 text-body-sm font-semibold">
          Email
          <input
            className={FIELD + ' font-normal text-body-md'}
            type="email"
            autoComplete="username"
            value={email}
            onChange={e => setEmail(e.target.value)}
            required
          />
        </label>
        <label className="flex flex-col gap-1 text-body-sm font-semibold">
          Password
          <input
            className={FIELD + ' font-normal text-body-md'}
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={e => setPassword(e.target.value)}
            required
          />
        </label>
        {error && (
          <p role="alert" className="text-body-sm text-error">
            {error}
          </p>
        )}
        <button
          className="bg-primary-container text-on-primary rounded-lg py-2 font-semibold disabled:opacity-50"
          disabled={busy}
        >
          {busy ? 'Signing in…' : 'Sign in'}
        </button>
      </form>
    </div>
  )
}
