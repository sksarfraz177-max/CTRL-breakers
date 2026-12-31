/* eslint-disable @typescript-eslint/no-explicit-any */
import { mock, mockPhoto } from './mock'

export const DEMO = import.meta.env.VITE_DEMO === '1'
const BASE = (import.meta.env.VITE_API_URL || '') + '/api'
let token = ''
export const setToken = (t: string) => { token = t }

export class ApiError extends Error {
  status: number
  detail: unknown
  constructor(code: string, status: number, detail: unknown) {
    super(code)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

export async function api<T = any>(method: string, path: string, body?: any, opts?: { signal?: AbortSignal; authToken?: string }): Promise<T> {
  if (DEMO) return mock(method, path, body, opts?.authToken ?? token) as T
  const form = body instanceof FormData
  const bearer = opts?.authToken !== undefined ? opts.authToken : token
  const res = await fetch(BASE + path, {
    method,
    headers: { ...(bearer && { Authorization: `Bearer ${bearer}` }), ...(body && !form && { 'Content-Type': 'application/json' }) },
    body: form ? body : body && JSON.stringify(body),
    signal: opts?.signal,
  }).catch((e) => {
    if (e?.name === 'AbortError' || opts?.signal?.aborted) throw e
    throw new Error('failed')
  })
  if (!res.ok) {
    const detail = (await res.json().catch(() => ({}))).detail
    if (typeof detail === 'string') {
      throw new ApiError(detail, res.status, detail)
    }
    if (detail && typeof detail === 'object' && typeof (detail as any).error === 'string') {
      throw new ApiError((detail as any).error, res.status, detail)
    }
    throw new ApiError(res.status === 422 ? 'invalid' : 'failed', res.status, detail)
  }
  return res.json()
}

export async function photoUrl(id: number, isPublic: boolean): Promise<string> {
  if (DEMO) return mockPhoto(id)
  if (isPublic) return `${BASE}/public/photos/${id}`
  const res = await fetch(`${BASE}/staff/photos/${id}`, { headers: { Authorization: `Bearer ${token}` } })
  if (!res.ok) throw new Error('failed')
  return URL.createObjectURL(await res.blob())
}

export async function authorizedPhotoUrl(path: string): Promise<string> {
  if (DEMO) return ''
  const res = await fetch(`${BASE}${path}`, { headers: { ...(token && { Authorization: `Bearer ${token}` }) } })
  if (!res.ok) throw new Error('failed')
  return URL.createObjectURL(await res.blob())
}
