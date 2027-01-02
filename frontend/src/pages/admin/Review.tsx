import { useCallback, useEffect, useState } from 'react'
import { describeFlag, describeSource } from '../../admin'
import { ApiError, type Api, type Decision, type QuarantineDetail } from '../../api'
import { ErrorBox } from '../../components/Table'
import { formatTime, messageOf, useLoad, userLabel } from '../../load'

type Props = { api: Api; initial?: string; onCount: (waiting: number) => void }

export function Review({ api, initial, onCount }: Props) {
  const { data, setData, error, reload } = useLoad(api.quarantine)
  const [open, setOpen] = useState<string | null>(initial ?? null)
  const [notice, setNotice] = useState<string | null>(null)
  const waiting = data?.length

  useEffect(() => {
    if (waiting !== undefined) onCount(waiting)
  }, [waiting, onCount])

  function decided(source: string, decision: Decision) {
    // Removed here because the search index needs a moment to show the change.
    setData((docs) => docs && docs.filter((d) => d.source !== source))
    const { name } = describeSource(source)
    setNotice(decision === 'release' ? `${name} is now searchable.` : `${name} was deleted.`)
    setOpen(null)
  }

  return (
    <section className="page full">
      <div className="page-head">
        <div>
          <h1>Review</h1>
          <p className="muted">Nobody can search these documents until you accept them.</p>
        </div>
        <button className="secondary" onClick={reload}>
          Refresh
        </button>
      </div>
      {notice && (
        <div className="result success" role="status">
          <strong>{notice}</strong>
        </div>
      )}
      {error && <ErrorBox text={error} />}
      {!data && !error && <p className="muted">Loading…</p>}
      {data?.length === 0 && !open && (
        <div className="empty-state">
          <strong>Nothing to review</strong>
          <p className="muted">Uploads flagged by the safety checks will appear here.</p>
        </div>
      )}
      {data && (data.length > 0 || open) && (
        <div className={open ? 'split has-open' : 'split'}>
          <ul className="queue" aria-label="Documents waiting for review">
            {data.map((d) => {
              const { name, collection } = describeSource(d.source)
              return (
                <li key={d.source}>
                  <button
                    className={open === d.source ? 'queue-item active' : 'queue-item'}
                    aria-current={open === d.source ? 'true' : undefined}
                    onClick={() => {
                      setNotice(null)
                      setOpen(d.source)
                    }}
                  >
                    <strong>{name}</strong>
                    <span className="flag">{describeFlag(d).headline}</span>
                    <span className="muted">
                      {userLabel(d.uploaded_by)} to {collection}, {formatTime(d.ingested_at)}
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
          {open ? (
            <Document
              key={open}
              api={api}
              source={open}
              onBack={() => setOpen(null)}
              onDecided={(decision) => decided(open, decision)}
            />
          ) : (
            <div className="placeholder muted">Choose a document to read it and decide.</div>
          )}
        </div>
      )}
    </section>
  )
}

type DocumentProps = {
  api: Api
  source: string
  onBack: () => void
  onDecided: (decision: Decision) => void
}

function Document({ api, source, onBack, onDecided }: DocumentProps) {
  const load = useCallback(() => api.inspect(source), [api, source])
  const { data, error, reload } = useLoad<QuarantineDetail>(load)
  const [confirming, setConfirming] = useState<Decision | null>(null)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<{ text: string; changed: boolean } | null>(null)

  async function decide(decision: Decision, version: string) {
    setBusy(true)
    setFailure(null)
    try {
      await api.decide(source, version, decision)
      onDecided(decision)
    } catch (e) {
      const status = e instanceof ApiError ? e.status : 0
      setFailure({
        text: status === 403 ? 'You cannot decide on a document you uploaded yourself.' : messageOf(e),
        changed: status === 409,
      })
      setBusy(false)
      setConfirming(null)
    }
  }

  const { name, collection } = describeSource(source)
  const flag = data && describeFlag(data)
  return (
    <article className="panel document-panel">
      <button className="link back" onClick={onBack} disabled={busy}>
        ← All documents
      </button>
      <h2>{name}</h2>
      {error && <ErrorBox text={error} />}
      {!data && !error && <p className="muted">Loading…</p>}
      {data && flag && (
        <>
          <p className="muted">
            Uploaded by {userLabel(data.uploaded_by)} to {collection}, {formatTime(data.ingested_at)}
          </p>
          <div className="result warning">
            <strong>{flag.headline}</strong>
            {flag.detail && <p>{flag.detail}</p>}
            {flag.signals && <p className="signals">{flag.signals}</p>}
          </div>
          {/* Plain text on purpose: nothing in an untrusted document may run or be clicked. */}
          <pre className="document" tabIndex={0} aria-label="Document text">
            {data.content.join('\n\n')}
          </pre>
          {failure && (
            <div className="result error" role="alert">
              <strong>No decision was made</strong>
              <p>{failure.text}</p>
              {failure.changed && (
                <button
                  className="secondary"
                  onClick={() => {
                    setFailure(null)
                    reload()
                  }}
                >
                  Show the new text
                </button>
              )}
            </div>
          )}
          <div className="decision-bar">
            {confirming ? (
              <>
                <span>
                  {confirming === 'release' ? (
                    <>
                      Publish to everyone with <strong>{data.allowed_roles.join(', ')}</strong>?
                    </>
                  ) : (
                    'Delete this document permanently?'
                  )}
                </span>
                <button
                  className={confirming === 'release' ? 'primary' : 'danger'}
                  disabled={busy}
                  onClick={() => void decide(confirming, data.version)}
                >
                  {confirming === 'release' ? 'Yes, publish' : 'Yes, delete'}
                </button>
                <button className="secondary" disabled={busy} onClick={() => setConfirming(null)}>
                  Cancel
                </button>
              </>
            ) : (
              <>
                <button
                  className="danger"
                  disabled={failure?.changed}
                  onClick={() => setConfirming('reject')}
                >
                  Reject
                </button>
                <button
                  className="secondary"
                  disabled={failure?.changed}
                  onClick={() => setConfirming('release')}
                >
                  Accept and publish
                </button>
              </>
            )}
          </div>
        </>
      )}
    </article>
  )
}
