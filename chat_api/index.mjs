// Lambda entry point: wires the real Harness client and API Gateway response streaming.
import { BedrockAgentCoreClient, InvokeHarnessCommand } from '@aws-sdk/client-bedrock-agentcore'
import { createChatHandler } from './chat.mjs'

const client = new BedrockAgentCoreClient({})

const harness = {
  async *invoke(request) {
    const response = await client.send(
      new InvokeHarnessCommand({ harnessArn: process.env.HARNESS_ARN, ...request }),
    )
    yield* response.stream
  },
}

const handle = createChatHandler({
  harness,
  open: (stream, meta) => awslambda.HttpResponseStream.from(stream, meta),
})

export const handler = awslambda.streamifyResponse(handle)
