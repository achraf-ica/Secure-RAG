import { useEffect, useRef, useState } from 'react'
import { examplesFor } from '../access'
import { ApiError, type Api, type AskResponse } from '../api'
import { Answer } from '../components/Answer'

type Turn =
  | { kind: 'user'; text: string }
  | { kind: 'answer'; res: AskResponse; seconds: number }
  | { kind: 'error'; text: string; question: string }

export type AskPageProps = { api: Api; roles: string[]; onSessionExpired: () => void }

export function AskPage({ api, roles, onSessionExpired }: AskPageProps) {
  const [turns, setTurns] = useState<Turn[]>([])
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const endRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)

  // Braces matter: newer browsers return a Promise from scrollIntoView, and an effect
  // may only return a cleanup function.
  useEffect(() => {
    if (turns.length) endRef.current?.scrollIntoView?.({ block: 'end' })
  }, [turns, busy])

  async function send(text: string) {
    const q = text.trim()
    if (!q || busy) return
    setTurns((t) => [...t, { kind: 'user', text: q }])
    setQuestion('')
    setBusy(true)
    const started = performance.now()
    try {
      const res = await api.ask(q)
      const seconds = (performance.now() - started) / 1000
      setTurns((t) => [...t, { kind: 'answer', res, seconds }])
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSessionExpired()
      const message =
        e instanceof ApiError ? e.message : 'The assistant could not be reached. Is the gateway running?'
      setTurns((t) => [...t, { kind: 'error', text: message, question: q }])
    } finally {
      setBusy(false)
      inputRef.current?.focus()
    }
  }

  return (
    <section className="ask">
      <div className="conversation" aria-live="polite">
        {turns.length === 0 && (
          <div className="empty">
            <h1>Ask about company documents</h1>
            <p className="muted">
              Answers cite the documents they come from. Each question is answered on its own, so
              include the details you need.
            </p>
            <div className="examples">
              {examplesFor(roles).map((ex) => (
                <button key={ex.question} className="example" onClick={() => void send(ex.question)}>
                  <span className="example-label">{ex.label}</span>
                  {ex.question}
                </button>
              ))}
            </div>
          </div>
        )}
        {turns.map((t, i) => (
          <TurnView key={i} turn={t} busy={busy} onRetry={(q) => void send(q)} />
        ))}
        {busy && <Pending />}
        <div ref={endRef} className="end" />
      </div>

      <form
        className="composer"
        onSubmit={(e) => {
          e.preventDefault()
          void send(question)
        }}
      >
        <div className="composer-box">
          <textarea
            ref={inputRef}
            aria-label="Your question"
            placeholder="Ask a question about company documents"
            value={question}
            maxLength={2000}
            rows={2}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                void send(question)
              }
            }}
          />
          <button type="submit" className="primary" disabled={busy || !question.trim()}>
            Ask
          </button>
        </div>
        <div className="composer-hint">
          <span>Enter to ask, Shift+Enter for a new line</span>
          {turns.length > 0 && !busy && (
            <button type="button" className="link" onClick={() => setTurns([])}>
              Clear conversation
            </button>
          )}
        </div>
      </form>
    </section>
  )
}

function Pending() {
  const [seconds, setSeconds] = useState(0)
  useEffect(() => {
    const id = setInterval(() => setSeconds((s) => s + 1), 1000)
    return () => clearInterval(id)
  }, [])
  return (
    <div className="pending">
      <span className="spinner" aria-hidden="true" />
      Searching and checking documents
      <span aria-hidden="true">{seconds > 0 && `${seconds} s`}</span>
    </div>
  )
}

type TurnViewProps = { turn: Turn; busy: boolean; onRetry: (question: string) => void }

function TurnView({ turn, busy, onRetry }: TurnViewProps) {
  if (turn.kind === 'user') return <div className="question">{turn.text}</div>
  if (turn.kind === 'error')
    return (
      <div className="result error" role="alert">
        <strong>No answer</strong>
        <p>{turn.text}</p>
        <button className="secondary" disabled={busy} onClick={() => onRetry(turn.question)}>
          Try again
        </button>
      </div>
    )
  if (turn.res.blocked)
    return (
      <div className="result warning" role="alert">
        <strong>Blocked by the safety filter</strong>
        <p>{turn.res.answer}</p>
      </div>
    )
  return <Answer res={turn.res} seconds={turn.seconds} />
}
