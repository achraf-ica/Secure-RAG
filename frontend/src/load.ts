import { useEffect, useState } from 'react'
import { ApiError } from './api'

export function messageOf(e: unknown): string {
  return e instanceof ApiError ? e.message : 'The gateway could not be reached.'
}

/** Load on mount and whenever `load` changes; an older, slower reply never wins. */
export function useLoad<T>(load: () => Promise<T>) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [round, setRound] = useState(0)
  useEffect(() => {
    let current = true
    load().then(
      (d) => {
        if (!current) return
        setData(d)
        setError(null)
      },
      (e) => {
        if (current) setError(messageOf(e))
      },
    )
    return () => {
      current = false
    }
  }, [load, round])
  return { data, setData, error, reload: () => setRound((n) => n + 1) }
}

export function formatTime(iso: string): string {
  const date = new Date(iso)
  return Number.isNaN(date.getTime())
    ? iso
    : date.toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' })
}

/** Older log entries only hold the long subject id; its start is enough to tell users apart. */
export function userLabel(user: string): string {
  return /^[0-9a-f-]{36}$/.test(user) ? `${user.slice(0, 8)}…` : user
}
