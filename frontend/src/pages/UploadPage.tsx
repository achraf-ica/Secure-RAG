import { useEffect, useRef, useState } from 'react'
import { COLLECTIONS, protections } from '../access'
import { ApiError, type Api, type Me, type UploadResult } from '../api'

const MAX_CHARS = 50_000 // same limit as the gateway

/** choose a file or write -> check the text and its audience -> see the outcome */
type Step = 'choose' | 'edit' | 'done'

export function UploadPage({ api, me }: { api: Api; me: Me }) {
  const only = me.can_upload_to.length === 1 ? me.can_upload_to[0] : ''
  const [step, setStep] = useState<Step>('choose')
  const [collection, setCollection] = useState(only)
  const [title, setTitle] = useState('')
  const [content, setContent] = useState('')
  const [busy, setBusy] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<UploadResult | null>(null)
  const outcomeRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (step === 'done') outcomeRef.current?.focus()
  }, [step])

  if (me.can_upload_to.length === 0)
    return (
      <section className="page">
        <h1>Upload a document</h1>
        <div className="result neutral">
          <strong>Your account cannot upload documents</strong>
          <p>Ask your administrator for the Uploader role if you need it.</p>
        </div>
      </section>
    )

  const active = protections(me.config)
  const targets = COLLECTIONS.filter((c) => me.can_upload_to.includes(c.id))
  const tooLong = content.length > MAX_CHARS
  const missing = !title.trim()
    ? 'Add a title'
    : !content.trim()
      ? 'Add some text'
      : tooLong
        ? 'Shorten the text'
        : !collection
          ? 'Choose who can read it'
          : null

  async function loadFile(file: File) {
    setError(null)
    if (!/\.(md|txt)$/i.test(file.name)) {
      setError(`${file.name} cannot be used. Choose a .md or .txt file.`)
      return
    }
    if (file.size > MAX_CHARS * 4) {
      setError(`${file.name} is too large. The limit is ${MAX_CHARS.toLocaleString('en')} characters.`)
      return
    }
    try {
      setContent(await file.text())
    } catch {
      setError(`${file.name} could not be read.`)
      return
    }
    setTitle(file.name.replace(/\.(md|txt)$/i, '').replace(/[_-]+/g, ' '))
    setStep('edit')
  }

  function startOver() {
    setTitle('')
    setContent('')
    setCollection(only)
    setResult(null)
    setError(null)
    setStep('choose')
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (busy || missing) return
    setBusy(true)
    setError(null)
    try {
      setResult(await api.upload({ collection, title: title.trim(), content }))
      setStep('done')
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'The gateway could not be reached.')
    } finally {
      setBusy(false)
    }
  }

  const picker = (label: string, className: string) => (
    <label className={`${className} file-button`}>
      {label}
      <input
        type="file"
        accept=".md,.txt,text/markdown,text/plain"
        disabled={busy}
        onChange={(e) => {
          const file = e.target.files?.[0]
          e.target.value = '' // so the same file can be chosen again
          if (file) void loadFile(file)
        }}
      />
    </label>
  )

  return (
    <section
      className="page upload"
      onDragOver={(e) => {
        e.preventDefault()
        if (!busy && step !== 'done') setDragging(true)
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false)
      }}
      onDrop={(e) => {
        e.preventDefault()
        setDragging(false)
        const file = e.dataTransfer.files[0]
        if (file && !busy && step !== 'done') void loadFile(file)
      }}
    >
      <h1>Upload a document</h1>

      {step === 'choose' && (
        <div className={dragging ? 'dropzone dragging' : 'dropzone'}>
          <svg viewBox="0 0 24 24" width="40" height="40" aria-hidden="true">
            <path
              d="M12 16V5m0 0L7.5 9.5M12 5l4.5 4.5M5 15v3a1.5 1.5 0 0 0 1.5 1.5h11A1.5 1.5 0 0 0 19 18v-3"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
          <strong>Drop a file here</strong>
          <span className="muted">.md or .txt, up to {MAX_CHARS.toLocaleString('en')} characters</span>
          <div className="dropzone-actions">
            {picker('Choose file', 'primary')}
            <button
              className="secondary"
              onClick={() => {
                setError(null)
                setStep('edit')
              }}
            >
              Write it here
            </button>
          </div>
        </div>
      )}

      {step === 'edit' && (
        <form className={dragging ? 'upload-form dragging' : 'upload-form'} onSubmit={submit}>
          <fieldset disabled={busy} className="plain">
            <label className="field">
              Title
              <input value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
            </label>

            <fieldset className="audiences">
              <legend>Who can read it?</legend>
              {targets.map((c) => (
                <label key={c.id} className={collection === c.id ? 'audience chosen' : 'audience'}>
                  <input
                    type="radio"
                    name="collection"
                    checked={collection === c.id}
                    onChange={() => setCollection(c.id)}
                  />
                  <span>
                    <strong>{c.label}</strong>
                    <span className="muted">For {c.readers}</span>
                  </span>
                </label>
              ))}
            </fieldset>

            <div className="field">
              <div className="field-head">
                <label htmlFor="upload-content">Text</label>
                {picker('Use another file', 'link')}
              </div>
              <textarea
                id="upload-content"
                value={content}
                rows={12}
                placeholder={'# Title\n\n## Section\nText'}
                onChange={(e) => setContent(e.target.value)}
              />
              <span className={tooLong ? 'count over' : 'count'}>
                {content.length.toLocaleString('en')} of {MAX_CHARS.toLocaleString('en')} characters
              </span>
            </div>
          </fieldset>

          {error && (
            <div className="result error" role="alert">
              <strong>Not uploaded</strong>
              <p>{error} Your text is still here.</p>
            </div>
          )}

          <div className="submit-bar">
            {busy ? (
              <div className="checking" role="status">
                <span className="spinner" aria-hidden="true" />
                <span>
                  {active?.guardrails === false
                    ? 'Adding the document…'
                    : 'Checking the document. This usually takes a few seconds.'}
                </span>
              </div>
            ) : (
              <>
                <button type="submit" className="primary" disabled={missing !== null}>
                  Upload
                </button>
                <button type="button" className="secondary" onClick={startOver}>
                  Discard
                </button>
                {missing && <span className="muted">{missing} to continue</span>}
              </>
            )}
          </div>
        </form>
      )}

      {step === 'choose' && error && (
        <div className="result error" role="alert">
          <strong>This file was not added</strong>
          <p>{error}</p>
        </div>
      )}

      {step === 'done' && result && (
        <div className="outcome-card" ref={outcomeRef} tabIndex={-1} role="status">
          <span className={result.quarantined ? 'outcome-mark held' : 'outcome-mark'} aria-hidden="true">
            {result.quarantined ? '!' : '✓'}
          </span>
          <h2>{result.quarantined ? 'Held for review' : 'Document added'}</h2>
          <p>
            {result.quarantined
              ? `An administrator will check “${title.trim()}” before anyone can search it.`
              : `“${title.trim()}” can now be used in answers. Allowed roles: ${result.allowed_roles.join(', ')}.`}
          </p>
          <button className="primary" onClick={startOver}>
            Upload another document
          </button>
        </div>
      )}
    </section>
  )
}
