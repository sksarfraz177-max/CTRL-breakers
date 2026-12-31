import { vi } from 'vitest'

export interface RecordedCall {
  method: string
  path: string
  body: unknown
  headers: Record<string, string>
}

export type MockResult =
  | { status?: number; json: unknown }
  | ((call: RecordedCall) => { status?: number; json: unknown })

function normalizeHeaders(raw?: HeadersInit): Record<string, string> {
  if (!raw) return {}
  if (raw instanceof Headers) return Object.fromEntries(raw.entries())
  if (Array.isArray(raw)) return Object.fromEntries(raw)
  return Object.fromEntries(Object.entries(raw).map(([k, v]) => [k, String(v)]))
}

function parseBody(raw?: BodyInit | null): unknown {
  if (raw == null) return undefined
  if (typeof raw === 'string') {
    try { return JSON.parse(raw) } catch { return raw }
  }
  return raw
}

/**
 * Replaces globalThis.fetch with a strict in-memory router.
 * Any unmocked endpoint throws immediately so tests can never hit real APIs or databases.
 */
export function mockFetchRoutes(routes: Record<string, MockResult>) {
  const calls: RecordedCall[] = []
  const spy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
    const url = new URL(rawUrl, 'http://localhost')
    const path = url.pathname.replace(/^\/api/, '')
    const method = (init?.method || 'GET').toUpperCase()
    const call: RecordedCall = {
      method,
      path,
      body: parseBody(init?.body),
      headers: normalizeHeaders(init?.headers),
    }
    calls.push(call)

    const keyWithQuery = `${method} ${path}${url.search}`
    const keyPlain = `${method} ${path}`
    const handler = routes[keyWithQuery] ?? routes[keyPlain]
    if (!handler) {
      throw new Error(`Unmocked fetch call: ${keyWithQuery}`)
    }
    const res = typeof handler === 'function' ? handler(call) : handler
    const status = res.status ?? 200
    return new Response(JSON.stringify(res.json), {
      status,
      headers: { 'Content-Type': 'application/json' },
    })
  })
  return { calls, spy }
}

export const SAMPLE_META = {
  categories: {
    water: { department: 'Water Supply', subcategories: ['leakage', 'no_supply', 'contaminated'] },
    roads: { department: 'Public Works', subcategories: ['pothole', 'damaged'] },
    sanitation: { department: 'Sanitation', subcategories: ['garbage', 'drainage'] },
    electricity: { department: 'Electricity', subcategories: ['streetlight', 'outage', 'hazard'] },
    health: { department: 'Health', subcategories: ['mosquito', 'facility'] },
    other: { department: 'General Administration', subcategories: ['general'] },
  },
  server_stt: false,
  gemini: false,
}
