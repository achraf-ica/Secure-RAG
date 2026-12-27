import { useState } from 'react'
import { ApiError, type Api, type Me, type UploadResult } from '../api'

const LABELS: Record<string, string> = {
  all_staff: 'All staff',
  hr: 'HR',
  tech: 'Tech',
  executive: 'Executive',
}

type Outcome = { kind: 'ok'; result: UploadResult } | { kind: 'error'; text: string }

export function UploadPage({ api, me }: { api: Api; me: Me }) {
  const [collection, setCollection] = useState(me.can_upload_to[0] ?? '')
  const [title, setTitle] = useState('')
  const [content, setContent] = useState('')
  const [busy, setBusy] = useState(false)
  const [outcome, setOutcome] = useState<Outcome | null>(null)

  if (me.can_upload_to.length === 0)
    return (
      <section className="card notice">
        <h2>Upload a document</h2>
        <p>
          Your account cannot upload documents. Uploading needs the <code>UPLOADER</code> permission
          plus the role of the collection you upload to.
        </p>
      </section>
    )

  async function loadFile(file: File) {
    setContent(await file.text())
    if (!title) setTitle(file.name.replace(/\.(md|txt)$/i, ''))
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setOutcome(null)
    try {
      const result = await api.upload({ collection, title: title.trim(), content })
      setOutcome({ kind: 'ok', result })
      if (!result.quarantined) {
        setTitle('')
        setContent('')
      }
    } catch (err) {
      setOutcome({ kind: 'error', text: err instanceof ApiError ? err.message : 'Upload failed.' })
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card">
      <h2>Upload a document</h2>
      <p className="muted">
        The server decides who can read it from the collection you pick. Every document is
        screened for hidden instructions and poisoning before it becomes searchable.
      </p>
      <form className="upload-form" onSubmit={submit}>
        <label>
          Collection
          <select value={collection} onChange={(e) => setCollection(e.target.value)}>
            {me.can_upload_to.map((c) => (
              <option key={c} value={c}>
                {LABELS[c] ?? c}
              </option>
            ))}
          </select>
        </label>
        <label>
          Title
          <input value={title} maxLength={200} required onChange={(e) => setTitle(e.target.value)} />
        </label>
        <label>
          Content (Markdown)
          <textarea
            value={content}
            rows={12}
            maxLength={50000}
            required
            placeholder={'# Title\n\n## Section\nText…'}
            onChange={(e) => setContent(e.target.value)}
          />
        </label>
        <div className="row">
          <label className="file">
            Load a .md or .txt file
            <input
              type="file"
              accept=".md,.txt,text/markdown,text/plain"
              onChange={(e) => e.target.files?.[0] && void loadFile(e.target.files[0])}
            />
          </label>
          <button type="submit" className="primary" disabled={busy || !title.trim() || !content.trim()}>
            {busy ? 'Screening…' : 'Upload'}
          </button>
        </div>
      </form>

      {outcome?.kind === 'ok' && !outcome.result.quarantined && (
        <div className="result success" role="status">
          <strong>✓ Indexed</strong> {outcome.result.chunks} chunk(s), readable by{' '}
          {outcome.result.allowed_roles.join(', ')}.
        </div>
      )}
      {outcome?.kind === 'ok' && outcome.result.quarantined && (
        <div className="result warning" role="status">
          <strong>⚑ Held for review</strong> The document was flagged by the safety checks and is in
          quarantine. It is not searchable until a reviewer releases it.
        </div>
      )}
      {outcome?.kind === 'error' && (
        <div className="result error" role="alert">
          <strong>⚠ Not uploaded</strong> {outcome.text}
        </div>
      )}
    </section>
  )
}
