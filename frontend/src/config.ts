// Runtime configuration (Vite env vars, with local-development defaults).
export const config = {
  apiUrl: import.meta.env.VITE_API_URL ?? 'http://localhost:8000',
  keycloakUrl: import.meta.env.VITE_KEYCLOAK_URL ?? 'http://localhost:8080',
  realm: import.meta.env.VITE_KEYCLOAK_REALM ?? 'secure-rag',
  clientId: import.meta.env.VITE_KEYCLOAK_CLIENT ?? 'secure-rag-web',
}
