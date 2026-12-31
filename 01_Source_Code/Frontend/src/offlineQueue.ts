/**
 * Extension 5: Offline citizen complaint draft store backed by IndexedDB
 * (with clean in-memory fallback for environments without IndexedDB such as jsdom tests).
 *
 * Security rule: NEVER stores OTP tokens, passwords, or staff auth tokens.
 * Drafts are NEVER considered officially registered until the server confirms submission.
 */
export type DraftState = 'saved_draft' | 'pending_submission' | 'submitted' | 'failed'

export interface OfflineDraft {
  id: string
  idempotencyKey: string
  title: string
  description: string
  language: 'en' | 'hi' | 'mr'
  category: string
  subcategory: string
  area: string
  street: string
  landmark: string
  ward: string
  address: string
  clarificationAnswer: string
  latitude?: number
  longitude?: number
  gpsAccuracy?: number
  gpsCapturedAt?: string
  state: DraftState
  serverRef?: string
  lastError?: string
  updatedAt: string
}

const DB_NAME = 'hf_offline_drafts_v1'
const STORE_NAME = 'drafts'
const memFallback = new Map<string, OfflineDraft>()

export function generateIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `idemp_${crypto.randomUUID().replace(/-/g, '')}`
  }
  const rand = Math.random().toString(36).slice(2) + Date.now().toString(36)
  return `idemp_${rand.padEnd(24, '0').slice(0, 32)}`
}

function hasIndexedDb(): boolean {
  return typeof indexedDB !== 'undefined' && indexedDB !== null
}

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1)
    req.onupgradeneeded = () => {
      const db = req.result
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME, { keyPath: 'id' })
      }
    }
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}

export async function listDrafts(): Promise<OfflineDraft[]> {
  if (!hasIndexedDb()) {
    return Array.from(memFallback.values()).sort((a, b) => b.updatedAt.localeCompare(a.updatedAt))
  }
  try {
    const db = await openDb()
    return await new Promise<OfflineDraft[]>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readonly')
      const req = tx.objectStore(STORE_NAME).getAll()
      req.onsuccess = () => {
        const items = (req.result as OfflineDraft[]) || []
        items.sort((a, b) => b.updatedAt.localeCompare(a.updatedAt))
        resolve(items)
      }
      req.onerror = () => reject(req.error)
      tx.oncomplete = () => db.close()
    })
  } catch {
    return Array.from(memFallback.values()).sort((a, b) => b.updatedAt.localeCompare(a.updatedAt))
  }
}

export async function saveDraft(draft: Omit<OfflineDraft, 'updatedAt'>): Promise<OfflineDraft> {
  // Strictly strip any accidental sensitive fields — only permitted citizen draft fields persisted.
  const clean: OfflineDraft = {
    id: draft.id,
    idempotencyKey: draft.idempotencyKey || generateIdempotencyKey(),
    title: draft.title,
    description: draft.description,
    language: draft.language,
    category: draft.category,
    subcategory: draft.subcategory,
    area: draft.area,
    street: draft.street,
    landmark: draft.landmark,
    ward: draft.ward,
    address: draft.address,
    clarificationAnswer: draft.clarificationAnswer,
    latitude: draft.latitude,
    longitude: draft.longitude,
    gpsAccuracy: draft.gpsAccuracy,
    gpsCapturedAt: draft.gpsCapturedAt,
    state: draft.state,
    serverRef: draft.serverRef,
    lastError: draft.lastError,
    updatedAt: new Date().toISOString(),
  }
  if (!hasIndexedDb()) {
    memFallback.set(clean.id, clean)
    return clean
  }
  try {
    const db = await openDb()
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readwrite')
      tx.objectStore(STORE_NAME).put(clean)
      tx.oncomplete = () => { db.close(); resolve() }
      tx.onerror = () => { db.close(); reject(tx.error) }
    })
    return clean
  } catch {
    memFallback.set(clean.id, clean)
    return clean
  }
}

export async function deleteDraft(id: string): Promise<void> {
  memFallback.delete(id)
  if (!hasIndexedDb()) return
  try {
    const db = await openDb()
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readwrite')
      tx.objectStore(STORE_NAME).delete(id)
      tx.oncomplete = () => { db.close(); resolve() }
      tx.onerror = () => { db.close(); reject(tx.error) }
    })
  } catch {
    // Graceful no-op fallback
  }
}

export function clearMemoryDraftsForTest(): void {
  memFallback.clear()
}
