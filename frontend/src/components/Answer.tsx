import { useState, type ReactNode } from 'react'
import { splitCitations, type AskResponse } from '../api'

// Answers are rendered as React text nodes: HTML stays inert, and links are deliberately
// not clickable, because a poisoned document could try to plant one.

const INLINE = /\*\*([^*\n]+)\*\*|`([^`\n]+)`/g

function inlineText(text: string): ReactNode[] {
  const out: ReactNode[] = []
  let last = 0
  for (const m of text.matchAll(INLINE)) {
    if (m.index > last) out.push(text.slice(last, m.index))
    out.push(m[1] ? <strong key={m.index}>{m[1]}</strong> : <code key={m.index}>{m[2]}</code>)
    last = m.index + m[0].length
  }
  if (last < text.length) out.push(text.slice(last))
  return out
}

type Block = { list: 'ul' | 'ol' | null; start?: number; lines: string[] }

/** Group lines into paragraphs and simple lists. */
function toBlocks(answer: string): Block[] {
  const blocks: Block[] = []
  let open = false
  for (const line of answer.split('\n')) {
    if (!line.trim()) {
      open = false
      continue
    }
    const bullet = /^\s*[-*•]\s+(.*)$/.exec(line)
    const numbered = /^\s*(\d+)[.)]\s+(.*)$/.exec(line)
    const list = bullet ? 'ul' : numbered ? 'ol' : null
    const text = bullet?.[1] ?? numbered?.[2] ?? line
    const previous = blocks.at(-1)
    // A list may have blank lines between its items; paragraphs may not.
    if (previous && previous.list === list && (open || list)) previous.lines.push(text)
    else blocks.push({ list, start: numbered ? Number(numbered[1]) : undefined, lines: [text] })
    open = true
  }
  return blocks
}

export function Answer({ res, seconds }: { res: AskResponse; seconds: number }) {
  const [selected, setSelected] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const { parts, order } = splitCitations(res.answer)
  const byId = new Map(res.sources.map((s) => [s.id, s]))

  function renderLine(line: string): ReactNode[] {
    const split = splitCitations(line)
    return split.parts.map((p, i) => {
      if (typeof p === 'string') return <span key={i}>{inlineText(p)}</span>
      const id = split.order[p - 1]
      const n = order.indexOf(id) + 1
      return (
        <button
          key={i}
          type="button"
          className={selected === id ? 'cite selected' : 'cite'}
          aria-label={`Source ${n}`}
          aria-pressed={selected === id}
          title={byId.get(id)?.source ?? id}
          onClick={() => setSelected(selected === id ? null : id)}
        >
          {n}
        </button>
      )
    })
  }

  async function copy() {
    const text = parts.map((p) => (typeof p === 'number' ? `[${p}]` : p)).join('')
    const sources = order.map((id, i) => `[${i + 1}] ${byId.get(id)?.source ?? id}`).join('\n')
    try {
      await navigator.clipboard.writeText(sources ? `${text}\n\n${sources}` : text)
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch {
      setCopied(false)
    }
  }

  return (
    <article className="answer-card">
      <div className="answer">
        {toBlocks(res.answer).map((b, i) => {
          if (b.list) {
            const List = b.list
            return (
              <List key={i} start={b.list === 'ol' ? b.start : undefined}>
                {b.lines.map((l, j) => (
                  <li key={j}>{renderLine(l)}</li>
                ))}
              </List>
            )
          }
          return (
            <p key={i}>
              {b.lines.map((l, j) => (
                <span key={j}>
                  {j > 0 && <br />}
                  {renderLine(l)}
                </span>
              ))}
            </p>
          )
        })}
      </div>
      {order.length > 0 && (
        <ol className="sources" aria-label="Sources">
          {order.map((id, i) => {
            const source = byId.get(id)
            return (
              <li key={id} className={selected === id ? 'source selected' : 'source'}>
                <span className="source-number" aria-hidden="true">
                  {i + 1}
                </span>
                <span className="source-body">
                  <span className="source-path">{source?.source ?? id}</span>
                  {source && <span className="excerpt">{source.excerpt}</span>}
                </span>
              </li>
            )
          })}
        </ol>
      )}
      <footer className="answer-meta">
        <span>Answered in {seconds.toFixed(1)} s</span>
        <button type="button" className="link" onClick={() => void copy()}>
          {copied ? 'Copied' : 'Copy answer'}
        </button>
      </footer>
    </article>
  )
}
