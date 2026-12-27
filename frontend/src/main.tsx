import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createApi } from './api'
import { App } from './App'
import { getToken, initAuth, keycloak, signOut, tokenExpiry } from './auth'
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
          tokenExpiry={tokenExpiry}
        />
      </StrictMode>,
    )
  })
  .catch(() => {
    root.render(
      <div className="center card error" role="alert">
        <h2>Cannot reach the sign-in service</h2>
        <p>Is Keycloak running on port 8080?</p>
      </div>,
    )
  })
