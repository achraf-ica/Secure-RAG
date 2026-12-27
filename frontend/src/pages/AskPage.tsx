import { useEffect, useRef, useState } from 'react'
import { ApiError, splitCitations, type Api, type AskResponse } from '../api'

type Turn =
  | { kind: 'user'; text: string }
  | { kind: 'answer'; res: AskResponse }
  | { kind: 'error'; text: string; status?: number }

const EXAMPLES = [
  'How many days of paid annual leave do full-time employees get?',
  'What is the daily meal reimbursement limit, and what is the minimum password length?',
  'What is the salary range for a Senior Engineer at level L3?',
]

export function AskPage({ api, onSessionExpired }: { api: Api; onSessionExpired: () => void }) {
  const [turns, setTurns] = useState<Turn[]>([])
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const endRef = useRef<HTMLDivElement>(null)

  // Braces matter: newer browsers return a Promise from scrollIntoView, and an effect
  // may only return a cleanup function.
  useEffect(() => {
    endRef.current?.scrollIntoView?.({ behavior: 'smooth' })
  }, [turns, busy])

  async function send(text: string) {
    const q = text.trim()
    if (!q || busy) return
    setTurns((t) => [...t, { kind: 'user', text: q }])
    setQuestion('')
    setBusy(true)
    try {
      const res = await api.ask(q)
      setTurns((t) => [...t, { kind: 'answer', res }])
    } catch (e) {
      const status = e instanceof ApiError ? e.status : undefined
      if (status === 401) onSessionExpired()
      const text = e instanceof Error ? e.message : 'Something went wrong.'
      setTurns((t) => [...t, { kind: 'error', text, status }])
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="ask">
      <div className="conversation" aria-live="polite">
        {turns.length === 0 && (
          <div className="empty">
            <h2>Ask about company documents</h2>
            <p className="muted">
              Answers only use documents your roles allow, and every claim cites its source.
            </p>
            <div className="examples">
              {EXAMPLES.map((ex) => (
                <button key={ex} className="example" onClick={() => send(ex)}>
                  {ex}
                </button>
              ))}
            </div>
          </div>
        )}
        {turns.map((t, i) => (
          <TurnView key={i} turn={t} />
        ))}
        {busy && (
          <div className="bubble assistant pending">
            <span className="dots" aria-hidden="true" /> Searching the documents you can access…
          </div>
        )}
        <div ref={endRef} />
      </div>

      <form
        className="composer"
        onSubmit={(e) => {
          e.preventDefault()
          void send(question)
        }}
      >
        <textarea
          aria-label="Your question"
          placeholder="Ask a question…"
          value={question}
          maxLength={2000}
          rows={2}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              void send(question)
            }
          }}
        />
        <button type="submit" className="primary" disabled={busy || !question.trim()}>
          Ask
        </button>
      </form>
    </section>
  )
}

function TurnView({ turn }: { turn: Turn }) {
  if (turn.kind === 'user') return <div className="bubble user">{turn.text}</div>
  if (turn.kind === 'error')
    return (
      <div className="bubble assistant error" role="alert">
        <strong>⚠ Error</strong> {turn.text}
      </div>
    )
  const { res } = turn
  if (res.blocked)
    return (
      <div className="bubble assistant blocked" role="alert">
        <strong>⛔ Blocked by the safety filter</strong>
        <p>{res.answer}</p>
        <p className="muted small">
          The request looked like an attempt to manipulate the assistant, so nothing was searched.
        </p>
      </div>
    )
  const { parts, order } = splitCitations(res.answer)
  const byId = Object.fromEntries(res.sources.map((s) => [s.id, s]))
  return (
    <div className="bubble assistant">
      <p className="answer">
        {parts.map((p, i) =>
          typeof p === 'number' ? (
            <sup key={i} className="cite" title={order[p - 1]}>
              {p}
            </sup>
          ) : (
            <span key={i}>{p}</span>
          ),
        )}
      </p>
      {order.length > 0 && (
        <ol className="sources" aria-label="Sources">
          {order.map((id) => (
            <li key={id}>
              <span className="source-path">{byId[id]?.source ?? id}</span>
              {byId[id] && <span className="excerpt">{byId[id].excerpt}</span>}
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}
