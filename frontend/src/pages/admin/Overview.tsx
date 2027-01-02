import { useState } from 'react'
import { describeFlag, describeSource, isRefusal, outcomeOf, subjectOf, ACTIONS } from '../../admin'
import type { Api } from '../../api'
import { ErrorBox } from '../../components/Table'
import { formatTime, useLoad, userLabel } from '../../load'

export type AdminTab = 'review' | 'uploads' | 'users' | 'activity'
type Props = { api: Api; onOpen: (tab: AdminTab, source?: string) => void }

const DAY_MS = 24 * 60 * 60 * 1000
const AUDIT_PAGE = 200 // what the gateway returns at most by default

export function Overview({ api, onOpen }: Props) {
  const held = useLoad(api.quarantine)
  const uploads = useLoad(api.uploads)
  const users = useLoad(api.users)
  const events = useLoad(api.audit)

  const [since] = useState(() => Date.now() - DAY_MS)
  const recent = events.data?.filter((e) => new Date(e.ts).getTime() >= since)
  const refused = recent?.filter(isRefusal).length
  const more = recent?.length === AUDIT_PAGE ? '+' : ''
  const blockedUsers = users.data?.filter((u) => !u.enabled).length

  return (
    <section className="page wide">
      <h1>Overview</h1>
      <div className="tiles">
        <Tile
          label="Waiting for review"
          value={held.data?.length}
          failed={held.error !== null}
          urgent={Boolean(held.data?.length)}
          onClick={() => onOpen('review')}
        />
        <Tile
          label="Published uploads"
          value={uploads.data?.length}
          failed={uploads.error !== null}
          onClick={() => onOpen('uploads')}
        />
        <Tile
          label="Users"
          value={users.data?.length}
          note={blockedUsers ? `${blockedUsers} quarantined` : undefined}
          failed={users.error !== null}
          onClick={() => onOpen('users')}
        />
        <Tile
          label="Refused or blocked, last 24 hours"
          value={refused === undefined ? undefined : `${refused}${more}`}
          failed={events.error !== null}
          onClick={() => onOpen('activity')}
        />
      </div>

      <div className="overview-columns">
        <section className="panel" aria-labelledby="waiting">
          <h2 id="waiting">Waiting for review</h2>
          {held.error && <ErrorBox text={held.error} />}
          {held.data?.length === 0 && (
            <p className="muted">Nothing to review. Flagged uploads will appear here.</p>
          )}
          <ul className="rows">
            {held.data?.slice(0, 5).map((d) => (
              <li key={d.source}>
                <button className="row-button" onClick={() => onOpen('review', d.source)}>
                  <strong>{describeSource(d.source).name}</strong>
                  <span className="muted">
                    {describeFlag(d).headline}, uploaded by {userLabel(d.uploaded_by)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {(held.data?.length ?? 0) > 5 && (
            <button className="link" onClick={() => onOpen('review')}>
              See all {held.data?.length}
            </button>
          )}
        </section>

        <section className="panel" aria-labelledby="recent">
          <h2 id="recent">Recent activity</h2>
          {events.error && <ErrorBox text={events.error} />}
          {events.data?.length === 0 && <p className="muted">No activity yet.</p>}
          <ul className="rows events">
            {events.data?.slice(0, 7).map((e, i) => {
              const outcome = outcomeOf(e)
              return (
                <li key={`${e.ts}-${i}`}>
                  <span>
                    <strong>{userLabel(e.username ?? e.user)}</strong>
                    <span className="muted">
                      {[ACTIONS[e.action] ?? e.action, subjectOf(e)].filter(Boolean).join(': ')}
                    </span>
                  </span>
                  <span className="event-end">
                    <span className={`outcome ${outcome.tone}`}>{outcome.label}</span>
                    <span className="muted">{formatTime(e.ts)}</span>
                  </span>
                </li>
              )
            })}
          </ul>
          <button className="link" onClick={() => onOpen('activity')}>
            See all activity
          </button>
        </section>
      </div>
    </section>
  )
}

type TileProps = {
  label: string
  value: number | string | undefined
  note?: string
  failed: boolean
  urgent?: boolean
  onClick: () => void
}

function Tile({ label, value, note, failed, urgent, onClick }: TileProps) {
  return (
    <button className={urgent ? 'tile urgent' : 'tile'} onClick={onClick}>
      <span className="tile-label">{label}</span>
      <span className="tile-value">{failed ? 'Unavailable' : (value ?? '…')}</span>
      {note && <span className="tile-note">{note}</span>}
    </button>
  )
}
