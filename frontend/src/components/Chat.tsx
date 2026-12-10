import { FormEvent, useEffect, useRef, useState } from 'react'
import { currentToken, signOut } from '../auth'
import { readEvents } from '../sse'
import { AppConfig, ChatMessage } from '../types'

const EXPIRED = 'Your session has expired. Please sign in again.'

export default function Chat({ config, onExpired }: { config: AppConfig; onExpired: (notice: string) => void }) {
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [input, setInput] = useState('')
  const [closed, setClosed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const bottom = useRef<HTMLDivElement>(null)

  useEffect(() => {
    // A block body: an effect must return nothing or a cleanup function, and React crashes the
    // app if it gets anything else (scrollIntoView's return value must not leak out).
    bottom.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  function append(delta: string) {
    setMessages(prev => {
      const last = prev[prev.length - 1]
      return [...prev.slice(0, -1), { ...last, text: last.text + delta }]
    })
  }

  function newConversation() {
    setMessages([])
    setConversationId(null) // the next message starts a fresh Conversation
    setError(null)
    setClosed(false)
  }

  async function send(e: FormEvent) {
    e.preventDefault()
    const message = input.trim()
    if (!message || busy || closed) return
    setInput('')
    setError(null)
    setBusy(true)
    setMessages(prev => [...prev, { role: 'user', text: message }, { role: 'assistant', text: '' }])
    try {
      const token = await currentToken()
      if (!token) return onExpired(EXPIRED)
      const res = await fetch(`${config.apiUrl}/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: token },
        body: JSON.stringify({ message, conversation_id: conversationId }),
      })
      if (res.status === 401) return onExpired(EXPIRED)
      if (res.status === 409 && (await res.json().catch(() => null))?.closed) {
        // The Conversation was closed by an Escalation: nothing was sent to Verity.
        setMessages(prev => prev.slice(0, -2)) // the message and the reply placeholder just added
        return setClosed(true)
      }
      if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`)
      for await (const ev of readEvents(res.body)) {
        if (ev.event === 'conversation') setConversationId(ev.data.conversation_id)
        else if (ev.event === 'delta') append(ev.data.text)
        else if (ev.event === 'closed') setClosed(true)
        else if (ev.event === 'error') setError(ev.data.message)
      }
    } catch {
      setError('Verity could not answer just now. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex flex-col h-screen text-on-surface bg-surface">
      <nav className="flex justify-between items-center px-6 h-16 bg-surface-container-highest border-b border-outline-variant flex-shrink-0">
        <span className="text-headline-md font-bold text-primary">Verity</span>
        <div className="flex gap-4 text-label-md">
          <button className="hover:text-secondary" onClick={newConversation} disabled={busy}>
            New conversation
          </button>
          <button className="hover:text-secondary" onClick={() => (signOut(), onExpired(''))}>
            Sign out
          </button>
        </div>
      </nav>

      <main className="flex-1 overflow-y-auto px-6 py-6">
        <div className="max-w-2xl mx-auto flex flex-col gap-4">
          {messages.length === 0 && (
            <p className="text-on-surface-variant text-center mt-16">Ask Verity anything about CloudOps.</p>
          )}
          {messages.map((m, i) => (
            <div
              key={i}
              className={
                m.role === 'user'
                  ? 'self-end bg-primary-container text-on-primary rounded-xl px-4 py-2 max-w-[80%] whitespace-pre-wrap'
                  : 'self-start bg-surface-container-lowest border border-outline-variant rounded-xl px-4 py-2 max-w-[80%] whitespace-pre-wrap'
              }
            >
              {m.text || (busy && i === messages.length - 1 ? '…' : '')}
            </div>
          ))}
          {error && <p className="text-error text-body-sm">{error}</p>}
          <div ref={bottom} />
        </div>
      </main>

      {closed ? (
        <div className="border-t border-outline-variant px-6 py-4 max-w-2xl w-full mx-auto flex flex-col items-center gap-3">
          <p className="text-on-surface-variant">
            This conversation is closed. A member of the CloudOps team will follow up with you.
          </p>
          <button className="bg-primary-container text-on-primary rounded-lg px-4 py-2 font-semibold" onClick={newConversation}>
            New conversation
          </button>
        </div>
      ) : (
      <form onSubmit={send} className="border-t border-outline-variant px-6 py-4 flex gap-3 max-w-2xl w-full mx-auto">
        <input
          className="flex-1 border border-outline-variant rounded-lg px-3 py-2"
          placeholder="Type your question"
          value={input}
          onChange={e => setInput(e.target.value)}
        />
        <button className="bg-primary-container text-on-primary rounded-lg px-4 font-semibold disabled:opacity-50" disabled={busy}>
          Send
        </button>
      </form>
      )}
    </div>
  )
}
