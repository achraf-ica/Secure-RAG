import { useState } from 'react'
import { ApiError, type Account, type AccountWithPassword, type Api, type Profile } from '../../api'
import { ErrorBox, Table } from '../../components/Table'
import { messageOf, useLoad } from '../../load'

const ROLES: { id: string; label: string; about: string }[] = [
  { id: 'ALL_STAFF', label: 'All staff', about: 'Reads company-wide documents' },
  { id: 'HR', label: 'HR', about: 'Reads HR documents' },
  { id: 'TECH', label: 'Tech', about: 'Reads engineering documents' },
  { id: 'EXECUTIVE', label: 'Executive', about: 'Reads executive documents' },
  { id: 'UPLOADER', label: 'Uploader', about: 'Uploads to the collections they can read' },
  { id: 'ADMIN', label: 'Administrator', about: 'Reviews and manages users; cannot be combined' },
]

type Screen = { kind: 'list' } | { kind: 'new' } | { kind: 'manage'; user: Account }

function userError(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 404) return 'This user no longer exists.'
    if (e.status === 409) return 'This username or email is already in use.'
    if (e.status === 422) return 'Check the username, names and email: one of them is not valid.'
  }
  return messageOf(e)
}

export function Users({ api, ownId }: { api: Api; ownId: string }) {
  const { data, setData, error, reload } = useLoad<Account[]>(api.users)
  const [screen, setScreen] = useState<Screen>({ kind: 'list' })
  const [issued, setIssued] = useState<AccountWithPassword | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [search, setSearch] = useState('')

  function put(user: Account) {
    setData((users) =>
      [...(users ?? []).filter((u) => u.id !== user.id), user].sort((a, b) =>
        a.username.localeCompare(b.username),
      ),
    )
  }
  function open(next: Screen) {
    setNotice(null)
    setIssued(null)
    setScreen(next)
  }
  function finish(message: string | null) {
    setNotice(message)
    setScreen({ kind: 'list' })
  }

  if (screen.kind === 'new')
    return (
      <section className="page wide">
        <button className="link back" onClick={() => finish(null)}>
          ← Users
        </button>
        <h1>Add user</h1>
        <div className="panel">
          <UserForm
            submitLabel="Create user"
            onCancel={() => finish(null)}
            onSubmit={async (profile, username) => {
              const created = await api.createUser({ username, ...profile })
              put(created.user)
              setIssued(created)
              finish(null)
            }}
          />
        </div>
      </section>
    )

  if (screen.kind === 'manage') {
    const { user } = screen
    return (
      <section className="page wide">
        <button className="link back" onClick={() => finish(null)}>
          ← Users
        </button>
        <h1>{user.username}</h1>
        <div className="user-columns">
          <div className="panel">
            <h2>Profile and roles</h2>
            <UserForm
              user={user}
              submitLabel="Save changes"
              onCancel={() => finish(null)}
              onSubmit={async (profile) => {
                put(await api.updateUser(user.id, profile))
                finish(`${user.username} was changed. New roles apply from their next request.`)
              }}
            />
          </div>
          <div className="panel">
            <h2>Account access</h2>
            <p className={user.enabled ? 'outcome good' : 'outcome bad'}>
              {user.enabled ? 'Active' : 'Quarantined'}
            </p>
            {user.enabled ? (
              <AccountAction
                title="Compromised account?"
                about="Signs the user out everywhere at once and blocks sign-in. Nothing is deleted, and you can restore access later."
                button="Quarantine user"
                question={`Quarantine ${user.username}?`}
                confirm="Yes, quarantine"
                run={async () => {
                  put(await api.quarantineUser(user.id))
                  finish(
                    `${user.username} is quarantined. Check Published uploads for documents they added.`,
                  )
                }}
              />
            ) : (
              <AccountAction
                title="Restore access"
                about="Lets the user sign in again with a new one-time password. The old password stops working."
                button="Restore access"
                question={`Restore access for ${user.username}?`}
                confirm="Yes, restore"
                run={async () => {
                  const restored = await api.restoreUser(user.id)
                  put(restored.user)
                  setIssued(restored)
                  finish(null)
                }}
              />
            )}
            <AccountAction
              title="Delete user"
              about="Removes the account permanently. Documents they uploaded and their activity log entries stay."
              button="Delete user"
              question={`Delete ${user.username} permanently?`}
              confirm="Yes, delete"
              run={async () => {
                await api.deleteUser(user.id)
                setData((users) => users && users.filter((u) => u.id !== user.id))
                finish(`${user.username} was deleted.`)
              }}
            />
          </div>
        </div>
      </section>
    )
  }

  const wanted = search.trim().toLowerCase()
  const shown = data?.filter((u) =>
    `${u.username} ${u.first_name} ${u.last_name} ${u.email} ${u.roles.join(' ')}`
      .toLowerCase()
      .includes(wanted),
  )
  return (
    <section className="page wide">
      <div className="page-head">
        <div>
          <h1>Users</h1>
          <p className="muted">Who can sign in, and what each person may read or do.</p>
        </div>
        <button className="primary" onClick={() => open({ kind: 'new' })}>
          Add user
        </button>
      </div>
      <div className="toolbar">
        <input
          type="search"
          aria-label="Search users"
          placeholder="Search by name, email or role"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <button className="secondary" onClick={reload}>
          Refresh
        </button>
      </div>
      {issued && <IssuedPassword issued={issued} onDone={() => setIssued(null)} />}
      {notice && (
        <div className="result success" role="status">
          <strong>{notice}</strong>
        </div>
      )}
      {error ? (
        <ErrorBox text={error} />
      ) : (
        <Table
          head={['User', 'Roles', 'Status', '']}
          empty={wanted ? 'No user matches your search.' : 'There are no users.'}
          rows={shown?.map((u) => (
            <tr key={u.id}>
              <td className="path">
                {u.username}
                <span className="muted">
                  {u.first_name} {u.last_name}, {u.email}
                </span>
              </td>
              <td>
                <span className="chips">
                  {u.roles.length === 0
                    ? 'None'
                    : u.roles.map((r) => (
                        <span key={r} className="chip">
                          {r}
                        </span>
                      ))}
                </span>
              </td>
              <td className={u.enabled ? 'outcome good' : 'outcome bad'}>
                {u.enabled ? 'Active' : 'Quarantined'}
              </td>
              <td>
                {u.id === ownId ? (
                  <span className="muted">Your account</span>
                ) : (
                  <button
                    className="secondary"
                    aria-label={`Manage ${u.username}`}
                    onClick={() => open({ kind: 'manage', user: u })}
                  >
                    Manage
                  </button>
                )}
              </td>
            </tr>
          ))}
        />
      )}
    </section>
  )
}

function IssuedPassword({ issued, onDone }: { issued: AccountWithPassword; onDone: () => void }) {
  const [copied, setCopied] = useState(false)
  return (
    <div className="result warning" role="status">
      <strong>One-time password for {issued.user.username}</strong>
      <p>
        Copy it now: it is not shown again. The user must choose their own password at the next
        sign-in.
      </p>
      <div className="password">
        <code>{issued.temporary_password}</code>
        <button
          className="secondary"
          onClick={() =>
            void navigator.clipboard.writeText(issued.temporary_password).then(
              () => setCopied(true),
              () => setCopied(false),
            )
          }
        >
          {copied ? 'Copied' : 'Copy'}
        </button>
        <button className="secondary" onClick={onDone}>
          Done
        </button>
      </div>
    </div>
  )
}

type UserFormProps = {
  user?: Account
  submitLabel: string
  onSubmit: (profile: Profile, username: string) => Promise<void>
  onCancel: () => void
}

function UserForm({ user, submitLabel, onSubmit, onCancel }: UserFormProps) {
  const [username, setUsername] = useState(user?.username ?? '')
  const [first, setFirst] = useState(user?.first_name ?? '')
  const [last, setLast] = useState(user?.last_name ?? '')
  const [email, setEmail] = useState(user?.email ?? '')
  const [roles, setRoles] = useState<string[]>(user?.roles ?? ['ALL_STAFF'])
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const isAdmin = roles.includes('ADMIN')

  function toggle(id: string) {
    setRoles((current) => {
      if (current.includes(id)) return current.filter((r) => r !== id)
      return id === 'ADMIN' ? ['ADMIN'] : [...current, id]
    })
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setFailure(null)
    try {
      await onSubmit({ first_name: first, last_name: last, email, roles }, username)
    } catch (err) {
      setFailure(userError(err))
      setBusy(false)
    }
  }

  return (
    <>
      <form className="user-form" onSubmit={submit}>
        {!user && (
          <label>
            Username
            <input
              value={username}
              required
              pattern="[a-z0-9][a-z0-9._\-]{2,39}"
              autoComplete="off"
              autoCapitalize="none"
              onChange={(e) => setUsername(e.target.value)}
            />
            <span className="hint">3 to 40 lowercase letters, digits, dots or dashes</span>
          </label>
        )}
        <label>
          Email
          <input
            type="email"
            value={email}
            required
            maxLength={120}
            autoComplete="off"
            onChange={(e) => setEmail(e.target.value)}
          />
        </label>
        <label>
          First name
          <input
            value={first}
            required
            maxLength={60}
            autoComplete="off"
            onChange={(e) => setFirst(e.target.value)}
          />
        </label>
        <label>
          Last name
          <input
            value={last}
            required
            maxLength={60}
            autoComplete="off"
            onChange={(e) => setLast(e.target.value)}
          />
        </label>
        <fieldset>
          <legend>Roles</legend>
          {ROLES.map((r) => {
            const off = isAdmin && r.id !== 'ADMIN'
            return (
              <label key={r.id} className={off ? 'role off' : 'role'}>
                <input
                  type="checkbox"
                  checked={roles.includes(r.id)}
                  disabled={off}
                  onChange={() => toggle(r.id)}
                />
                <span>
                  {r.label}
                  <span className="muted">{r.about}</span>
                </span>
              </label>
            )
          })}
        </fieldset>
        <div className="decision">
          <button type="submit" className="primary" disabled={busy || roles.length === 0}>
            {submitLabel}
          </button>
          {!user && (
            <button type="button" className="secondary" disabled={busy} onClick={onCancel}>
            Cancel
          </button>
          )}
        </div>
      </form>
      {failure && <ErrorBox text={failure} />}
    </>
  )
}

type AccountActionProps = {
  title: string
  about: string
  button: string
  question: string
  confirm: string
  run: () => Promise<void>
}

function AccountAction({ title, about, button, question, confirm, run }: AccountActionProps) {
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)

  async function go() {
    setBusy(true)
    setFailure(null)
    try {
      await run()
    } catch (e) {
      setFailure(userError(e))
      setBusy(false)
      setAsking(false)
    }
  }

  return (
    <div className="account-actions">
      <h3>{title}</h3>
      <p className="muted">{about}</p>
      <div className="decision">
        {asking ? (
          <>
            <strong>{question}</strong>
            <button className="danger" disabled={busy} onClick={() => void go()}>
              {confirm}
            </button>
            <button className="secondary" disabled={busy} onClick={() => setAsking(false)}>
              Cancel
            </button>
          </>
        ) : (
          <button className="secondary" onClick={() => setAsking(true)}>
            {button}
          </button>
        )}
      </div>
      {failure && <ErrorBox text={failure} />}
    </div>
  )
}
