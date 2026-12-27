// Keycloak sign-in: authorization code flow with PKCE (S256).
// The password is typed on Keycloak's own page, never in this app; tokens stay in
// memory (keycloak-js does not persist them), so a page reload simply signs in again.
import Keycloak from 'keycloak-js'
import { config } from './config'

export const keycloak = new Keycloak({
  url: config.keycloakUrl,
  realm: config.realm,
  clientId: config.clientId,
})

export async function initAuth(): Promise<void> {
  await keycloak.init({
    onLoad: 'login-required',
    pkceMethod: 'S256',
    checkLoginIframe: false, // third-party cookie blocking breaks the session iframe
  })
}

/** A valid access token, refreshed if it expires within 30 seconds. */
export async function getToken(): Promise<string> {
  try {
    await keycloak.updateToken(30)
  } catch {
    await keycloak.login() // refresh token expired: back to the sign-in page
  }
  if (!keycloak.token) throw new Error('not signed in')
  return keycloak.token
}

export function signOut(): Promise<void> {
  return keycloak.logout({ redirectUri: window.location.origin })
}

export function tokenExpiry(): number | undefined {
  return keycloak.tokenParsed?.exp
}
