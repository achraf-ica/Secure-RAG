import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createApi } from './api'
import { App } from './App'
import { getToken, initAuth, keycloak, signOut } from './auth'
import { config } from './config'
import './index.css'

const root = createRoot(document.getElementById('root')!)

initAuth()
  .then(() => {
    const api = createApi(getToken, config.apiUrl)
    root.render(
      <StrictMode>
        <App
          api={api}
          onSignOut={() => void signOut()}
          onSessionExpired={() => void keycloak.login()}
        />
      </StrictMode>,
    )
  })
  .catch(() => {
    root.render(
      <div className="center" role="alert">
        <h1>Cannot reach the sign-in service</h1>
        <p className="muted">Check that Keycloak is running on port 8080, then reload this page.</p>
      </div>,
    )
  })
