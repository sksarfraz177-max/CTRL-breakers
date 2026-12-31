/* eslint-disable react-refresh/only-export-components, @typescript-eslint/no-explicit-any */
import { Component, useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Bot, Camera, Check, Copy, Inbox, Send } from 'lucide-react'
import { api, DEMO, photoUrl } from './api'
import { useT } from './i18n'

/** Runs an action and keeps its error code (plus optional structured API detail) for translation. */
export function useAction() {
  const [error, setError] = useState('')
  const [errorDetail, setErrorDetail] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const run = useCallback(async (fn: () => Promise<unknown>) => {
    setBusy(true)
    setError('')
    setErrorDetail(null)
    try {
      await fn()
    } catch (e) {
      setError((e as Error).message)
      setErrorDetail((e as { detail?: unknown }).detail ?? null)
    } finally {
      setBusy(false)
    }
  }, [])
  return { run, error, errorDetail, busy }
}

export function useLoad<T = any>(path: string | null) {
  const [state, setState] = useState<{ path: string | null; n: number; data: T | null; error: string }>({ path: null, n: -1, data: null, error: '' })
  const [n, setN] = useState(0)
  useEffect(() => {
    if (!path) return
    let live = true
    api<T>('GET', path)
      .then(d => { if (live) setState({ path, n, data: d, error: '' }) })
      .catch(e => { if (live) setState({ path, n, data: null, error: e.message }) })
    return () => { live = false }
  }, [path, n])
  const matched = Boolean(path) && state.path === path
  return {
    data: matched ? state.data : null,
    error: matched ? state.error : '',
    loading: Boolean(path) && !matched,
    reload: useCallback(() => setN(x => x + 1), []),
  }
}

export function Err({ code }: { code: string }) {
  const { t } = useT()
  return code ? <p className="error" role="alert">{t(`e.${code}`)}</p> : null
}

export function Skeleton() {
  const { t } = useT()
  return <div className="skeleton" aria-label={t('loading')} />
}

export function EmptyState({ message, icon }: { message: string; icon?: ReactNode }) {
  return (
    <div className="empty-state">
      {icon ?? <Inbox size={22} />}
      <span>{message}</span>
    </div>
  )
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="field"><span>{label}</span>{children}</label>
}

export function JanSetuMark({ size = 22 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" aria-hidden="true" style={{ display: 'block' }}>
      <path d="M32 6l22 9v16c0 14.2-9.2 25.1-22 28.4C19.2 56.1 10 45.2 10 31V15L32 6z" fill="currentColor" fillOpacity="0.16" stroke="currentColor" strokeWidth="3.2" />
      <path d="M15 40h34" stroke="currentColor" strokeWidth="4" strokeLinecap="round" />
      <path d="M18 40c3.6-9.2 8.2-13 14-13s10.4 3.8 14 13" fill="none" stroke="currentColor" strokeWidth="4" strokeLinecap="round" />
      <path d="M24 40v-8.5M32 40V27M40 40v-8.5" stroke="currentColor" strokeWidth="2.8" strokeLinecap="round" />
    </svg>
  )
}

export function Badge({ status }: { status: string }) {
  const { t } = useT()
  const tone = status === 'Resolved' ? 'good' : ['Disputed', 'Reopened'].includes(status) ? 'bad' : status === 'In Progress' ? 'info' : 'wait'
  return <span className={`badge ${tone}`}>{t(`s.${status}`)}</span>
}

export function Stat({ label, value, icon, tone }: { label: string; value: ReactNode; icon?: ReactNode; tone?: 'navy' | 'teal' | 'amber' | 'red' }) {
  return (
    <div className={`card stat ${tone ? `tone-${tone}` : ''}`}>
      <div className="stat-body">
        <strong className="tabular">{value}</strong>
        <span>{label}</span>
      </div>
      {icon && <div className="stat-icon">{icon}</div>}
    </div>
  )
}

export function CopyButton({ value }: { value: string }) {
  const { t } = useT()
  const [ok, setOk] = useState(false)
  const copy = () => {
    navigator.clipboard?.writeText(value).then(() => {
      setOk(true)
      setTimeout(() => setOk(false), 1600)
    }).catch(() => {})
  }
  return (
    <button type="button" className="btn sm" onClick={copy} aria-label={t('copy')}>
      {ok ? <Check size={14} /> : <Copy size={14} />}
      <span>{ok ? t('copied') : t('copy')}</span>
    </button>
  )
}

export class SectionErrorBoundary extends Component<
  { fallback: ReactNode; children: ReactNode },
  { hasError: boolean }
> {
  state = { hasError: false }
  static getDerivedStateFromError() { return { hasError: true } }
  render() {
    if (this.state.hasError) return this.props.fallback
    return this.props.children
  }
}

export function Photo({ id, caption, isPublic = false }: { id: number; caption: string; isPublic?: boolean }) {
  const { t } = useT()
  const [state, setState] = useState<{ src: string; failed: boolean; key: string }>({ src: '', failed: false, key: '' })
  const key = `${isPublic ? 'p' : 's'}:${id}`
  useEffect(() => {
    let active = true
    let url = ''
    photoUrl(id, isPublic).then(u => {
      if (!active) { if (u.startsWith('blob:')) URL.revokeObjectURL(u); return }
      url = u
      setState({ src: u, failed: false, key })
    }).catch(() => {
      if (active) setState({ src: '', failed: true, key })
    })
    return () => { active = false; if (url.startsWith('blob:')) URL.revokeObjectURL(url) }
  }, [id, isPublic, key])
  const failed = state.key === key && state.failed
  const src = state.key === key ? state.src : ''
  return (
    <figure>
      {failed || !src ? (
        <div className="photo-fallback" role="img" aria-label={t('photoUnavailable')}>
          <Camera size={18} aria-hidden="true" />
          <span>{t('photoUnavailable')}</span>
        </div>
      ) : (
        <a href={src} target="_blank" rel="noreferrer">
          <img
            src={src}
            alt={caption}
            onError={() => {
              // Single failure transition: never retry broken URLs in a loop.
              setState(prev => (prev.key === key && prev.failed ? prev : { src: '', failed: true, key }))
            }}
          />
        </a>
      )}
      <figcaption>{caption}</figcaption>
    </figure>
  )
}

export type Shot = { blob: Blob; latitude: number; longitude: number; accuracy: number; captured_at: string }

export const locate = () => new Promise<GeolocationPosition>((ok, no) =>
  navigator.geolocation ? navigator.geolocation.getCurrentPosition(ok, no, { enableHighAccuracy: true, timeout: 15000 }) : no())

export const shotForm = (s: Shot, extra: Record<string, string> = {}) => {
  const f = new FormData()
  f.append('photo', s.blob, 'photo.jpg')
  for (const k of ['latitude', 'longitude', 'accuracy', 'captured_at'] as const) f.append(k, String(s[k]))
  for (const [k, v] of Object.entries(extra)) f.append(k, v)
  return f
}

/** In-app camera. There is deliberately no file picker for officer evidence. */
export function CameraCapture({ onShot }: { onShot: (s: Shot) => Promise<unknown> }) {
  const { t } = useT()
  const video = useRef<HTMLVideoElement>(null)
  const [stream, setStream] = useState<MediaStream | null>(null)
  const [failed, setFailed] = useState(false)
  const { run, error, busy } = useAction()

  useEffect(() => {
    if (video.current) video.current.srcObject = stream
    return () => stream?.getTracks().forEach(x => x.stop())
  }, [stream])

  const open = () => navigator.mediaDevices?.getUserMedia({ video: { facingMode: 'environment' } })
    .then(s => { setStream(s); setFailed(false) }).catch(() => setFailed(true)) ?? setFailed(true)

  const send = async (canvas: HTMLCanvasElement, pos: { latitude: number; longitude: number; accuracy: number }) => {
    const blob = await new Promise<Blob>((ok, no) => canvas.toBlob(b => b ? ok(b) : no(new Error('failed')), 'image/jpeg', 0.9))
    await onShot({ blob, latitude: pos.latitude, longitude: pos.longitude, accuracy: pos.accuracy, captured_at: new Date().toISOString() })
    setStream(null)
  }

  const capture = () => run(async () => {
    const pos = await locate().catch(() => { setFailed(true); return null })
    if (!pos || !video.current) return
    const c = document.createElement('canvas')
    c.width = video.current.videoWidth
    c.height = video.current.videoHeight
    c.getContext('2d')!.drawImage(video.current, 0, 0)
    await send(c, pos.coords)
  })

  const sample = () => run(async () => {
    const c = document.createElement('canvas')
    c.width = 640
    c.height = 420
    const g = c.getContext('2d')!
    g.fillStyle = `hsl(${Math.random() * 360} 35% 60%)`
    g.fillRect(0, 0, 640, 420)
    g.fillStyle = '#fff'
    g.font = '32px sans-serif'
    g.fillText('SAMPLE DEMO PHOTO', 150, 200)
    await send(c, { latitude: 19.1383, longitude: 77.321, accuracy: 12 })
  })

  return (
    <div className="camera stack">
      {stream && <video ref={video} autoPlay playsInline muted />}
      <div className="row">
        {stream
          ? <button className="btn accent" disabled={busy} onClick={capture}><Camera size={16} /> {t('capture')}</button>
          : <button className="btn" onClick={open}><Camera size={16} /> {t('openCamera')}</button>}
        {DEMO && <button className="btn" disabled={busy} onClick={sample}>{t('demoPhoto')}</button>}
      </div>
      {failed && <p className="error">{t('noCamera')}</p>}
      <Err code={error} />
    </div>
  )
}

export function Chat({ path, extra }: { path: string; extra?: Record<string, string> }) {
  const { t, lang } = useT()
  const [q, setQ] = useState('')
  const [log, setLog] = useState<{ q: string; a: string }[]>([])
  const { run, error, busy } = useAction()
  return (
    <section className="card chat">
      <div className="chat-head">
        <span className="stat-icon"><Bot size={18} /></span>
        <div>
          <h3>{t('assistant')}</h3>
          <small>{t('aiPowered')}</small>
        </div>
      </div>
      {log.length > 0 ? (
        <div className="chat-log">
          {log.map((m, i) => (
            <div key={i} className="stack">
              <p className="me">{m.q}</p>
              <p className="bot">{m.a.replace(/(Pending Verification|Resolution Under Verification|Pending Admin Approval|Resolution Submitted|In Progress|Submitted|Verified|Assigned|Resolved|Reopened|Disputed)/g, s => t(`s.${s}`))}</p>
            </div>
          ))}
        </div>
      ) : (
        <p className="note teal" style={{ marginBottom: 14 }}>{t('askPlaceholder')}</p>
      )}
      <form onSubmit={e => {
        e.preventDefault()
        if (q.trim()) run(async () => {
          const r = await api('POST', path, { question: q, language: lang, ...extra })
          setLog(l => [...l, { q, a: r.answer }])
          setQ('')
        })
      }}>
        <input value={q} onChange={e => setQ(e.target.value)} placeholder={t('askPlaceholder')} aria-label={t('askPlaceholder')} />
        <button className="btn primary" disabled={busy} aria-label={t('send')}><Send size={16} /></button>
      </form>
      <Err code={error} />
    </section>
  )
}
