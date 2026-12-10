// The Chat API handler: a verified Customer posts a message and gets the Harness's reply as
// Server-Sent Events. The Customer comes only from the Cognito authorizer's claims.
import { createHash, createHmac, randomUUID } from 'node:crypto'

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const CORS = { 'Access-Control-Allow-Origin': '*' } // bearer-token auth, no cookies
const ASSERTION_TTL_SECONDS = 10 * 60 // outlasts one Harness turn, not much more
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

// The identity assertion: a compact HS256 JWT naming the Customer (`sub`) and the Conversation
// (`cid`). The data Lambdas verify it and use only the Customer it names.
export function signAssertion({ customerId, conversationId, key, now = Date.now() }) {
  const b64 = (obj) => Buffer.from(JSON.stringify(obj)).toString('base64url')
  const iat = Math.floor(now / 1000)
  const input = `${b64({ alg: 'HS256', typ: 'JWT' })}.${b64({
    sub: customerId,
    cid: conversationId,
    iat,
    exp: iat + ASSERTION_TTL_SECONDS,
  })}`
  return `${input}.${createHmac('sha256', key).update(input).digest('base64url')}`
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
 * @param identityKey  `async () => string`, the key the identity assertions are signed with
 * @param conversations  `{ isClosed(customerId, conversationId) -> Promise<boolean> }`; an
 *                       Escalation closes a Conversation and a closed one takes no more messages
 * @param open     wraps the response stream with its status and headers (identity in tests)
 */
export function createChatHandler({ harness, identityKey, conversations, open = (stream) => stream }) {
  function refuse(stream, statusCode, message, extra = {}) {
    const out = open(stream, { statusCode, headers: { ...CORS, 'Content-Type': 'application/json' } })
    out.write(JSON.stringify({ message, ...extra }))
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
    const known = UUID.test(body.conversation_id ?? '')
    const conversationId = known ? body.conversation_id : randomUUID()
    if (known) {
      let closed
      try {
        closed = await conversations.isClosed(customerId, conversationId)
      } catch (err) {
        console.error('closed check failed', err)
        return refuse(stream, 503, 'Verity could not answer just now. Please try again.')
      }
      if (closed) {
        return refuse(stream, 409, 'This conversation is closed. Start a new conversation.', { closed: true })
      }
    }

    const out = open(stream, {
      statusCode: 200,
      headers: { ...CORS, 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' },
    })
    out.write(frame('conversation', { conversation_id: conversationId }))
    try {
      const assertion = signAssertion({ customerId, conversationId, key: await identityKey() })
      const events = harness.invoke({
        actorId: customerId,
        runtimeSessionId: sessionFor(customerId, conversationId),
        // Out-of-band: the model never reads or copies the assertion; the registry Lambda reads
        // it from the propagated baggage. Base64url and dots are legal baggage characters.
        baggage: `identity=${assertion}`,
        messages: [{ role: 'user', content: [{ text: message }] }],
      })
      for await (const e of events) {
        const failed = STREAM_ERRORS.find((k) => k in e)
        if (failed) throw new Error(failed)
        const text = e.contentBlockDelta?.delta?.text
        if (text) out.write(frame('delta', { text }))
      }
      // The turn may have ended in an Escalation; tell the browser so it stops taking messages.
      // If the check fails the reply is already delivered; the next message gets the 409.
      if (await conversations.isClosed(customerId, conversationId).catch(() => false)) {
        out.write(frame('closed', {}))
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
