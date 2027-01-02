import { useCallback, useState } from 'react'
import { ACTIONS, OUTCOMES, outcomeOf, subjectOf } from '../../admin'
import type { Api, AuditEvent } from '../../api'
import { ErrorBox, Table } from '../../components/Table'
import { formatTime, useLoad, userLabel } from '../../load'

const PAGE_SIZE = 10

export function Activity({ api }: { api: Api }) {
  const [action, setAction] = useState('')
  const [outcome, setOutcome] = useState('')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(0)
  const load = useCallback(() => api.audit({ action, outcome }), [api, action, outcome])
  const { data, error, reload } = useLoad<AuditEvent[]>(load)
  const wanted = search.trim().toLowerCase()
  const shown = data?.filter((e) =>
    `${e.username ?? e.user} ${subjectOf(e)}`.toLowerCase().includes(wanted),
  )
  const total = shown?.length ?? 0
  const lastPage = Math.max(0, Math.ceil(total / PAGE_SIZE) - 1)
  const current = Math.min(page, lastPage) // the list can get shorter after a refresh
  const first = current * PAGE_SIZE
  return (
    <section className="page wide">
      <h1>Activity</h1>
      <p className="muted">
        The latest 200 events for these filters. Questions and answers are never recorded.
      </p>
      <div className="toolbar">
        <input
          type="search"
          aria-label="Search activity"
          placeholder="Search by user or document"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value)
            setPage(0)
          }}
        />
        <label>
          Action
          <select
            value={action}
            onChange={(e) => {
              setAction(e.target.value)
              setPage(0)
            }}
          >
            <option value="">All</option>
            {Object.entries(ACTIONS).map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Outcome
          <select
            value={outcome}
            onChange={(e) => {
              setOutcome(e.target.value)
              setPage(0)
            }}
          >
            <option value="">All</option>
            {Object.entries(OUTCOMES).map(([id, { label }]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <button
          className="secondary"
          onClick={() => {
            setPage(0)
            reload()
          }}
        >
          Refresh
        </button>
      </div>
      {error ? (
        <ErrorBox text={error} />
      ) : (
        <Table
          head={['Time', 'User', 'Action', 'Outcome', 'Details']}
          empty="No matching activity."
          rows={shown?.slice(first, first + PAGE_SIZE).map((e, i) => {
            const result = outcomeOf(e)
            return (
              <tr key={`${e.ts}-${i}`}>
                <td className="time">{formatTime(e.ts)}</td>
                <td>{userLabel(e.username ?? e.user)}</td>
                <td>{ACTIONS[e.action] ?? e.action}</td>
                <td className={`outcome ${result.tone}`}>{result.label}</td>
                <td className="path">{subjectOf(e)}</td>
              </tr>
            )
          })}
        />
      )}
      {!error && total > PAGE_SIZE && (
        <nav className="pager" aria-label="Activity pages">
          <span className="muted" role="status">
            {first + 1} to {Math.min(first + PAGE_SIZE, total)} of {total}
          </span>
          <button
            className="secondary"
            disabled={current === 0}
            onClick={() => setPage(current - 1)}
          >
            Newer
          </button>
          <button
            className="secondary"
            disabled={current === lastPage}
            onClick={() => setPage(current + 1)}
          >
            Older
          </button>
        </nav>
      )}
    </section>
  )
}
