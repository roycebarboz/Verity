import {
  AuthenticationDetails,
  CognitoUser,
  CognitoUserPool,
} from 'amazon-cognito-identity-js'
import { AppConfig } from './types'
import { MOCK } from './mock'

const MOCK_KEY = 'verity-mock-signed-in' // dev-only offline mode, see mock.ts

let pool: CognitoUserPool | null = null

export async function loadConfig(): Promise<AppConfig> {
  // Written next to the bundle by provisioning, so one build serves any deployment.
  const res = await fetch('/config.json')
  if (!res.ok) throw new Error('Missing config.json')
  const config = (await res.json()) as AppConfig
  if (MOCK) return config
  pool = new CognitoUserPool({ UserPoolId: config.userPoolId, ClientId: config.clientId })
  return config
}

export function signIn(email: string, password: string): Promise<void> {
  if (MOCK) {
    if (password === 'wrong') return Promise.reject(new Error('mock bad credentials'))
    sessionStorage.setItem(MOCK_KEY, '1')
    return Promise.resolve()
  }
  const user = new CognitoUser({ Username: email, Pool: pool! })
  return new Promise((resolve, reject) =>
    user.authenticateUser(new AuthenticationDetails({ Username: email, Password: password }), {
      onSuccess: () => resolve(),
      onFailure: reject,
      newPasswordRequired: () => reject(new Error('A password change is required.')),
    }),
  )
}

export function signOut(): void {
  if (MOCK) sessionStorage.removeItem(MOCK_KEY)
  pool?.getCurrentUser()?.signOut()
}

// Resolves the current ID token (refreshing it if needed), or null when the session is gone.
export function currentToken(): Promise<string | null> {
  if (MOCK) return Promise.resolve(sessionStorage.getItem(MOCK_KEY) ? 'mock-token' : null)
  const user = pool?.getCurrentUser()
  if (!user) return Promise.resolve(null)
  return new Promise((resolve) =>
    user.getSession((err: Error | null, session: { isValid(): boolean; getIdToken(): { getJwtToken(): string } } | null) =>
      resolve(!err && session?.isValid() ? session.getIdToken().getJwtToken() : null),
    ),
  )
}
