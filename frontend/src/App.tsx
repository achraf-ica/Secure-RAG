import { useEffect, useState } from 'react'
import type { Api, Me } from './api'
import { AskPage } from './pages/AskPage'
import { SessionPage } from './pages/SessionPage'
import { UploadPage } from './pages/UploadPage'

type Tab = 'ask' | 'upload' | 'session'

export type AppProps = {
  api: Api
  onSignOut: () => void
  onSessionExpired: () => void
  tokenExpiry: () => number | undefined
}

export function App({ api, onSignOut, onSessionExpired, tokenExpiry }: AppProps) {
  const [me, setMe] = useState<Me | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tab, setTab] = useState<Tab>('ask')

  useEffect(() => {
    api.me().then(setMe, (e: Error) => setError(e.message))
  }, [api])

  if (error)
    return (
      <div className="center card error" role="alert">
        <h2>Cannot reach the assistant</h2>
        <p>{error}</p>
        <p className="muted small">Is the gateway running on port 8000?</p>
      </div>
    )
  if (!me) return <div className="center muted">Loading your session…</div>

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <span className="logo" aria-hidden="true">◆</span> Halden Assistant
          <span className="tagline">secure document Q&amp;A</span>
        </div>
        <nav aria-label="Main">
          {(['ask', 'upload', 'session'] as Tab[]).map((t) => (
            <button
              key={t}
              className={tab === t ? 'tab active' : 'tab'}
              aria-current={tab === t ? 'page' : undefined}
              onClick={() => setTab(t)}
            >
              {t === 'ask' ? 'Ask' : t === 'upload' ? 'Upload' : 'Session'}
            </button>
          ))}
        </nav>
        <div className="who">
          <span className="user">{me.username}</span>
          {me.roles
            .filter((r) => r !== 'ALL_STAFF')
            .map((r) => (
              <span key={r} className="chip small">
                {r}
              </span>
            ))}
          <button className="link" onClick={onSignOut}>
            Sign out
          </button>
        </div>
      </header>
      <main>
        {tab === 'ask' && <AskPage api={api} onSessionExpired={onSessionExpired} />}
        {tab === 'upload' && <UploadPage api={api} me={me} />}
        {tab === 'session' && (
          <SessionPage me={me} expiresAt={tokenExpiry()} onSignOut={onSignOut} />
        )}
      </main>
    </div>
  )
}
