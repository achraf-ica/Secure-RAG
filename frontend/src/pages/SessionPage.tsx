import { useEffect, useState } from 'react'
import type { Me } from '../api'

const ROLE_HELP: Record<string, string> = {
  ALL_STAFF: 'company-wide documents',
  HR: 'HR documents (pay, reviews, payroll)',
  TECH: 'engineering documents (runbooks, architecture)',
  EXECUTIVE: 'executive documents (strategy, board)',
  UPLOADER: 'may upload documents (not a read permission)',
}

export function SessionPage({
  me,
  expiresAt,
  onSignOut,
}: {
  me: Me
  expiresAt?: number
  onSignOut: () => void
}) {
  const [now, setNow] = useState(() => Date.now() / 1000)
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => clearInterval(id)
  }, [])
  const left = expiresAt ? Math.max(0, Math.round(expiresAt - now)) : undefined

  return (
    <section className="card">
      <h2>Your session</h2>
      <p className="muted">
        This is the identity the gateway verified from your token. Your roles decide which documents
        search can return; the AI model never sees them.
      </p>
      <dl className="facts">
        <dt>User</dt>
        <dd>{me.username}</dd>
        <dt>Subject id</dt>
        <dd>
          <code>{me.sub}</code>
        </dd>
        <dt>Roles</dt>
        <dd>
          <ul className="roles">
            {me.roles.map((r) => (
              <li key={r}>
                <span className="chip">{r}</span> {ROLE_HELP[r] ?? ''}
              </li>
            ))}
          </ul>
        </dd>
        <dt>Can upload to</dt>
        <dd>{me.can_upload_to.length ? me.can_upload_to.join(', ') : 'nothing'}</dd>
        <dt>Access token</dt>
        <dd>
          {left === undefined
            ? 'unknown'
            : `expires in ${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')} (renewed automatically)`}
        </dd>
        <dt>System configuration</dt>
        <dd>
          <span className="chip">{me.config}</span>
        </dd>
      </dl>
      <button className="secondary" onClick={onSignOut}>
        Sign out
      </button>
    </section>
  )
}
