import { useCallback, useEffect, useState } from 'react'
import type { Api, Me } from './api'
import { COLLECTIONS } from './access'
import { Activity } from './pages/admin/Activity'
import { Overview, type AdminTab } from './pages/admin/Overview'
import { Review } from './pages/admin/Review'
import { Uploads } from './pages/admin/Uploads'
import { Users } from './pages/admin/Users'
import { AskPage } from './pages/AskPage'
import { SessionPage } from './pages/SessionPage'
import { UploadPage } from './pages/UploadPage'
import { useTheme } from './theme'

type Tab = 'ask' | 'upload' | 'overview' | AdminTab | 'session'

const LABELS: Record<Tab, string> = {
  ask: 'Ask',
  upload: 'Upload',
  overview: 'Overview',
  review: 'Review',
  uploads: 'Published uploads',
  users: 'Users',
  activity: 'Activity',
  session: 'Your access',
}

/** Pages that are useful to this user. The gateway decides what each page can really do. */
function tabsFor(me: Me): Tab[] {
  const tabs: Tab[] = []
  if (COLLECTIONS.some((c) => me.roles.includes(c.role))) tabs.push('ask', 'upload')
  if (me.roles.includes('ADMIN')) tabs.push('overview', 'review', 'uploads', 'users', 'activity')
  return [...tabs, 'session']
}

export type AppProps = {
  api: Api
  onSignOut: () => void
  onSessionExpired: () => void
}

export function App({ api, onSignOut, onSessionExpired }: AppProps) {
  const [me, setMe] = useState<Me | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [tab, setTab] = useState<Tab | null>(null)
  const [theme, toggleTheme] = useTheme()
  const [waiting, setWaiting] = useState(0)
  const [reviewSource, setReviewSource] = useState<string>()
  const isAdmin = me?.roles.includes('ADMIN') ?? false

  // Keep the "waiting for review" count fresh when the administrator comes back to the page.
  // No timer: constant polling would also keep an unattended session alive.
  const countWaiting = useCallback(() => {
    if (!isAdmin || document.hidden) return
    api.quarantine().then(
      (docs) => setWaiting(docs.length),
      () => {}, // the pages themselves report errors
    )
  }, [api, isAdmin])
  useEffect(() => {
    countWaiting()
    document.addEventListener('visibilitychange', countWaiting)
    return () => document.removeEventListener('visibilitychange', countWaiting)
  }, [countWaiting])

  useEffect(() => {
    api.me().then(setMe, (e: Error) => setError(e.message))
  }, [api, attempt])

  if (error)
    return (
      <div className="center" role="alert">
        <h1>Cannot reach the assistant</h1>
        <p>{error}</p>
        <p className="muted">Check that the gateway is running on port 8000.</p>
        <button
          className="primary"
          onClick={() => {
            setError(null)
            setAttempt((n) => n + 1)
          }}
        >
          Try again
        </button>
      </div>
    )
  if (!me)
    return (
      <div className="center muted" role="status">
        Loading your session…
      </div>
    )

  const tabs = tabsFor(me)
  const current = tab ?? tabs[0]

  return (
    <div className="shell">
      <header className="sidebar">
        <div className="brand">
          <img src="/favicon.svg" alt="" width="28" height="28" />
          Halden Assistant
        </div>
        <nav aria-label="Main">
          {tabs.map((t) => (
            <button
              key={t}
              className={current === t ? 'tab active' : 'tab'}
              aria-current={current === t ? 'page' : undefined}
              onClick={() => {
                setReviewSource(undefined)
                setTab(t)
              }}
            >
              {LABELS[t]}
              {t === 'review' && waiting > 0 && (
                <span className="badge" aria-label={`${waiting} waiting`}>
                  {waiting}
                </span>
              )}
            </button>
          ))}
        </nav>
        <div className="who">
          <div>
            <span className="user">{me.username}</span>
            <span className="chips">
              {me.roles.map((r) => (
                <span key={r} className="chip">
                  {r}
                </span>
              ))}
            </span>
          </div>
          <div className="who-actions">
            <button className="link" onClick={toggleTheme}>
              {theme === 'dark' ? 'Light mode' : 'Dark mode'}
            </button>
            <button className="link" onClick={onSignOut}>
              Sign out
            </button>
          </div>
        </div>
      </header>
      {/* Pages stay mounted, so changing page never loses a conversation or a draft. */}
      <main>
        {tabs.includes('ask') && (
          <div className="tab-panel" hidden={current !== 'ask'}>
            <AskPage api={api} roles={me.roles} onSessionExpired={onSessionExpired} />
          </div>
        )}
        {tabs.includes('upload') && (
          <div className="tab-panel" hidden={current !== 'upload'}>
            <UploadPage api={api} me={me} />
          </div>
        )}
        {current === 'overview' && (
          <Overview
            api={api}
            onOpen={(next, source) => {
              setReviewSource(source)
              setTab(next)
            }}
          />
        )}
        {current === 'review' && (
          <Review api={api} initial={reviewSource} onCount={setWaiting} />
        )}
        {current === 'uploads' && <Uploads api={api} />}
        {current === 'users' && <Users api={api} ownId={me.sub} />}
        {current === 'activity' && <Activity api={api} />}
        {current === 'session' && <SessionPage me={me} />}
      </main>
    </div>
  )
}
