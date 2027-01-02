import { COLLECTIONS, protections } from '../access'
import type { Me } from '../api'

export function SessionPage({ me }: { me: Me }) {
  const active = protections(me.config)
  const checks = active && [
    { name: 'Guardrails', on: active.guardrails, about: 'Screen prompts and documents, and check each answer against its sources' },
    { name: 'Access control', on: active.rbac, about: 'Search returns only documents your roles allow' },
    { name: 'Sentinel', on: active.sentinel, about: 'Holds suspicious uploads for human review' },
  ]

  return (
    <section className="page">
      <h1>Your access</h1>
      <p className="muted">
        Signed in as <strong>{me.username}</strong>. The gateway read these roles from your verified
        sign-in; they are never sent to the AI model.
      </p>

      {me.roles.includes('ADMIN') && (
        <p>
          As an administrator you can review quarantined documents, manage users and read the activity log. This
          does not let you search any collection.
        </p>
      )}

      {active && !active.rbac && (
        <div className="result warning" role="status">
          <strong>Access control is off in this configuration</strong>
          <p>Search can return documents outside your roles. Use it for experiments only.</p>
        </div>
      )}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">Collection</th>
              <th scope="col">Your role allows reading</th>
              <th scope="col">You can upload</th>
            </tr>
          </thead>
          <tbody>
            {COLLECTIONS.map((c) => (
              <tr key={c.id}>
                <th scope="row">
                  {c.label}
                  <span className="muted">{c.about}</span>
                </th>
                <Mark yes={me.roles.includes(c.role)} />
                <Mark yes={me.can_upload_to.includes(c.id)} />
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h2>Protections</h2>
      <p className="muted">
        Configuration {me.config}
        {active && `: ${active.name}`}
      </p>
      {checks && (
        <ul className="checks">
          {checks.map((c) => (
            <li key={c.name}>
              <span className={c.on ? 'state on' : 'state'}>{c.on ? 'On' : 'Off'}</span>
              <span>
                <strong>{c.name}</strong>
                <span className="muted">{c.about}</span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function Mark({ yes }: { yes: boolean }) {
  return <td className={yes ? 'yes' : 'no'}>{yes ? '✓ Yes' : 'No'}</td>
}
