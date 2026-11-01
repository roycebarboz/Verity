// Seam 3: the Chat API handler, driven with an API Gateway event carrying Cognito authorizer
// claims. Only the Harness client is faked; the assertions are on what the browser would see.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createChatHandler } from './chat.mjs'

const CONVERSATION = '6f1c2a9e-3b7d-4c55-9a10-0e2f4d8b7c11'

function event({ claims = { 'custom:customer_id': 'cust-starter' }, body = { message: 'hi' } } = {}) {
  return {
    httpMethod: 'POST',
    requestContext: { authorizer: claims === null ? undefined : { claims } },
    body: JSON.stringify(body),
  }
}

// Collects what the handler writes to the response stream.
function fakeStream() {
  const chunks = []
  return {
    chunks,
    write: (c) => chunks.push(String(c)),
    end: () => {},
    get text() {
      return chunks.join('')
    },
  }
}

function fakeHarness(streamEvents) {
  const calls = []
  return {
    calls,
    async *invoke(request) {
      calls.push(request)
      yield* streamEvents
    },
  }
}

const text = (t) => ({ contentBlockDelta: { delta: { text: t } } })

function frames(raw) {
  return raw
    .split('\n\n')
    .filter(Boolean)
    .map((f) => {
      const event = /^event: (.*)$/m.exec(f)[1]
      const data = JSON.parse(/^data: (.*)$/m.exec(f)[1])
      return { event, data }
    })
}

async function run(harness, ev) {
  const stream = fakeStream()
  const result = await createChatHandler({ harness })(ev, stream)
  return { stream, result }
}

test('the Customer comes from verified claims, never the request body', async () => {
  const harness = fakeHarness([text('ok')])
  await run(harness, event({ body: { message: 'hi', customer_id: 'cust-other', actorId: 'cust-other' } }))
  assert.equal(harness.calls[0].actorId, 'cust-starter')
})

test('a request without a verified Customer is refused and the Harness is not called', async () => {
  const harness = fakeHarness([text('ok')])
  const { result } = await run(harness, event({ claims: null }))
  assert.equal(result.statusCode, 401)
  assert.equal(harness.calls.length, 0)
})

test('a new session ID per New conversation, stable within one Conversation', async () => {
  const harness = fakeHarness([text('ok')])
  await run(harness, event({ body: { message: 'a' } }))
  await run(harness, event({ body: { message: 'b' } }))
  assert.notEqual(harness.calls[0].runtimeSessionId, harness.calls[1].runtimeSessionId)

  await run(harness, event({ body: { message: 'c', conversation_id: CONVERSATION } }))
  await run(harness, event({ body: { message: 'd', conversation_id: CONVERSATION } }))
  assert.equal(harness.calls[2].runtimeSessionId, harness.calls[3].runtimeSessionId)
  assert.ok(harness.calls[2].runtimeSessionId.length >= 33)
})

test('another Customer cannot join this Customer\'s Conversation by naming its ID', async () => {
  const harness = fakeHarness([text('ok')])
  await run(harness, event({ body: { message: 'a', conversation_id: CONVERSATION } }))
  await run(
    harness,
    event({ claims: { 'custom:customer_id': 'cust-pro-8m' }, body: { message: 'b', conversation_id: CONVERSATION } }),
  )
  assert.notEqual(harness.calls[0].runtimeSessionId, harness.calls[1].runtimeSessionId)
})

test('Harness output is framed as SSE events, led by the Conversation ID', async () => {
  const harness = fakeHarness([text('Hello'), { messageStop: {} }, text(', there')])
  const { stream } = await run(harness, event({ body: { message: 'hi', conversation_id: CONVERSATION } }))
  assert.deepEqual(frames(stream.text), [
    { event: 'conversation', data: { conversation_id: CONVERSATION } },
    { event: 'delta', data: { text: 'Hello' } },
    { event: 'delta', data: { text: ', there' } },
    { event: 'done', data: {} },
  ])
})

test('a New conversation reports the ID it minted', async () => {
  const harness = fakeHarness([text('ok')])
  const { stream } = await run(harness, event())
  const [first] = frames(stream.text)
  assert.equal(first.event, 'conversation')
  assert.match(first.data.conversation_id, /^[0-9a-f-]{36}$/)
})

test('a Harness stream error becomes an error event, not a crash', async () => {
  const harness = fakeHarness([text('partial'), { internalServerException: { message: 'boom' } }])
  const { stream } = await run(harness, event())
  const last = frames(stream.text).at(-1)
  assert.equal(last.event, 'error')
  assert.ok(!stream.text.includes('boom'), 'internal error detail is not leaked to the browser')
})

test('the message is sent to the Harness as the user turn', async () => {
  const harness = fakeHarness([text('ok')])
  await run(harness, event({ body: { message: 'How do I rotate a key?' } }))
  assert.deepEqual(harness.calls[0].messages, [
    { role: 'user', content: [{ text: 'How do I rotate a key?' }] },
  ])
})

test('an empty message is rejected', async () => {
  const harness = fakeHarness([text('ok')])
  const { result } = await run(harness, event({ body: { message: '  ' } }))
  assert.equal(result.statusCode, 400)
  assert.equal(harness.calls.length, 0)
})
