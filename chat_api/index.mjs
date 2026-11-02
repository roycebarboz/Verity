// Lambda entry point: wires the real Harness client and API Gateway response streaming.
import { BedrockAgentCoreClient, InvokeHarnessCommand } from '@aws-sdk/client-bedrock-agentcore'
import { DynamoDBClient, GetItemCommand } from '@aws-sdk/client-dynamodb'
import { GetSecretValueCommand, SecretsManagerClient } from '@aws-sdk/client-secrets-manager'
import { createChatHandler } from './chat.mjs'

const client = new BedrockAgentCoreClient({})
const secrets = new SecretsManagerClient({})
const dynamo = new DynamoDBClient({})

// Read once per cold start; the secret is created by provisioning.
let key
const identityKey = async () => {
  key ??= (
    await secrets.send(new GetSecretValueCommand({ SecretId: process.env.IDENTITY_KEY_SECRET }))
  ).SecretString
  return key
}

const harness = {
  async *invoke(request) {
    const response = await client.send(
      new InvokeHarnessCommand({ harnessArn: process.env.HARNESS_ARN, ...request }),
    )
    yield* response.stream
  },
}

// The Escalation tool Lambda writes a Conversations row, keyed by Customer and Conversation,
// when it closes a Conversation.
const conversations = {
  async isClosed(customerId, conversationId) {
    const { Item } = await dynamo.send(
      new GetItemCommand({
        TableName: process.env.CONVERSATIONS_TABLE,
        Key: { customer_id: { S: customerId }, conversation_id: { S: conversationId } },
        ConsistentRead: true,
      }),
    )
    return Item?.closed?.BOOL === true
  },
}

const handle = createChatHandler({
  harness,
  identityKey,
  conversations,
  open: (stream, meta) => awslambda.HttpResponseStream.from(stream, meta),
})

export const handler = awslambda.streamifyResponse(handle)
