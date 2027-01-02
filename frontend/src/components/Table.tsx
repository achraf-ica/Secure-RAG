import type { ReactNode } from 'react'

export function ErrorBox({ text }: { text: string }) {
  return (
    <div className="result error" role="alert">
      <strong>Something went wrong</strong>
      <p>{text}</p>
    </div>
  )
}

type TableProps = { head: string[]; rows: ReactNode[] | undefined; empty: string }

export function Table({ head, rows, empty }: TableProps) {
  if (!rows) return <p className="muted">Loading…</p>
  if (rows.length === 0) return <div className="result neutral">{empty}</div>
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            {head.map((h) => (
              <th key={h} scope="col">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
  )
}
