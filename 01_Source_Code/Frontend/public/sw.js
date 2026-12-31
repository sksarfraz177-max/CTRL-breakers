// LokSphere Service Worker — app shell & static assets ONLY.
// Strict privacy & security rule: NEVER cache API responses for staff/admin/auth/otp/complaints
// or any request carrying an Authorization header.
const CACHE_NAME = 'loksphere-shell-v3'
const APP_SHELL = ['/', '/index.html', '/manifest.webmanifest', '/icon.svg']

const NEVER_CACHE_PREFIXES = [
  '/api/staff/',
  '/api/admin/',
  '/api/auth/',
  '/api/otp/',
  '/api/complaints/',
  '/api/ai/',
  '/api/meta',
  '/api/public/',
]

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(APP_SHELL)).catch(() => {})
  )
  self.skipWaiting()
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  )
  self.clients.claim()
})

self.addEventListener('fetch', (event) => {
  const req = event.request
  if (req.method !== 'GET') return
  if (req.headers.get('Authorization')) return

  let url
  try {
    url = new URL(req.url)
  } catch {
    return
  }
  if (url.origin !== self.location.origin) return
  if (url.pathname.startsWith('/api/') || NEVER_CACHE_PREFIXES.some((p) => url.pathname.startsWith(p))) {
    return
  }

  // Navigation requests: network first with cached app-shell fallback for offline support.
  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req).catch(() => caches.match('/index.html'))
    )
    return
  }

  // Static assets: cache-first, updating cache only for verified same-origin static files.
  event.respondWith(
    caches.match(req).then((cached) => {
      if (cached) return cached
      return fetch(req).then((res) => {
        if (res && res.ok && res.type === 'basic') {
          const copy = res.clone()
          caches.open(CACHE_NAME).then((cache) => cache.put(req, copy)).catch(() => {})
        }
        return res
      })
    })
  )
})

// Background Sync notification: alerts open foreground tabs to retry pending offline drafts
// using the citizen's authenticated session & fresh OTP. The Service Worker never reads or stores
// OTP codes, auth tokens, or complaint payloads.
self.addEventListener('sync', (event) => {
  if (event.tag !== 'lok-offline-retry') return
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clients) => {
      clients.forEach((client) => client.postMessage({ type: 'SYNC_RETRY_PENDING' }))
    })
  )
})
