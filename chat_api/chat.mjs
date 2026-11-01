// The Chat API handler: a verified Customer posts a message and gets the Harness's reply as
// Server-Sent Events. The Customer comes only from the Cognito authorizer's claims.
import { createHash, randomUUID } from 'node:crypto'

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const CORS = { 'Access-Control-Allow-Origin': '*' } // bearer-token auth, no cookies
const STREAM_ERRORS = ['validationException', 'internalServerException', 'runtimeClientError']

export function customerFrom(event) {
  const claims = event.requestContext?.authorizer?.claims ?? {}
  // Cognito exposes the `customer_id` custom attribute as `custom:customer_id`.
  return claims['custom:customer_id'] || claims.customer_id || null
}

// The Harness session is the Conversation. Hashing in the Customer means naming another
// Customer's Conversation ID lands in a different session, never theirs.
export function sessionFor(customerId, conversationId) {
  return createHash('sha256').update(`${customerId}\n${conversationId}`).digest('hex')
}

export function frame(event, data) {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

function parseBody(event) {
  try {
    const raw = event.isBase64Encoded ? Buffer.from(event.body, 'base64').toString() : event.body
    return JSON.parse(raw || '{}')
  } catch {
    return {}
  }
}

/**
 * @param harness  `{ invoke(request) -> AsyncIterable }`, the Harness stream events
 * @param open     wraps the response stream with its status and headers (identity in tests)
 */
export function createChatHandler({ harness, open = (stream) => stream }) {
  function refuse(stream, statusCode, message) {
    const out = open(stream, { statusCode, headers: { ...CORS, 'Content-Type': 'application/json' } })
    out.write(JSON.stringify({ message }))
    out.end()
    return { statusCode }
  }

  return async function handle(event, stream) {
    const customerId = customerFrom(event)
    if (!customerId) return refuse(stream, 401, 'Not signed in')

    const body = parseBody(event)
    const message = typeof body.message === 'string' ? body.message.trim() : ''
    if (!message) return refuse(stream, 400, 'Message is required')

    // No (valid) conversation_id means a New conversation: mint one.
    const conversationId = UUID.test(body.conversation_id ?? '') ? body.conversation_id : randomUUID()

    const out = open(stream, {
      statusCode: 200,
      headers: { ...CORS, 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' },
    })
    out.write(frame('conversation', { conversation_id: conversationId }))
    try {
      const events = harness.invoke({
        actorId: customerId,
        runtimeSessionId: sessionFor(customerId, conversationId),
        messages: [{ role: 'user', content: [{ text: message }] }],
      })
      for await (const e of events) {
        const failed = STREAM_ERRORS.find((k) => k in e)
        if (failed) throw new Error(failed)
        const text = e.contentBlockDelta?.delta?.text
        if (text) out.write(frame('delta', { text }))
      }
      out.write(frame('done', {}))
    } catch (err) {
      console.error('harness invocation failed', err)
      out.write(frame('error', { message: 'Verity could not answer just now. Please try again.' }))
    }
    out.end()
    return { statusCode: 200 }
  }
}
