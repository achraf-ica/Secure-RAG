import { useState } from 'react'
import { describeSource } from '../../admin'
import type { Api, DocumentItem } from '../../api'
import { ErrorBox, Table } from '../../components/Table'
import { formatTime, useLoad, userLabel } from '../../load'

export function Uploads({ api }: { api: Api }) {
  const { data, error, reload } = useLoad<DocumentItem[]>(api.uploads)
  const [search, setSearch] = useState('')
  const wanted = search.trim().toLowerCase()
  const shown = data?.filter((d) => {
    const { name, collection } = describeSource(d.source)
    return `${name} ${collection} ${d.uploaded_by}`.toLowerCase().includes(wanted)
  })
  return (
    <section className="page wide">
      <h1>Published uploads</h1>
      <p className="muted">Uploaded documents that people can search now.</p>
      <div className="toolbar">
        <input
          type="search"
          aria-label="Search uploads"
          placeholder="Search by name, collection or user"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <button className="secondary" onClick={reload}>
          Refresh
        </button>
      </div>
      {error ? (
        <ErrorBox text={error} />
      ) : (
        <Table
          head={['Document', 'Collection', 'Uploaded by', 'Uploaded']}
          empty={wanted ? 'No upload matches your search.' : 'No uploaded document is published.'}
          rows={shown?.map((d) => {
            const { name, collection } = describeSource(d.source)
            return (
              <tr key={d.source}>
                <td className="path">{name}</td>
                <td>{collection}</td>
                <td>{userLabel(d.uploaded_by)}</td>
                <td className="time">{formatTime(d.ingested_at)}</td>
              </tr>
            )
          })}
        />
      )}
    </section>
  )
}
