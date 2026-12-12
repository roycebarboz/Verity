import { useEffect, useState } from 'react'
import Chat from './components/Chat'
import SignIn from './components/SignIn'
import { currentToken, loadConfig } from './auth'
import { AppConfig } from './types'

export default function App() {
  const [config, setConfig] = useState<AppConfig | null>(null)
  const [signedIn, setSignedIn] = useState<boolean | null>(null)
  const [notice, setNotice] = useState('')

  useEffect(() => {
    loadConfig()
      .then(async c => {
        setConfig(c)
        setSignedIn((await currentToken()) !== null)
      })
      .catch(() => setNotice('Verity is not configured yet.'))
  }, [])

  if (!config || signedIn === null) {
    return (
      <p role="status" className="p-8">
        {notice || 'Loading…'}
      </p>
    )
  }
  if (!signedIn) return <SignIn notice={notice} onSignedIn={() => (setNotice(''), setSignedIn(true))} />
  return <Chat config={config} onExpired={n => (setNotice(n), setSignedIn(false))} />
}
