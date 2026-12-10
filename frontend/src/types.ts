export interface AppConfig {
  apiUrl: string
  userPoolId: string
  clientId: string
}

export interface ChatMessage {
  role: 'user' | 'assistant'
  text: string
}

// One Server-Sent Event from POST /chat.
export type ChatEvent =
  | { event: 'conversation'; data: { conversation_id: string } }
  | { event: 'delta'; data: { text: string } }
  | { event: 'closed'; data: Record<string, never> }
  | { event: 'done'; data: Record<string, never> }
  | { event: 'error'; data: { message: string } }
