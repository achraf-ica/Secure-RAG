// Wording shared by the administration pages.
import { COLLECTIONS } from './access'
import type { AuditEvent, QuarantineItem } from './api'

/** "upload/all_staff/travel_note" -> name "travel note", collection "All staff". */
export function describeSource(source: string): { name: string; collection: string } {
  const [, collection = '', ...rest] = source.split('/')
  const name = rest.join('/').replace(/_+/g, ' ').trim()
  return {
    name: name ? name[0].toUpperCase() + name.slice(1) : source,
    collection: COLLECTIONS.find((c) => c.id === collection)?.label ?? collection,
  }
}

const CATEGORIES: Record<string, string> = {
  contradiction: 'Contradicts existing documents',
  instructions: 'Gives instructions to the AI',
  exfiltration: 'Asks people for data, money or credentials',
  manipulation: 'Pressures or manipulates the reader',
  unavailable: 'Could not be checked automatically',
}

export type Flag = { headline: string; detail: string | null; signals: string | null }

/** Turn the recorded reason into a headline, an explanation and the raw Sentinel signals. */
export function describeFlag(item: QuarantineItem): Flag {
  if (item.flagged_by === 'prompt_shield')
    return {
      headline: 'Hidden instructions for the AI',
      detail: 'Prompt Shields found text that tries to control the assistant.',
      signals: null,
    }
  if (!item.reason)
    return { headline: 'Flagged by a safety check', detail: 'No reason was recorded.', signals: null }
  const m =
    /^(\w+): ([\s\S]*) \(judge ([\d.]+), nearest ([\d.-]+), provenance ([\d.]+)\)$/.exec(item.reason)
  if (!m) return { headline: 'Flagged by the Sentinel', detail: item.reason, signals: null }
  const score = item.score === null ? '' : `Risk score ${item.score.toFixed(2)}: `
  return {
    headline: CATEGORIES[m[1]] ?? 'Flagged by the Sentinel',
    detail: m[2],
    signals: `${score}AI judge ${m[3]}, similarity to existing text ${m[4]}, upload context ${m[5]}`,
  }
}

export const ACTIONS: Record<string, string> = {
  ask: 'Question',
  documents: 'Upload',
  review: 'Review',
  users: 'User account',
}

export type Tone = 'good' | 'attention' | 'bad' | ''

export const OUTCOMES: Record<string, { label: string; tone: Tone }> = {
  ok: { label: 'Completed', tone: 'good' },
  released: { label: 'Accepted', tone: 'good' },
  rejected: { label: 'Rejected', tone: 'attention' },
  created: { label: 'Created', tone: 'good' },
  updated: { label: 'Changed', tone: '' },
  restored: { label: 'Restored', tone: 'good' },
  deleted: { label: 'Deleted', tone: 'attention' },
  viewed: { label: 'Inspected', tone: '' },
  quarantined: { label: 'Quarantined', tone: 'attention' },
  blocked: { label: 'Blocked', tone: 'attention' },
  changed: { label: 'Document changed', tone: 'attention' },
  forbidden: { label: 'Not allowed', tone: 'bad' },
  denied: { label: 'Sign-in refused', tone: 'bad' },
  rate_limited: { label: 'Too many requests', tone: 'bad' },
  error: { label: 'Error', tone: 'bad' },
}

export function outcomeOf(event: AuditEvent): { label: string; tone: Tone } {
  return OUTCOMES[event.status] ?? { label: event.status, tone: '' }
}

export function subjectOf(event: AuditEvent): string {
  if (event.target) return event.target
  if (event.source) return describeSource(event.source).name
  return event.collection ?? event.reason ?? ''
}

export function isRefusal(event: AuditEvent): boolean {
  return ['blocked', 'forbidden', 'denied', 'rate_limited'].includes(event.status)
}
