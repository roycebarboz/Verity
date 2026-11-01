import { FormEvent, useState } from 'react'
import { signIn } from '../auth'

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
      setError('Those credentials did not work.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex h-screen items-center justify-center bg-surface">
      <form
        onSubmit={submit}
        className="w-full max-w-sm bg-surface-container-lowest border border-outline-variant rounded-xl p-8 flex flex-col gap-4"
      >
        <h1 className="text-headline-md font-bold text-primary">Verity</h1>
        <p className="text-body-sm text-on-surface-variant">Sign in to chat with CloudOps support.</p>
        {notice && <p className="text-body-sm bg-error-container text-on-error-container p-3 rounded-lg">{notice}</p>}
        <input
          className="border border-outline-variant rounded-lg px-3 py-2"
          type="email"
          placeholder="Email"
          autoComplete="username"
          value={email}
          onChange={e => setEmail(e.target.value)}
          required
        />
        <input
          className="border border-outline-variant rounded-lg px-3 py-2"
          type="password"
          placeholder="Password"
          autoComplete="current-password"
          value={password}
          onChange={e => setPassword(e.target.value)}
          required
        />
        {error && <p className="text-body-sm text-error">{error}</p>}
        <button
          className="bg-primary-container text-on-primary rounded-lg py-2 font-semibold disabled:opacity-50"
          disabled={busy}
        >
          Sign in
        </button>
      </form>
    </div>
  )
}
