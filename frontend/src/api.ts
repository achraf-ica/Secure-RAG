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
