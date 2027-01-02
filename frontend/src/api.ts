// Typed client for the gateway. Identity travels only as the Bearer token:
// request bodies never carry roles or ACLs (the gateway rejects them anyway).

export type Source = { id: string; source: string; excerpt: string }

export type AskResponse = {
  answer: string
  citations: string[]
  config: string
  blocked: boolean
  sources: Source[]
}

export type Me = {
  sub: string
  username: string
  roles: string[]
  can_upload_to: string[]
  config: string
}

export type UploadRequest = { collection: string; title: string; content: string }

export type UploadResult = {
  source: string
  chunks: number
  allowed_roles: string[]
  quarantined: boolean
}

export type DocumentItem = {
  source: string
  uploaded_by: string
  ingested_at: string
  allowed_roles: string[]
  chunks: number
}

export type QuarantineItem = DocumentItem & {
  flagged_by: string | null
  score: number | null
  reason: string | null
}

/** `version` identifies the exact text that was inspected; a decision must send it back. */
export type QuarantineDetail = QuarantineItem & { version: string; content: string[] }

export type Decision = 'release' | 'reject'

export type Account = {
  id: string
  username: string
  first_name: string
  last_name: string
  email: string
  enabled: boolean
  roles: string[]
}

export type Profile = Pick<Account, 'first_name' | 'last_name' | 'email' | 'roles'>

/** The password is shown once and must be replaced at the next sign-in. */
export type AccountWithPassword = { user: Account; temporary_password: string }

export type AuditEvent = {
  ts: string
  user: string
  username?: string
  action: string
  status: string
  source?: string
  collection?: string
  target?: string
  reason?: string
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

const MESSAGES: Record<number, string> = {
  401: 'Your session has expired. Please sign in again.',
  403: 'Your account is not allowed to do this.',
  404: 'This document is no longer in quarantine.',
  409: 'The document changed after you opened it. Open it again before deciding.',
  413: 'That document is too large.',
  422: 'The request was rejected as invalid.',
  429: 'Too many requests. Wait a minute and try again.',
  502: 'The assistant could not reach one of its services. Try again shortly.',
  503: 'A safety or identity service is unavailable, so the request was refused.',
}

export function errorMessage(status: number): string {
  return MESSAGES[status] ?? `Unexpected error (HTTP ${status}).`
}

export type Api = ReturnType<typeof createApi>

export function createApi(
  getToken: () => Promise<string>,
  baseUrl: string,
  fetchImpl: typeof fetch = (...args) => fetch(...args),
) {
  async function call<T>(path: string, init?: RequestInit): Promise<{ status: number; body: T }> {
    const token = await getToken()
    const res = await fetchImpl(`${baseUrl}${path}`, {
      ...init,
      headers: {
        Authorization: `Bearer ${token}`,
        ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      },
    })
    if (!res.ok) throw new ApiError(res.status, errorMessage(res.status))
    return { status: res.status, body: (await res.json()) as T }
  }

  return {
    me: async () => (await call<Me>('/me')).body,
    ask: async (question: string) =>
      (await call<AskResponse>('/ask', { method: 'POST', body: JSON.stringify({ question }) }))
        .body,
    upload: async (req: UploadRequest) =>
      (await call<UploadResult>('/documents', { method: 'POST', body: JSON.stringify(req) }))
        .body,

    // Administrators only: the gateway answers 403 to everyone else.
    quarantine: async () => (await call<QuarantineItem[]>('/admin/quarantine')).body,
    inspect: async (source: string) =>
      (await call<QuarantineDetail>(`/admin/quarantine/document?${new URLSearchParams({ source })}`))
        .body,
    decide: async (source: string, version: string, decision: Decision) =>
      (
        await call<{ source: string; status: string }>('/admin/quarantine/decision', {
          method: 'POST',
          body: JSON.stringify({ source, version, decision }),
        })
      ).body,
    users: async () => (await call<Account[]>('/admin/users')).body,
    createUser: async (profile: Profile & { username: string }) =>
      (
        await call<AccountWithPassword>('/admin/users', {
          method: 'POST',
          body: JSON.stringify(profile),
        })
      ).body,
    updateUser: async (id: string, profile: Profile) =>
      (
        await call<Account>(`/admin/users/${encodeURIComponent(id)}`, {
          method: 'POST',
          body: JSON.stringify(profile),
        })
      ).body,
    quarantineUser: async (id: string) =>
      (await call<Account>(`/admin/users/${encodeURIComponent(id)}/quarantine`, { method: 'POST' }))
        .body,
    restoreUser: async (id: string) =>
      (
        await call<AccountWithPassword>(`/admin/users/${encodeURIComponent(id)}/restore`, {
          method: 'POST',
        })
      ).body,
    deleteUser: async (id: string) =>
      (await call<Account>(`/admin/users/${encodeURIComponent(id)}/delete`, { method: 'POST' }))
        .body,
    uploads: async () => (await call<DocumentItem[]>('/admin/uploads')).body,
    audit: async (filter: { action?: string; outcome?: string } = {}) => {
      const params = new URLSearchParams(Object.entries(filter).filter(([, v]) => v))
      return (await call<AuditEvent[]>(`/admin/audit?${params}`)).body
    },
  }
}

// Same pattern as the backend's citation parser: [collection__doc__000].
const CITATION = /\[([A-Za-z0-9_=-]+__\d{3})\]/g

/** Split an answer into text and citation parts, numbering citations in order of use. */
export function splitCitations(answer: string): { parts: (string | number)[]; order: string[] } {
  const order: string[] = []
  const parts: (string | number)[] = []
  let last = 0
  for (const m of answer.matchAll(CITATION)) {
    if (m.index > last) parts.push(answer.slice(last, m.index))
    let n = order.indexOf(m[1])
    if (n === -1) n = order.push(m[1]) - 1
    parts.push(n + 1)
    last = m.index + m[0].length
  }
  if (last < answer.length) parts.push(answer.slice(last))
  return { parts, order }
}
