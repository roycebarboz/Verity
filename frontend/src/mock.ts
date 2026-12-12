// Dev-only offline mode: open http://localhost:5173/?mock to click through the UI with no
// backend. Imported only when import.meta.env.DEV is true, so production builds drop it.
//
// Try these messages:  "refund" (normal streamed reply) · "human" (Escalation closes the
// Conversation) · "long" (an unbroken string) · "fail" (server error) · "slow" (long stream).

export const MOCK = import.meta.env.DEV && new URLSearchParams(location.search).has('mock')

const sleep = (ms: number) => new Promise(r => setTimeout(r, ms))
const closedConversations = new Set<string>()

function frame(event: string, data: unknown) {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

function reply(message: string): { text: string; close: boolean; chunkMs: number } {
  const m = message.toLowerCase()
  if (m.includes('human') || m.includes('person'))
    return { text: 'I am handing this Conversation to a member of the CloudOps team. They will follow up with you.', close: true, chunkMs: 30 }
  if (m.includes('long'))
    return { text: 'Your invoice reference is arn:aws:iam::123456789012:role/verity-agentcore-runtime-execution-role-with-a-very-long-name-that-never-breaks-1234567890.', close: false, chunkMs: 20 }
  if (m.includes('slow'))
    return { text: 'This reply streams slowly so you can scroll up while it arrives and check that the view stops following. '.repeat(4), close: false, chunkMs: 60 }
  return {
    text: 'Your Professional annual plan is 8 months in, so 4 unused months are eligible for a Refund of $1,796.40. Monthly plans, overages, setup fees and add-ons are never refunded.',
    close: false,
    chunkMs: 25,
  }
}

export function installMock() {
  const realFetch = window.fetch.bind(window)
  window.fetch = async (input, init) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    if (url.endsWith('/config.json'))
      return new Response(JSON.stringify({ apiUrl: 'http://mock.invalid', userPoolId: 'us-east-1_mock', clientId: 'mock' }))
    if (!url.startsWith('http://mock.invalid/chat')) return realFetch(input, init)

    const body = JSON.parse(String(init?.body ?? '{}'))
    const id: string = body.conversation_id ?? 'mock-' + Math.random().toString(36).slice(2, 8)
    await sleep(400)
    if (closedConversations.has(id))
      return new Response(JSON.stringify({ closed: true }), { status: 409 })
    if (String(body.message).toLowerCase().includes('fail')) return new Response('boom', { status: 500 })

    const { text, close, chunkMs } = reply(String(body.message))
    const enc = new TextEncoder()
    const stream = new ReadableStream<Uint8Array>({
      async start(controller) {
        controller.enqueue(enc.encode(frame('conversation', { conversation_id: id })))
        const words = text.split(/(?<= )/)
        for (const w of words) {
          await sleep(chunkMs)
          controller.enqueue(enc.encode(frame('delta', { text: w })))
        }
        if (close) {
          closedConversations.add(id)
          controller.enqueue(enc.encode(frame('closed', {})))
        }
        controller.enqueue(enc.encode(frame('done', {})))
        controller.close()
      },
    })
    return new Response(stream, { status: 200 })
  }
}
