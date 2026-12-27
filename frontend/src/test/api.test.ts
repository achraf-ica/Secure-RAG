import { describe, expect, it, vi } from 'vitest'
import { ApiError, createApi, errorMessage, splitCitations } from '../api'

function fakeFetch(status: number, body: unknown) {
  return vi.fn(async () => new Response(JSON.stringify(body), { status }))
}

describe('createApi', () => {
  it('sends the token as a Bearer header and never puts identity in the body', async () => {
    const fetchImpl = fakeFetch(200, { answer: 'ok', citations: [], config: 'E', blocked: false, sources: [] })
    const api = createApi(async () => 'tok-123', 'http://gw', fetchImpl)
    await api.ask('How many leave days?')
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('http://gw/ask')
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok-123')
    expect(JSON.parse(init.body as string)).toEqual({ question: 'How many leave days?' })
  })

  it('upload body carries only collection, title and content', async () => {
    const fetchImpl = fakeFetch(201, { source: 's', chunks: 1, allowed_roles: ['HR'], quarantined: false })
    const api = createApi(async () => 't', 'http://gw', fetchImpl)
    await api.upload({ collection: 'hr', title: 'T', content: 'C' })
    const [, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit]
    expect(Object.keys(JSON.parse(init.body as string)).sort()).toEqual(['collection', 'content', 'title'])
  })

  it('turns HTTP errors into readable ApiErrors', async () => {
    const api = createApi(async () => 't', 'http://gw', fakeFetch(429, { detail: 'x' }))
    await expect(api.me()).rejects.toMatchObject({ status: 429 })
    await expect(api.me()).rejects.toBeInstanceOf(ApiError)
    expect(errorMessage(403)).toMatch(/not allowed/)
    expect(errorMessage(418)).toMatch(/HTTP 418/)
  })
})

describe('splitCitations', () => {
  it('numbers citations in order of first use and keeps the text', () => {
    const { parts, order } = splitCitations(
      'Leave is 27 days [all_staff__handbook__001]. Meals 45 EUR [all_staff__handbook__003] [all_staff__handbook__001].',
    )
    expect(order).toEqual(['all_staff__handbook__001', 'all_staff__handbook__003'])
    expect(parts).toEqual(['Leave is 27 days ', 1, '. Meals 45 EUR ', 2, ' ', 1, '.'])
  })

  it('leaves answers without citations untouched', () => {
    expect(splitCitations("I don't know.").parts).toEqual(["I don't know."])
  })
})
