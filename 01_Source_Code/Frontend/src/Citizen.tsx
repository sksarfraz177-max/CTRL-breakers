/* eslint-disable @typescript-eslint/no-explicit-any */
import { useCallback, useEffect, useRef, useState } from 'react'
import { AlertTriangle, Calendar, Check, CheckCircle2, Clock, MapPin, Mic, RotateCcw, ShieldCheck, Sparkles, Square } from 'lucide-react'
import { api, DEMO } from './api'
import { DonutChart } from './Charts'
import { useT } from './i18n'
import { deleteDraft, generateIdempotencyKey, listDrafts, saveDraft, type OfflineDraft } from './offlineQueue'
import { Badge, CopyButton, EmptyState, Err, Field, Photo, SectionErrorBoundary, Skeleton, useAction, useLoad } from './ui'

import { HotspotPanel } from './HotspotMap'

const SILENCE_AUTO_STOP_MS = 3500
const SERVER_SILENCE_MS = 3800
const NO_SPEECH_TIMEOUT_MS = 12000
const MAX_RECORDING_MS = 90000
const AUTO_ANALYZE_DEBOUNCE_MS = 550
const MIN_ANALYZE_LENGTH = 10
const PREFERRED_AUDIO_MIMES = [
  'audio/webm;codecs=opus',
  'audio/webm',
  'audio/ogg;codecs=opus',
  'audio/mp4',
]

function normSpeechKey(s: string): string {
  return s.toLowerCase().replace(/[^\p{L}\p{N}\u0900-\u097F]+/gu, ' ').trim()
}

function mergeSpeechSegments(segments: string[]): string {
  const out: string[] = []
  for (const raw of segments) {
    const clean = raw.trim().replace(/\s+/g, ' ')
    if (!clean) continue
    const key = normSpeechKey(clean)
    if (!key) continue
    const prev = out[out.length - 1]
    if (prev) {
      const prevKey = normSpeechKey(prev)
      if (key === prevKey) continue
      // Handle Android Chrome cumulative SpeechRecognition results where each result extends the prior one.
      if (key.startsWith(`${prevKey} `)) {
        out[out.length - 1] = clean
        continue
      }
      if (prevKey.startsWith(`${key} `)) continue
    }
    out.push(clean)
  }
  const joined = out.join(' ').trim()
  if (!joined) return ''
  // Collapse only runaway 3+ consecutive identical words (preserves 2-word reduplication like 'बार बार' or 'पुन्हा पुन्हा').
  return joined.replace(/(?<![\p{L}\p{N}\u0900-\u097F'])([\p{L}\p{N}\u0900-\u097F']+)(?:[\s,;]+\1){2,}(?![\p{L}\p{N}\u0900-\u097F'])/giu, '$1')
}

function pickRecorderMime(): string | undefined {
  if (typeof MediaRecorder === 'undefined' || typeof MediaRecorder.isTypeSupported !== 'function') return undefined
  return PREFERRED_AUDIO_MIMES.find(m => {
    try { return MediaRecorder.isTypeSupported(m) } catch { return false }
  })
}

const UNSUPPORTED_SCRIPT_RE = /[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\u0600-\u06ff\u0400-\u04ff\u0590-\u05ff\u0e00-\u0e7f\u0980-\u0d7f]/

type VoiceMeta = {
  detectedLanguage: string | null
  probability: number | null
  script: string
  uncertain: boolean
  unsupportedLanguage?: boolean
  needsRepeat?: boolean
  engine: string
  model?: string
}

function Voice({ onText, onManualType }: { onText: (s: string, meta?: VoiceMeta) => void; onManualType?: () => void }) {
  const { t, lang } = useT()
  const [status, setStatus] = useState<'idle' | 'starting' | 'listening' | 'processing'>('idle')
  const [interimText, setInterimText] = useState('')
  const [voiceErrorKey, setVoiceErrorKey] = useState<string | null>(null)
  const [noSpeech, setNoSpeech] = useState(false)
  const [unclearSpeech, setUnclearSpeech] = useState(false)
  const [unsupportedLang, setUnsupportedLang] = useState(false)
  const [unsupported, setUnsupported] = useState(false)
  const [usingFallback, setUsingFallback] = useState(false)
  const [hasTried, setHasTried] = useState(false)
  const [sttMeta, setSttMeta] = useState<VoiceMeta | null>(null)

  const sessionIdRef = useRef(0)
  const manualStopRef = useRef(false)
  const serverFailedRef = useRef(false)
  const srRef = useRef<any>(null)
  const mediaRecRef = useRef<MediaRecorder | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const audioCtxRef = useRef<AudioContext | null>(null)
  const silenceTimerRef = useRef<number | null>(null)
  const noSpeechTimerRef = useRef<number | null>(null)
  const maxTimerRef = useRef<number | null>(null)
  const vadTimerRef = useRef<number | null>(null)
  const emittedFinalRef = useRef(false)
  const latestTranscriptRef = useRef('')

  const { data: meta } = useLoad('/meta')

  const clearTimers = useCallback(() => {
    for (const ref of [silenceTimerRef, noSpeechTimerRef, maxTimerRef, vadTimerRef]) {
      if (ref.current !== null) {
        window.clearTimeout(ref.current)
        ref.current = null
      }
    }
  }, [])

  const releaseMedia = useCallback(() => {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach(track => {
        try { track.stop() } catch { /* ignore */ }
      })
      streamRef.current = null
    }
    if (audioCtxRef.current) {
      try { void audioCtxRef.current.close() } catch { /* ignore */ }
      audioCtxRef.current = null
    }
  }, [])

  const stop = useCallback((abort = false) => {
    manualStopRef.current = true
    clearTimers()
    const sr = srRef.current
    if (sr) {
      srRef.current = null
      try {
        if (abort && typeof sr.abort === 'function') sr.abort()
        else if (typeof sr.stop === 'function') sr.stop()
      } catch { /* ignore */ }
      setStatus('idle')
      return
    }
    const rec = mediaRecRef.current
    if (rec && rec.state !== 'inactive') {
      try {
        if (abort) {
          sessionIdRef.current += 1
          rec.ondataavailable = null
          rec.onstop = null
          rec.stop()
          mediaRecRef.current = null
          releaseMedia()
          setStatus('idle')
        } else {
          setStatus('processing')
          rec.stop()
        }
      } catch {
        mediaRecRef.current = null
        releaseMedia()
        setStatus('idle')
      }
      return
    }
    // Cancel pending getUserMedia / startup cleanly.
    sessionIdRef.current += 1
    mediaRecRef.current = null
    releaseMedia()
    setStatus('idle')
  }, [clearTimers, releaseMedia])

  useEffect(() => {
    return () => {
      stop(true)
    }
  }, [stop])

  const mapMediaError = (err: unknown): string => {
    const name = String((err as { name?: string } | null)?.name || '')
    if (name === 'NotAllowedError' || name === 'PermissionDeniedError' || name === 'SecurityError') return 'voicePermDenied'
    if (name === 'NotFoundError' || name === 'DevicesNotFoundError') return 'voiceNoMicDevice'
    return 'noMic'
  }

  const mapSpeechError = (code: string): string => {
    if (code === 'not-allowed' || code === 'service-not-allowed') return 'voicePermDenied'
    if (code === 'audio-capture') return 'voiceNoMicDevice'
    if (code === 'network') return 'voiceNetworkError'
    return 'noMic'
  }

  const start = async () => {
    if (status === 'starting' || status === 'listening' || status === 'processing') return
    const sid = ++sessionIdRef.current
    manualStopRef.current = false
    emittedFinalRef.current = false
    latestTranscriptRef.current = ''
    setVoiceErrorKey(null)
    setNoSpeech(false)
    setUnclearSpeech(false)
    setUnsupportedLang(false)
    setUnsupported(false)
    setSttMeta(null)
    setUsingFallback(false)
    setHasTried(true)
    setStatus('starting')

    const useServer = Boolean(meta?.server_stt) && !serverFailedRef.current
    try {
      if (useServer) {
        if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
          serverFailedRef.current = true
          setUnsupported(true)
          setStatus('idle')
          return
        }
        const speechConstraints: MediaStreamConstraints = {
          audio: {
            channelCount: { ideal: 1 },
            sampleRate: { ideal: 16000 },
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
        }
        let stream: MediaStream
        try {
          stream = await navigator.mediaDevices.getUserMedia(speechConstraints)
        } catch (constraintErr) {
          const cname = String((constraintErr as { name?: string } | null)?.name || '')
          if (cname === 'OverconstrainedError' || cname === 'TypeError') {
            stream = await navigator.mediaDevices.getUserMedia({ audio: true })
          } else {
            throw constraintErr
          }
        }
        if (sid !== sessionIdRef.current) {
          stream.getTracks().forEach(track => { try { track.stop() } catch { /* ignore */ } })
          return
        }
        streamRef.current = stream
        const chosenMime = pickRecorderMime()
        let rec: MediaRecorder
        try {
          rec = chosenMime
            ? new MediaRecorder(stream, { mimeType: chosenMime, audioBitsPerSecond: 128000 })
            : new MediaRecorder(stream)
        } catch {
          rec = new MediaRecorder(stream)
        }
        mediaRecRef.current = rec
        const chunks: Blob[] = []
        let spoke = false
        let lastVoiceAt = Date.now()
        let vadActive = false

        rec.ondataavailable = e => {
          if (e.data && e.data.size > 0) chunks.push(e.data)
        }
        rec.onerror = () => {
          if (sid !== sessionIdRef.current) return
          clearTimers()
          mediaRecRef.current = null
          releaseMedia()
          setVoiceErrorKey('noMic')
          setStatus('idle')
        }
        rec.onstop = async () => {
          clearTimers()
          mediaRecRef.current = null
          releaseMedia()
          if (sid !== sessionIdRef.current) return
          if (!chunks.length) {
            setNoSpeech(true)
            setStatus('idle')
            return
          }
          setStatus('processing')
          const rawMime = rec.mimeType || chosenMime || chunks[0]?.type || 'audio/webm'
          const blob = new Blob(chunks, { type: rawMime })
          if (blob.size < 100) {
            setNoSpeech(true)
            setStatus('idle')
            return
          }
          const f = new FormData()
          const baseMime = rawMime.split(';', 1)[0].trim().toLowerCase() || 'audio/webm'
          const ext = baseMime.includes('ogg') ? 'ogg' : baseMime.includes('mp4') ? 'mp4' : baseMime.includes('wav') ? 'wav' : 'webm'
          f.append('audio', blob, `voice.${ext}`)
          try {
            const res = await api('POST', '/ai/transcribe', f)
            if (sid !== sessionIdRef.current) return
            const text = String(res?.text || '').trim()
            const needsRepeat = Boolean(res?.needs_repeat)
            const isUnsupportedLang = Boolean(res?.unsupported_language)
            const metaOut: VoiceMeta = {
              detectedLanguage: typeof res?.detected_language === 'string' ? res.detected_language : null,
              probability: typeof res?.language_probability === 'number' ? res.language_probability : null,
              script: typeof res?.script === 'string' ? res.script : 'unknown',
              uncertain: Boolean(res?.uncertain),
              unsupportedLanguage: isUnsupportedLang,
              needsRepeat,
              engine: typeof res?.engine === 'string' ? res.engine : 'faster-whisper',
              model: typeof res?.model === 'string' ? res.model : undefined,
            }
            if (isUnsupportedLang) {
              setSttMeta(metaOut)
              setUnsupportedLang(true)
            } else if (text && !res?.no_speech) {
              setSttMeta(metaOut)
              if (needsRepeat && text.replace(/[^\p{L}\p{N}]+/gu, '').length < 2) {
                setUnclearSpeech(true)
              } else {
                onText(text, metaOut)
              }
            } else {
              if (needsRepeat) setUnclearSpeech(true)
              else setNoSpeech(true)
            }
          } catch {
            if (sid === sessionIdRef.current) {
              // Do not permanently lock out server STT on a single transient failure; Retry can try again.
              setVoiceErrorKey('noMic')
            }
          } finally {
            if (sid === sessionIdRef.current) setStatus('idle')
          }
        }

        // Adaptive noise-floor RMS voice-activity detection with gentle high-pass filtering on the VAD branch only.
        const AudioCtx = (window as any).AudioContext || (window as any).webkitAudioContext
        if (AudioCtx) {
          try {
            const ctx: AudioContext = new AudioCtx()
            if (ctx.state === 'suspended' && typeof ctx.resume === 'function') {
              void ctx.resume().catch(() => { /* ignore */ })
            }
            audioCtxRef.current = ctx
            const src = ctx.createMediaStreamSource(stream)
            const analyser = ctx.createAnalyser()
            analyser.fftSize = 1024
            if (typeof ctx.createBiquadFilter === 'function') {
              const highPass = ctx.createBiquadFilter()
              highPass.type = 'highpass'
              highPass.frequency.value = 80
              src.connect(highPass)
              highPass.connect(analyser)
            } else {
              src.connect(analyser)
            }
            const buf = new Uint8Array(analyser.fftSize)
            let noiseFloor = 0.008
            let activeFrames = 0
            const pollVad = () => {
              if (sid !== sessionIdRef.current || !mediaRecRef.current || mediaRecRef.current.state === 'inactive') return
              if (ctx.state === 'running') {
                vadActive = true
                analyser.getByteTimeDomainData(buf)
                let sum = 0
                for (let i = 0; i < buf.length; i++) {
                  const v = (buf[i] - 128) / 128
                  sum += v * v
                }
                const rms = Math.sqrt(sum / buf.length)
                // Slowly track ambient noise floor without letting immediate speech inflate it.
                if (rms < noiseFloor * 1.8) {
                  noiseFloor = Math.min(0.06, Math.max(0.004, noiseFloor * 0.85 + rms * 0.15))
                }
                const speechThreshold = Math.max(0.012, Math.min(0.08, noiseFloor * 2.4))
                if (rms > speechThreshold) {
                  activeFrames += 1
                  lastVoiceAt = Date.now()
                  if (activeFrames >= 2) spoke = true
                } else {
                  activeFrames = 0
                  if (spoke && Date.now() - lastVoiceAt >= SERVER_SILENCE_MS) {
                    stop(false)
                    return
                  }
                }
              }
              vadTimerRef.current = window.setTimeout(pollVad, 180)
            }
            vadTimerRef.current = window.setTimeout(pollVad, 250)
          } catch { /* fallback to manual stop + max timer */ }
        }

        noSpeechTimerRef.current = window.setTimeout(() => {
          if (sid === sessionIdRef.current && vadActive && !spoke) {
            // Submit rather than aborting so very quiet speech still reaches server VAD/STT.
            stop(false)
          }
        }, NO_SPEECH_TIMEOUT_MS)

        maxTimerRef.current = window.setTimeout(() => {
          if (sid === sessionIdRef.current) stop(false)
        }, MAX_RECORDING_MS)

        try {
          rec.start(250)
        } catch {
          rec.start()
        }
        setStatus('listening')
      } else {
        const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition
        if (!SR) {
          setUnsupported(true)
          setStatus('idle')
          return
        }
        setUsingFallback(true)
        const rec = new SR()
        srRef.current = rec
        // Browser Web Speech API requires a single BCP-47 tag and has no auto multilingual mode.
        const activeBrowserLang = lang === 'hi' || lang === 'mr' ? lang : 'en'
        rec.lang = `${activeBrowserLang}-IN`
        rec.continuous = true
        rec.interimResults = true
        rec.maxAlternatives = 1

        const scheduleSilenceStop = () => {
          if (silenceTimerRef.current !== null) window.clearTimeout(silenceTimerRef.current)
          silenceTimerRef.current = window.setTimeout(() => {
            if (sid === sessionIdRef.current && srRef.current === rec) {
              try { rec.stop() } catch { /* ignore */ }
            }
          }, SILENCE_AUTO_STOP_MS)
        }

        noSpeechTimerRef.current = window.setTimeout(() => {
          if (sid === sessionIdRef.current && srRef.current === rec) {
            setNoSpeech(true)
            stop(true)
          }
        }, NO_SPEECH_TIMEOUT_MS)

        maxTimerRef.current = window.setTimeout(() => {
          if (sid === sessionIdRef.current && srRef.current === rec) {
            stop(false)
          }
        }, MAX_RECORDING_MS)

        rec.onresult = (e: any) => {
          if (sid !== sessionIdRef.current) return
          if (noSpeechTimerRef.current !== null) {
            window.clearTimeout(noSpeechTimerRef.current)
            noSpeechTimerRef.current = null
          }
          const results = Array.from(e.results as any[])
          const finals: string[] = []
          const interims: string[] = []
          for (const r of results) {
            const txt = String(r?.[0]?.transcript || '').trim()
            if (!txt) continue
            if (r.isFinal) finals.push(txt)
            else interims.push(txt)
          }
          const live = mergeSpeechSegments([...finals, ...interims])
          latestTranscriptRef.current = live
          setInterimText(live)
          // Wait for silence timeout instead of cutting off mid-complaint on the first final phrase.
          scheduleSilenceStop()
        }

        rec.onerror = (e: any) => {
          if (sid !== sessionIdRef.current) return
          clearTimers()
          srRef.current = null
          setInterimText('')
          const code = String(e?.error || '')
          if (code === 'aborted' && manualStopRef.current) {
            setStatus('idle')
            return
          }
          if (code === 'no-speech') {
            setNoSpeech(true)
            setStatus('idle')
            return
          }
          setVoiceErrorKey(mapSpeechError(code))
          setStatus('idle')
        }

        rec.onend = () => {
          if (sid !== sessionIdRef.current) return
          clearTimers()
          srRef.current = null
          if (!emittedFinalRef.current && latestTranscriptRef.current) {
            emittedFinalRef.current = true
            const rawSpoken = latestTranscriptRef.current
            if (UNSUPPORTED_SCRIPT_RE.test(rawSpoken)) {
              setUnsupportedLang(true)
            } else {
              onText(rawSpoken)
              setSttMeta({
                detectedLanguage: null,
                probability: null,
                script: 'unknown',
                uncertain: true,
                engine: 'browser-speech',
              })
            }
          }
          setInterimText('')
          setStatus('idle')
        }

        rec.start()
        setStatus('listening')
      }
    } catch (err) {
      if (sid === sessionIdRef.current) {
        clearTimers()
        srRef.current = null
        mediaRecRef.current = null
        releaseMedia()
        setVoiceErrorKey(mapMediaError(err))
        setStatus('idle')
      }
    }
  }

  const isListening = status === 'listening'
  const isBusy = status === 'starting' || status === 'processing'
  const hasVoiceError = Boolean(voiceErrorKey || unsupported || unsupportedLang)
  const micState: 'ready' | 'listening' | 'processing' | 'error' = hasVoiceError
    ? 'error'
    : isListening
      ? 'listening'
      : isBusy
        ? 'processing'
        : 'ready'

  return (
    <div className={`voice voice-card voice-card-${micState}`}>
      <div className="voice-state-row">
        <span className={`voice-state voice-state-${micState}`} role="status" aria-live="polite">
          {t(`voiceState_${micState}`)}
        </span>
      </div>
      <button
        type="button"
        className={`mic ${isListening ? 'on' : ''}`}
        disabled={isBusy}
        aria-pressed={isListening}
        aria-label={isListening ? t('stop') : t('speak')}
        onClick={() => { if (isListening || status === 'starting') stop(false); else void start() }}
      >
        {isListening ? <Square size={26} /> : <Mic size={30} />}
      </button>
      {isListening && <div className="wave">{Array.from({ length: 14 }, (_, i) => <i key={i} style={{ animationDelay: `${i * 0.07}s` }} />)}</div>}
      <p>
        {status === 'listening' ? t('voiceListening')
          : status === 'processing' ? t('voiceProcessing')
            : t('speak')}
      </p>
      {status === 'idle' && !sttMeta && !voiceErrorKey && !unsupported && !noSpeech && !unclearSpeech && !unsupportedLang && (
        <small className="muted" style={{ display: 'block', marginTop: 2 }}>{t('voiceAutoHint')}</small>
      )}
      {isListening && interimText && <p className="note teal" aria-live="polite" style={{ marginTop: 4 }}>{interimText}</p>}
      {usingFallback && !unsupported && !voiceErrorKey && (
        <p className="note" style={{ marginTop: 4 }}>{t('voiceFallbackNote')}</p>
      )}
      {unsupportedLang && (
        <p className="note warn" role="status" aria-live="polite" style={{ marginTop: 6 }}>{t('voiceUnsupportedLang')}</p>
      )}
      {unsupported && <p className="note warn">{t('voiceUnsupported')}</p>}
      {unclearSpeech && !unsupportedLang && !voiceErrorKey && <p className="note warn" role="status">{t('voiceRepeat')}</p>}
      {noSpeech && !unclearSpeech && !unsupportedLang && !voiceErrorKey && <p className="note warn" role="status">{t('voiceNoSpeech')}</p>}
      {voiceErrorKey && <p className="error">{t(voiceErrorKey)}</p>}
      {status === 'idle' && (hasTried || hasVoiceError || noSpeech || unclearSpeech) && (
        <div className="voice-actions">
          {!unsupported && (
            <button type="button" className="btn sm" onClick={() => void start()}>
              <RotateCcw size={14} /> {t('voiceRetry')}
            </button>
          )}
          {onManualType && (
            <button type="button" className="btn sm" onClick={onManualType}>
              {t('voiceTypeManually')}
            </button>
          )}
        </div>
      )}
    </div>
  )
}

type GpsData = {
  latitude: number
  longitude: number
  gps_accuracy: number
  gps_captured_at: string
}

type GpsState = 'not_captured' | 'requesting' | 'captured' | 'denied' | 'timeout' | 'unavailable' | 'low_accuracy'

const DEFAULT_MAX_GPS_ACCURACY_M = 100

function isValidGpsCoord(lat: unknown, lng: unknown): boolean {
  return (
    typeof lat === 'number' && Number.isFinite(lat) && lat >= -90 && lat <= 90 &&
    typeof lng === 'number' && Number.isFinite(lng) && lng >= -180 && lng <= 180
  )
}

function GpsCapture({
  gps,
  state,
  measuredAccuracy,
  maxAccuracy,
  onCapture,
  onStateChange,
}: {
  gps: GpsData | null
  state: GpsState
  measuredAccuracy: number | null
  maxAccuracy: number
  onCapture: (data: GpsData | null) => void
  onStateChange: (next: GpsState, accuracy?: number | null) => void
}) {
  const { t, when } = useT()

  const requestLocation = () => {
    if (typeof navigator === 'undefined' || !navigator.geolocation || typeof navigator.geolocation.getCurrentPosition !== 'function') {
      onCapture(null)
      onStateChange('unavailable', null)
      return
    }
    onStateChange('requesting', null)
    navigator.geolocation.getCurrentPosition(
      pos => {
        const coords = pos?.coords
        const lat = coords?.latitude
        const lng = coords?.longitude
        const acc = coords?.accuracy
        if (!isValidGpsCoord(lat, lng) || typeof acc !== 'number' || !Number.isFinite(acc) || acc <= 0) {
          onCapture(null)
          onStateChange('unavailable', null)
          return
        }
        if (acc > maxAccuracy) {
          onCapture(null)
          onStateChange('low_accuracy', Math.round(acc))
          return
        }
        const tsMs = typeof pos?.timestamp === 'number' && Number.isFinite(pos.timestamp) && pos.timestamp > 0
          ? pos.timestamp
          : Date.now()
        onCapture({
          latitude: lat,
          longitude: lng,
          gps_accuracy: Number(acc.toFixed(2)),
          gps_captured_at: new Date(tsMs).toISOString(),
        })
        onStateChange('captured', Number(acc.toFixed(2)))
      },
      err => {
        onCapture(null)
        const code = Number((err as { code?: number } | null)?.code)
        if (code === 1) onStateChange('denied', null)
        else if (code === 3) onStateChange('timeout', null)
        else onStateChange('unavailable', null)
      },
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 },
    )
  }

  const badgeTone = state === 'captured' ? 'good' : state === 'requesting' ? 'wait' : state === 'not_captured' ? 'neutral' : 'bad'

  return (
    <div className={`card subcard gps-card gps-card-${state}`} role="region" aria-label={t('gps.title')}>
      <div className="row between" style={{ gap: 8, flexWrap: 'wrap', marginBottom: 8 }}>
        <b className="row" style={{ gap: 6, justifyContent: 'flex-start' }}>
          <MapPin size={16} className="ico-accent" />
          <span>{t('gps.title')} <span aria-hidden="true" style={{ color: 'var(--danger-ink, #b91c1c)' }}>*</span></span>
        </b>
        <span className={`badge ${badgeTone}`} role="status" aria-live="polite">
          {t(`gps.state.${state}`)}
        </span>
      </div>

      {state === 'not_captured' && <p className="muted" style={{ margin: '0 0 8px', fontSize: 13 }}>{t('gps.requiredHint')}</p>}
      {state === 'requesting' && <p className="note teal" style={{ margin: '0 0 8px' }}>{t('gps.requestingHint')}</p>}
      {state === 'denied' && <p className="error" role="alert" style={{ margin: '0 0 8px' }}>{t('gps.deniedReason')}</p>}
      {state === 'timeout' && <p className="error" role="alert" style={{ margin: '0 0 8px' }}>{t('gps.timeoutReason')}</p>}
      {state === 'unavailable' && <p className="error" role="alert" style={{ margin: '0 0 8px' }}>{t('gps.unavailableReason')}</p>}
      {state === 'low_accuracy' && (
        <p className="error" role="alert" style={{ margin: '0 0 8px' }}>
          {t('gps.lowAccuracyReason')
            .replace('{acc}', String(measuredAccuracy ?? '—'))
            .replace('{max}', String(maxAccuracy))}
        </p>
      )}

      {state === 'captured' && gps && (
        <div className="gps-details" style={{ marginBottom: 8 }}>
          <dl>
            <dt>{t('gps.latitude')}</dt><dd className="mono">{gps.latitude.toFixed(6)}</dd>
            <dt>{t('gps.longitude')}</dt><dd className="mono">{gps.longitude.toFixed(6)}</dd>
            <dt>{t('gps.accuracy')}</dt><dd className="tabular">±{Math.round(gps.gps_accuracy)} m</dd>
            <dt>{t('gps.capturedAt')}</dt><dd>{when(gps.gps_captured_at)}</dd>
          </dl>
          <small className="muted" style={{ display: 'block', marginTop: 4 }}>{t('gps.deviceReportedNote')}</small>
        </div>
      )}

      <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
        <button
          type="button"
          className={`btn sm ${state === 'captured' ? 'accent' : 'primary'}`}
          disabled={state === 'requesting'}
          onClick={requestLocation}
        >
          {state === 'captured' || state === 'denied' || state === 'timeout' || state === 'unavailable' || state === 'low_accuracy'
            ? <><RotateCcw size={14} /> {state === 'captured' ? t('gps.recapture') : t('gps.retry')}</>
            : <><MapPin size={14} /> {state === 'requesting' ? t('gps.state.requesting') : t('gps.capture')}</>}
        </button>
      </div>
    </div>
  )
}

function Otp({ onToken, purpose = 'submit', resetKey = 0 }: { onToken: (token: string) => void; purpose?: 'submit' | 'track' | 'feedback' | 'reopen'; resetKey?: number }) {
  const { t } = useT()
  const [phone, setPhone] = useState('')
  const [code, setCode] = useState('')
  const [sent, setSent] = useState<any>(null)
  const [done, setDone] = useState(false)
  const [prevResetKey, setPrevResetKey] = useState(resetKey)
  if (resetKey !== prevResetKey) {
    setPrevResetKey(resetKey)
    setCode('')
    setSent(null)
    setDone(false)
  }
  const { run, error, busy } = useAction()
  return (
    <div className="card subcard">
      <div className="row">
        <Field label={t('mobile')}><input inputMode="numeric" maxLength={10} placeholder="9876543210" value={phone} onChange={e => { setPhone(e.target.value.replace(/\D/g, '')); setSent(null); setDone(false); onToken('') }} /></Field>
        <button type="button" className="btn" disabled={busy || phone.length !== 10} onClick={() => run(async () => setSent(await api('POST', '/otp/send', { phone })))}>{t('sendOtp')}</button>
      </div>
      {sent?.dev_code && !done && <p className="note warn">{t('devOtp')} <b className="mono">{sent.dev_code}</b></p>}
      {sent && !done && <div className="row">
        <Field label={t('otp')}><input inputMode="numeric" maxLength={6} placeholder="000000" value={code} onChange={e => setCode(e.target.value)} /></Field>
        <button type="button" className="btn accent" aria-label="✓" disabled={busy || code.length !== 6} onClick={() => run(async () => { onToken((await api('POST', '/otp/verify', { phone, code, purpose })).otp_token); setDone(true) })}><Check size={16} /></button>
      </div>}
      {done && <p className="ok row" style={{ justifyContent: 'flex-start', gap: 6 }}><CheckCircle2 size={15} className="ico-accent" /> <span>{phone}</span></p>}
      <Err code={error} />
    </div>
  )
}

export function Register({ onOpenAuth }: { onOpenAuth?: (mode: 'login' | 'register') => void } = {}) {
  const { t, lang } = useT()
  const [citizenToken, setCitizenToken] = useState<string>(() => {
    try { return sessionStorage.getItem('citizen_token') || '' } catch { return '' }
  })
  const [citizenProfile, setCitizenProfile] = useState<{ citizen_code: string; login_id?: string | null; display_name?: string | null } | null>(null)
  const [authChecking, setAuthChecking] = useState<boolean>(() => Boolean(citizenToken))
  const [sessionExpired, setSessionExpired] = useState(false)

  useEffect(() => {
    if (!citizenToken) return
    let active = true
    api<{ citizen_code: string; login_id?: string | null; display_name?: string | null }>(
      'GET',
      '/citizen/me',
      undefined,
      { authToken: citizenToken },
    )
      .then((me) => {
        if (!active) return
        setCitizenProfile(me)
        setSessionExpired(false)
      })
      .catch((e) => {
        if (!active) return
        const st = (e as { status?: number })?.status
        if (st === 401 || st === 403 || (e as Error)?.message === 'login_required') {
          try { sessionStorage.removeItem('citizen_token') } catch { /* ignore */ }
          setCitizenToken('')
          setCitizenProfile(null)
          setSessionExpired(true)
        }
      })
      .finally(() => {
        if (active) setAuthChecking(false)
      })
    return () => { active = false }
  }, [citizenToken])

  const [text, setText] = useState('')
  const [detectedVoiceLang, setDetectedVoiceLang] = useState<'en' | 'hi' | 'mr' | null>(null)
  const [area, setArea] = useState('')
  const [street, setStreet] = useState('')
  const [landmark, setLandmark] = useState('')
  const [ward, setWard] = useState('')
  const [address, setAddress] = useState('')
  const [title, setTitle] = useState('')
  const [titleEdited, setTitleEdited] = useState(false)
  const [category, setCategory] = useState('')
  const [subcategory, setSubcategory] = useState('')
  const [catEdited, setCatEdited] = useState(false)
  const [clarifyAnswer, setClarifyAnswer] = useState('')
  const [askedQuestions, setAskedQuestions] = useState<string[]>([])
  const [convTurns, setConvTurns] = useState<Array<{ role: 'citizen' | 'assistant'; text: string }>>([])
  const [ai, setAi] = useState<any>(null)
  const [aiStale, setAiStale] = useState(false)
  const [analyzing, setAnalyzing] = useState(false)
  const [aiError, setAiError] = useState('')
  const [sure, setSure] = useState(false)
  const [gps, setGps] = useState<GpsData | null>(null)
  const [gpsState, setGpsState] = useState<GpsState>('not_captured')
  const [gpsMeasuredAcc, setGpsMeasuredAcc] = useState<number | null>(null)
  const [file, setFile] = useState<File | null>(null)
  const [photoStatus, setPhotoStatus] = useState<'idle' | 'uploading' | 'done' | 'failed'>('idle')
  const [photoError, setPhotoError] = useState('')
  const [token, setToken] = useState('')
  const [otpReset, setOtpReset] = useState(0)
  const [made, setMade] = useState<any>(null)
  const { data: meta } = useLoad('/meta')
  const maxGpsAccuracy = typeof meta?.max_gps_accuracy_m === 'number' ? meta.max_gps_accuracy_m : DEFAULT_MAX_GPS_ACCURACY_M
  const { run, error, busy } = useAction()
  const problemInputRef = useRef<HTMLTextAreaElement | null>(null)
  const autoLocRef = useRef<{ area?: boolean; street?: boolean; landmark?: boolean; ward?: boolean; address?: boolean }>({})
  const debounceTimerRef = useRef<number | null>(null)
  const abortCtrlRef = useRef<AbortController | null>(null)
  const reqIdRef = useRef(0)
  const [online, setOnline] = useState(() => (typeof navigator === 'undefined' ? true : navigator.onLine))
  const [drafts, setDrafts] = useState<OfflineDraft[]>([])
  const [activeDraftId, setActiveDraftId] = useState<string>('')
  const [idempKey, setIdempKey] = useState<string>(() => generateIdempotencyKey())
  const [draftNotice, setDraftNotice] = useState('')
  const [customValues, setCustomValues] = useState<Record<string, any>>({})

  useEffect(() => {
    const triggerSyncNotice = () => {
      void listDrafts().then(items => {
        setDrafts(items)
        if (items.some(d => d.state === 'pending_submission' || d.state === 'failed')) {
          setDraftNotice(t('offline.reconnectReady'))
        }
      })
    }
    const onOnline = () => {
      setOnline(true)
      triggerSyncNotice()
    }
    const onOffline = () => setOnline(false)
    const onSwMessage = (ev: MessageEvent) => {
      if (ev.data && ev.data.type === 'SYNC_RETRY_PENDING') {
        triggerSyncNotice()
      }
    }
    window.addEventListener('online', onOnline)
    window.addEventListener('offline', onOffline)
    if (typeof navigator !== 'undefined' && navigator.serviceWorker) {
      navigator.serviceWorker.addEventListener('message', onSwMessage)
    }
    void listDrafts().then(setDrafts)
    return () => {
      window.removeEventListener('online', onOnline)
      window.removeEventListener('offline', onOffline)
      if (typeof navigator !== 'undefined' && navigator.serviceWorker) {
        navigator.serviceWorker.removeEventListener('message', onSwMessage)
      }
    }
  }, [t])

  const persistCurrentDraft = async (state: OfflineDraft['state'], errMsg?: string) => {
    const id = activeDraftId || `draft_${Date.now()}`
    const saved = await saveDraft({
      id,
      idempotencyKey: idempKey,
      title,
      description: text,
      language: detectedVoiceLangRef.current || lang,
      category,
      subcategory,
      area,
      street,
      landmark,
      ward,
      address,
      clarificationAnswer: clarifyAnswer,
      latitude: gps?.latitude,
      longitude: gps?.longitude,
      gpsAccuracy: gps?.gps_accuracy,
      gpsCapturedAt: gps?.gps_captured_at,
      state,
      lastError: errMsg,
    })
    setActiveDraftId(saved.id)
    setDrafts(await listDrafts())
    setDraftNotice(state === 'pending_submission' ? t('offline.pendingSaved') : t('offline.draftSaved'))
    if (state === 'pending_submission' && typeof navigator !== 'undefined' && 'serviceWorker' in navigator) {
      try {
        const reg = await navigator.serviceWorker.ready
        if (reg && 'sync' in reg && typeof (reg as unknown as { sync?: { register: (t: string) => Promise<void> } }).sync?.register === 'function') {
          await (reg as unknown as { sync: { register: (t: string) => Promise<void> } }).sync.register('lok-offline-retry')
        }
      } catch {
        // Background Sync is optional; manual foreground retry remains available.
      }
    }
  }

  const resumeDraft = (d: OfflineDraft) => {
    setActiveDraftId(d.id)
    setIdempKey(d.idempotencyKey)
    setTitle(d.title)
    setTitleEdited(Boolean(d.title))
    setText(d.description)
    setCategory(d.category)
    setSubcategory(d.subcategory)
    setCatEdited(Boolean(d.category))
    setArea(d.area)
    setStreet(d.street)
    setLandmark(d.landmark)
    setWard(d.ward)
    setAddress(d.address)
    setClarifyAnswer(d.clarificationAnswer)
    if (
      isValidGpsCoord(d.latitude, d.longitude) &&
      typeof d.gpsAccuracy === 'number' &&
      d.gpsAccuracy > 0 &&
      d.gpsAccuracy <= maxGpsAccuracy &&
      d.gpsCapturedAt
    ) {
      setGps({
        latitude: d.latitude!,
        longitude: d.longitude!,
        gps_accuracy: d.gpsAccuracy,
        gps_captured_at: d.gpsCapturedAt,
      })
      setGpsState('captured')
      setGpsMeasuredAcc(d.gpsAccuracy)
    }
    setDraftNotice(t('offline.draftResumed'))
  }

  const removeDraft = async (id: string) => {
    await deleteDraft(id)
    if (activeDraftId === id) {
      setActiveDraftId('')
      setIdempKey(generateIdempotencyKey())
    }
    setDrafts(await listDrafts())
  }
  const lastDoneSigRef = useRef('')
  const inFlightSigRef = useRef('')

  // Live refs prevent stale closures during debounced / voice-triggered analysis.
  const textRef = useRef(text)
  const locRef = useRef({ area, street, landmark, ward, address })
  const gpsRef = useRef<GpsData | null>(gps)
  const langRef = useRef(lang)
  const detectedVoiceLangRef = useRef<'en' | 'hi' | 'mr' | null>(detectedVoiceLang)
  const clarifyRef = useRef(clarifyAnswer)
  const askedQuestionsRef = useRef<string[]>(askedQuestions)
  const titleRef = useRef(title)
  const titleEditedRef = useRef(titleEdited)
  const catEditedRef = useRef(catEdited)
  useEffect(() => {
    textRef.current = text
    locRef.current = { area, street, landmark, ward, address }
    gpsRef.current = gps
    langRef.current = lang
    detectedVoiceLangRef.current = detectedVoiceLang
    clarifyRef.current = clarifyAnswer
    askedQuestionsRef.current = askedQuestions
    titleRef.current = title
    titleEditedRef.current = titleEdited
    catEditedRef.current = catEdited
  }, [text, area, street, landmark, ward, address, gps, lang, detectedVoiceLang, clarifyAnswer, askedQuestions, title, titleEdited, catEdited])

  const clearDebounce = useCallback(() => {
    if (debounceTimerRef.current !== null) {
      window.clearTimeout(debounceTimerRef.current)
      debounceTimerRef.current = null
    }
  }, [])

  const cancelInFlightAnalysis = useCallback(() => {
    reqIdRef.current += 1
    inFlightSigRef.current = ''
    if (abortCtrlRef.current) {
      abortCtrlRef.current.abort()
      abortCtrlRef.current = null
    }
    setAnalyzing(false)
  }, [])

  useEffect(() => {
    return () => {
      clearDebounce()
      reqIdRef.current += 1
      if (abortCtrlRef.current) {
        abortCtrlRef.current.abort()
        abortCtrlRef.current = null
      }
    }
  }, [clearDebounce])

  const clearAutoFilledLoc = () => {
    const next = { ...locRef.current }
    if (autoLocRef.current.area) { setArea(''); next.area = ''; delete autoLocRef.current.area }
    if (autoLocRef.current.street) { setStreet(''); next.street = ''; delete autoLocRef.current.street }
    if (autoLocRef.current.landmark) { setLandmark(''); next.landmark = ''; delete autoLocRef.current.landmark }
    if (autoLocRef.current.ward) { setWard(''); next.ward = ''; delete autoLocRef.current.ward }
    if (autoLocRef.current.address) { setAddress(''); next.address = ''; delete autoLocRef.current.address }
    locRef.current = next
    return next
  }

  const markLocChange = (field: 'area' | 'street' | 'landmark' | 'ward' | 'address', setter: (v: string) => void) => (v: string) => {
    delete autoLocRef.current[field]
    setter(v)
    locRef.current = { ...locRef.current, [field]: v }
    if (ai) { setAiStale(true); setSure(false) }
  }
  const hasLocation = [area, street, landmark, ward, address].some(v => v.trim().length >= 2)

  const runUnderstanding = useCallback(async (opts?: {
    auto?: boolean
    includeAnswer?: boolean
    overrideCat?: string
    overrideSub?: string
    overrideText?: string
    overrideLang?: 'en' | 'hi' | 'mr' | null
    overrideClarify?: string
    overrideAsked?: string[]
    overrideLoc?: { area: string; street: string; landmark: string; ward: string; address: string }
  }) => {
    const curText = opts?.overrideText ?? textRef.current
    if (curText.trim().length < MIN_ANALYZE_LENGTH) {
      cancelInFlightAnalysis()
      setAi(null)
      setAiStale(false)
      setAiError('')
      lastDoneSigRef.current = ''
      return
    }
    const curLoc = opts?.overrideLoc ?? locRef.current
    const curLang = opts?.overrideLang !== undefined
      ? (opts.overrideLang || langRef.current)
      : (detectedVoiceLangRef.current || langRef.current)
    const curClarify = opts?.overrideClarify !== undefined ? opts.overrideClarify : (opts?.includeAnswer ? clarifyRef.current : '')
    const curAsked = opts?.overrideAsked ?? askedQuestionsRef.current
    const hasExplicitOverride = Boolean(opts?.overrideCat || opts?.overrideSub)
    const sig = JSON.stringify({
      text: curText.trim(),
      lang: curLang,
      area: curLoc.area.trim(),
      street: curLoc.street.trim(),
      landmark: curLoc.landmark.trim(),
      ward: curLoc.ward.trim(),
      address: curLoc.address.trim(),
      clarify: curClarify.trim(),
      asked: curAsked,
      overrideCat: opts?.overrideCat || '',
      overrideSub: opts?.overrideSub || '',
    })

    if (opts?.auto && (sig === lastDoneSigRef.current || sig === inFlightSigRef.current)) return

    clearDebounce()
    if (abortCtrlRef.current) abortCtrlRef.current.abort()
    const controller = new AbortController()
    abortCtrlRef.current = controller
    const reqId = ++reqIdRef.current
    inFlightSigRef.current = sig
    setAnalyzing(true)
    setAiError('')

    try {
      if (DEMO) {
        const r = await api('POST', '/ai/analyze', { text: curText, area: curLoc.area, language: curLang }, { signal: controller.signal })
        if (reqId !== reqIdRef.current || controller.signal.aborted) return
        lastDoneSigRef.current = sig
        setAi(r); setAiStale(false)
        if (!titleEditedRef.current || !titleRef.current.trim()) setTitle(r.title)
        if (hasExplicitOverride || !catEditedRef.current) {
          setCategory(r.category); setSubcategory(r.subcategory)
        }
        setSure(false)
        return
      }
      const r = await api('POST', '/ai/understand', {
        text: curText,
        language: curLang,
        area: curLoc.area,
        street: curLoc.street,
        landmark: curLoc.landmark,
        ward: curLoc.ward,
        address: curLoc.address,
        latitude: gpsRef.current?.latitude,
        longitude: gpsRef.current?.longitude,
        clarification_answer: curClarify,
        asked_questions: curAsked,
        category: opts?.overrideCat || undefined,
        subcategory: opts?.overrideSub || undefined,
      }, { signal: controller.signal })
      if (reqId !== reqIdRef.current || controller.signal.aborted) return
      lastDoneSigRef.current = sig
      setAi(r)
      setAiStale(false)
      if (!titleEditedRef.current || !titleRef.current.trim()) setTitle(r.summary || curText.slice(0, 80))
      if (hasExplicitOverride || !catEditedRef.current) {
        setCategory(r.category)
        setSubcategory(r.subcategory)
      }
      // Auto-fill ONLY empty location fields; never overwrite citizen-entered values.
      const latestLoc = locRef.current
      if (!latestLoc.area.trim() && r.area) { setArea(r.area); autoLocRef.current.area = true }
      if (!latestLoc.street.trim() && r.street) { setStreet(r.street); autoLocRef.current.street = true }
      if (!latestLoc.landmark.trim() && r.landmark) { setLandmark(r.landmark); autoLocRef.current.landmark = true }
      if (!latestLoc.ward.trim() && r.ward) { setWard(r.ward); autoLocRef.current.ward = true }
      if (!latestLoc.address.trim() && r.exact_address) { setAddress(r.exact_address); autoLocRef.current.address = true }
      setSure(false)
    } catch (e) {
      if (reqId !== reqIdRef.current || controller.signal.aborted || (e as Error)?.name === 'AbortError') return
      setAiError((e as Error)?.message || 'failed')
    } finally {
      if (reqId === reqIdRef.current) {
        inFlightSigRef.current = ''
        abortCtrlRef.current = null
        setAnalyzing(false)
      }
    }
  }, [cancelInFlightAnalysis, clearDebounce])

  const scheduleAutoAnalyze = useCallback((nextText: string, nextLoc?: { area: string; street: string; landmark: string; ward: string; address: string }) => {
    clearDebounce()
    cancelInFlightAnalysis()
    setAiError('')
    if (nextText.trim().length < MIN_ANALYZE_LENGTH) {
      lastDoneSigRef.current = ''
      return
    }
    debounceTimerRef.current = window.setTimeout(() => {
      debounceTimerRef.current = null
      void runUnderstanding({
        auto: true,
        includeAnswer: Boolean(clarifyRef.current.trim()),
        overrideText: nextText,
        overrideLoc: nextLoc,
      })
    }, AUTO_ANALYZE_DEBOUNCE_MS)
  }, [cancelInFlightAnalysis, clearDebounce, runUnderstanding])

  const handleTextChange = (nextText: string) => {
    setText(nextText)
    textRef.current = nextText
    const clearedLoc = clearAutoFilledLoc()
    if (!nextText.trim()) {
      setDetectedVoiceLang(null)
      setAskedQuestions([])
      setConvTurns([])
      setCatEdited(false)
      catEditedRef.current = false
    }
    setAi(null)
    setAiStale(false)
    scheduleAutoAnalyze(nextText, clearedLoc)
  }

  const handleVoiceText = (spoken: string, voiceMeta?: VoiceMeta) => {
    const detected = voiceMeta?.detectedLanguage
    let activeVoiceLang: 'en' | 'hi' | 'mr' | undefined
    if (detected === 'en' || detected === 'hi' || detected === 'mr') {
      activeVoiceLang = detected
      setDetectedVoiceLang(detected)
    } else {
      // Never leak a previous recording's language onto a new recording.
      setDetectedVoiceLang(null)
    }
    const existing = textRef.current.trim()
    const incoming = spoken.trim()
    const existingKey = normSpeechKey(existing)
    const incomingKey = normSpeechKey(incoming)
    const nextText = !existing
      ? incoming
      : (!incoming || (incomingKey && (existingKey === incomingKey || existingKey.endsWith(` ${incomingKey}`))))
        ? existing
        : `${existing} ${incoming}`.trim()
    setText(nextText)
    textRef.current = nextText
    const clearedLoc = clearAutoFilledLoc()
    setAi(null)
    setAiStale(false)
    clearDebounce()
    if (nextText.trim().length >= MIN_ANALYZE_LENGTH) {
      void runUnderstanding({
        auto: true,
        includeAnswer: Boolean(clarifyRef.current.trim()),
        overrideText: nextText,
        overrideLang: activeVoiceLang || null,
        overrideLoc: clearedLoc,
      })
    } else {
      cancelInFlightAnalysis()
      lastDoneSigRef.current = ''
    }
  }

  const analyze = () => {
    clearDebounce()
    void runUnderstanding({ includeAnswer: Boolean(clarifyAnswer.trim()) })
  }

  const uploadPhoto = async (target: any, selected: File) => {
    setPhotoStatus('uploading')
    setPhotoError('')
    try {
      const f = new FormData()
      f.append('tracking_code', target.tracking_code)
      f.append('photo', selected)
      await api('POST', `/complaints/${target.ref}/photo`, f)
      setPhotoStatus('done')
    } catch (e) {
      setPhotoStatus('failed')
      setPhotoError((e as Error).message || 'failed')
    }
  }

  const submit = () => run(async () => {
    if (!gps || gpsState !== 'captured') {
      throw new Error('gps_required')
    }
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      await persistCurrentDraft('pending_submission', 'offline')
      return
    }
    let r: any
    try {
      r = await api('POST', '/complaints/', {
        title,
        description: text,
        language: detectedVoiceLangRef.current || ai?.language || lang,
        category,
        subcategory: subcategory || undefined,
        area,
        street,
        landmark,
        ward,
        address,
        clarification_answer: clarifyAnswer.trim() || undefined,
        latitude: gps.latitude,
        longitude: gps.longitude,
        gps_accuracy: gps.gps_accuracy,
        gps_captured_at: gps.gps_captured_at,
        otp_token: token,
        idempotency_key: idempKey,
        custom_fields: Object.keys(customValues).length > 0 ? customValues : undefined,
      }, { authToken: citizenToken })
    } catch (e) {
      const msg = (e as Error).message || 'failed'
      const status = (e as { status?: number })?.status
      if (status === 401 && msg === 'login_required') {
        try { sessionStorage.removeItem('citizen_token') } catch { /* ignore */ }
        setCitizenToken('')
        setCitizenProfile(null)
        setSessionExpired(true)
        throw e
      }
      if (msg === 'failed') {
        await persistCurrentDraft('pending_submission', 'network_error')
      }
      // Single-use submit tokens may be consumed on failure; reset OTP UI so user can request a new one.
      setToken('')
      setOtpReset(k => k + 1)
      throw e
    }
    if (activeDraftId) {
      await saveDraft({
        id: activeDraftId,
        idempotencyKey: idempKey,
        title,
        description: text,
        language: detectedVoiceLangRef.current || lang,
        category,
        subcategory,
        area,
        street,
        landmark,
        ward,
        address,
        clarificationAnswer: clarifyAnswer,
        latitude: gps.latitude,
        longitude: gps.longitude,
        gpsAccuracy: gps.gps_accuracy,
        gpsCapturedAt: gps.gps_captured_at,
        state: 'submitted',
        serverRef: r.ref,
      })
      setDrafts(await listDrafts())
    }
    setMade(r)
    if (file && r.tracking_code) {
      await uploadPhoto(r, file)
    }
  })

  if (made) return (
    <main className="page narrow">
      <section className="card center">
        <div className="hero-eyebrow"><CheckCircle2 size={15} /> {t('success')}</div>
        <h2>{made.idempotent_replay ? t('offline.replayTitle') : t('success')}</h2>
        <div className="code-box">
          <small className="muted">{t('complaintId')}</small>
          <p className="big">{made.ref}</p>
          <div style={{ marginTop: 8 }}><CopyButton value={made.ref} /></div>
        </div>
        {made.tracking_code ? (
          <>
            <div className="code-box">
              <small className="muted">{t('trackingCode')}</small>
              <p className="big">{made.tracking_code}</p>
              <div style={{ marginTop: 8 }}><CopyButton value={made.tracking_code} /></div>
            </div>
            <p className="muted" style={{ marginTop: 12 }}>{t('keepCode')}</p>
          </>
        ) : (
          <p className="note teal" role="status" style={{ marginTop: 12 }}>{t('offline.replayNotice')}</p>
        )}
        {made.common_grievance && (
          <p className="note teal" role="status" style={{ marginTop: 12 }}>
            <b>{t('cv.citizenLinked')}:</b> <span className="mono">{made.common_grievance.group_code}</span>{' '}
            ({t(`cv.status.${made.common_grievance.group_status}`)}) — {t('cv.citizenIndependentNote')}
          </p>
        )}
        {photoStatus === 'done' && <p className="ok">{t('photoUploaded')}</p>}
        {photoStatus === 'uploading' && <p className="note teal">{t('uploadingPhoto')}</p>}
        {photoStatus === 'failed' && (
          <div className="card subcard" style={{ textAlign: 'left', marginTop: 14 }}>
            <p className="note warn" style={{ marginTop: 0 }}>{t('photoRetryHint')}</p>
            <Err code={photoError} />
            <Field label={t('photoOptional')}>
              <input type="file" accept="image/*" capture="environment" onChange={e => setFile(e.target.files?.[0] ?? null)} />
            </Field>
            <button type="button" className="btn primary" disabled={!file} onClick={() => { if (file) void uploadPhoto(made, file) }}>
              {t('retryPhotoUpload')}
            </button>
          </div>
        )}
        <Err code={error} />
      </section>
    </main>
  )

  const catSubs: string[] = meta?.categories?.[category]?.subcategories ?? []
  const displaySub = subcategory || ai?.subcategory || 'general'
  const stepIdx = sure && !aiStale ? 3 : ai ? 2 : 1
  const confPct = Math.round((ai?.confidence ?? 0) * 100)

  const openAuth = (mode: 'login' | 'register') => {
    if (onOpenAuth) {
      onOpenAuth(mode)
      return
    }
    try { location.hash = '/citizen' } catch { /* ignore */ }
  }

  if (authChecking) {
    return (
      <main className="page narrow">
        <Skeleton />
      </main>
    )
  }

  if (!citizenToken) {
    return (
      <main className="page narrow">
        <section className="card center" role="region" aria-label={t('ca.gateTitle')}>
          <div className="hero-eyebrow"><ShieldCheck size={15} /> {t('ca.gateTitle')}</div>
          <h2>{t('ca.gateTitle')}</h2>
          <p className="muted" style={{ maxWidth: 460, margin: '8px auto 18px' }}>{t('ca.gateDesc')}</p>
          {sessionExpired && <p className="note warn" role="alert" style={{ marginBottom: 14 }}>{t('ca.sessionExpired')}</p>}
          <div className="row center" style={{ gap: 10, flexWrap: 'wrap' }}>
            <button type="button" className="btn primary big-btn" onClick={() => openAuth('login')}>
              {t('ca.signInBtn')}
            </button>
            <button type="button" className="btn accent big-btn" onClick={() => openAuth('register')}>
              {t('ca.createAccountBtn')}
            </button>
          </div>
          <p className="muted" style={{ marginTop: 14, fontSize: 13 }}>{t('ca.gatePrivacyNote')}</p>
        </section>
      </main>
    )
  }

  return (
    <main className="page narrow">
      <div className="page-head">
        <div>
          <h2>{t('register')}</h2>
          <div className="row" style={{ gap: 6, flexWrap: 'wrap', marginTop: 4 }}>
            <span className="badge good"><Sparkles size={12} style={{ verticalAlign: '-2px', marginRight: 4 }} />{t('nic.badge')}</span>
            {citizenProfile && (
              <span className="badge info nodot">
                {t('ca.signedInAs')}: <b>{citizenProfile.display_name || citizenProfile.login_id || citizenProfile.citizen_code}</b>
              </span>
            )}
          </div>
        </div>
        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
          <span className={`badge ${online ? 'good' : 'bad'}`}>{online ? t('offline.online') : t('offline.offline')}</span>
          {drafts.filter(d => d.state === 'pending_submission' || d.state === 'failed').length > 0 && (
            <span className="badge wait">{t('offline.pendingSync')}: {drafts.filter(d => d.state === 'pending_submission' || d.state === 'failed').length}</span>
          )}
        </div>
      </div>
      {!online && <p className="note warn" role="status">{t('offline.banner')}</p>}
      {online && drafts.some(d => d.state === 'pending_submission' || d.state === 'failed') && (
        <div className="note teal row between" role="status" aria-live="polite" style={{ flexWrap: 'wrap', gap: 8 }}>
          <span>{t('offline.reconnectBanner')}</span>
          <button
            type="button"
            className="btn sm primary"
            onClick={() => {
              const pending = drafts.find(d => d.state === 'pending_submission' || d.state === 'failed')
              if (pending) resumeDraft(pending)
            }}
          >
            {t('offline.retry')}
          </button>
        </div>
      )}
      {draftNotice && <p className="note teal" role="status">{draftNotice}</p>}
      {drafts.length > 0 && (
        <section className="card subcard">
          <small className="muted" style={{ display: 'block', marginBottom: 6, fontWeight: 600 }}>{t('offline.draftsTitle')} ({drafts.length})</small>
          <div className="stack" style={{ gap: 6 }}>
            {drafts.map(d => (
              <div className="row between" key={d.id} style={{ flexWrap: 'wrap', gap: 6 }}>
                <span>
                  <span className={`badge ${d.state === 'submitted' ? 'good' : d.state === 'pending_submission' ? 'wait' : d.state === 'failed' ? 'bad' : 'neutral'}`}>{t(`offline.st.${d.state}`)}</span>{' '}
                  <b>{(d.title || d.description || '—').slice(0, 40)}</b>
                  {d.serverRef && <> · <span className="mono">{d.serverRef}</span></>}
                </span>
                <span className="row" style={{ gap: 6 }}>
                  {d.state !== 'submitted' && (
                    <button type="button" className="btn sm" onClick={() => resumeDraft(d)}>
                      {d.state === 'pending_submission' || d.state === 'failed' ? t('offline.retry') : t('offline.resume')}
                    </button>
                  )}
                  <button type="button" className="btn sm danger" onClick={() => void removeDraft(d.id)}>{t('offline.delete')}</button>
                </span>
              </div>
            ))}
          </div>
          <small className="muted" style={{ display: 'block', marginTop: 6 }}>{t('offline.notRegisteredNote')}</small>
        </section>
      )}

      <div className="stepper" aria-label="Progress">
        <div className={`stepper-item ${stepIdx === 1 ? 'active' : 'done'}`}><span>1</span>{t('stepDescribe')}</div>
        <div className={`stepper-item ${stepIdx === 2 ? 'active' : stepIdx > 2 ? 'done' : ''}`}><span>2</span>{t('stepReview')}</div>
        <div className={`stepper-item ${stepIdx === 3 ? 'active' : ''}`}><span>3</span>{t('stepVerify')}</div>
      </div>

      <section className="card">
        <Voice onText={handleVoiceText} onManualType={() => problemInputRef.current?.focus()} />
        <Field label={t('problem')}><textarea ref={problemInputRef} rows={5} value={text} onChange={e => handleTextChange(e.target.value)} /></Field>
        {text.trim().length > 0 && (
          <div className="row between" style={{ marginTop: -6, marginBottom: 8, gap: 8, flexWrap: 'wrap' }}>
            <small className="muted">{t('voiceReviewHint')}</small>
            <button type="button" className="btn sm" onClick={() => handleTextChange('')}>{t('voiceClearTranscript')}</button>
          </div>
        )}
        <div className="grid two">
          <Field label={t('area')}><input value={area} onChange={e => markLocChange('area', setArea)(e.target.value)} /></Field>
          <Field label={t('ward')}><input value={ward} onChange={e => markLocChange('ward', setWard)(e.target.value)} /></Field>
        </div>
        <div className="grid two">
          <Field label={t('street')}><input value={street} onChange={e => markLocChange('street', setStreet)(e.target.value)} /></Field>
          <Field label={t('landmark')}><input value={landmark} onChange={e => markLocChange('landmark', setLandmark)(e.target.value)} /></Field>
        </div>
        <div className="row" style={{ alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
          <button className="btn primary" disabled={busy || analyzing || text.trim().length < MIN_ANALYZE_LENGTH} onClick={analyze}><Sparkles size={16} /> {t('analyze')}</button>
          <button type="button" className="btn" disabled={text.trim().length < 3 && title.trim().length < 3} onClick={() => void persistCurrentDraft('saved_draft')}>{t('offline.saveDraft')}</button>
          {analyzing && <span className="muted" role="status" aria-live="polite">{t('aiAnalyzing')}</span>}
        </div>
        <Err code={aiError} />
      </section>

      {ai && <section className="card">
        <div className="card-title"><Sparkles size={18} style={{ color: 'var(--accent)' }} /><h3>{t('reviewUnderstanding')}</h3></div>
        {aiStale && <div className="row between note warn">
          <span>{t('previewStale')}</span>
          <button type="button" className="btn sm" disabled={busy} onClick={() => runUnderstanding({ includeAnswer: Boolean(clarifyAnswer.trim()), overrideCat: category, overrideSub: subcategory })}>
            {t('updateUnderstanding')}
          </button>
        </div>}
        {ai.summary && !aiStale && <p className="note teal"><b>{t('summary')}:</b> {ai.summary}</p>}
        {(ai.missing_information?.includes('location') || ai.missing?.includes('area')) && !hasLocation && <p className="note warn">{t('ask_area')}</p>}
        {(ai.missing_information?.includes('details') || ai.missing?.includes('details')) && <p className="note warn">{t('ask_details')}</p>}
        {ai.multiple_issues && <p className="note warn">{t('multipleIssues')}: {(ai.detected_issues ?? []).map((d: any) => `${t(`c.${d.category}`)}/${t(`sc.${d.subcategory}`)}`).join(', ')}</p>}
        {ai.disagreements?.length > 0 && <p className="note warn">{t('disagreementNote')}</p>}
        {ai.prompt_injection_suspected && (
          <p className="note warn" role="status">
            <AlertTriangle size={14} style={{ verticalAlign: '-2px', marginRight: 6 }} />
            {t('injection.citizenNotice')}
          </p>
        )}
        {ai.human_review_required || ai.sensitive ? <p className="note danger"><AlertTriangle size={14} style={{ verticalAlign: '-2px', marginRight: 6 }} />{t('humanReviewNote')}</p> : null}
        {!aiStale && ai.duplicates?.length > 0 && <p className="note">{t('duplicates')}: {ai.duplicates.map((d: any) => d.ref).join(', ')}</p>}
        {!aiStale && ai.recurrences?.length > 0 && <p className="note warn">{t('nic.recurrences')}: {ai.recurrences.map((d: any) => d.ref).join(', ')}</p>}
        {!aiStale && ai.conflicts?.length > 0 && <p className="note warn"><AlertTriangle size={14} style={{ verticalAlign: '-2px', marginRight: 6 }} />{t('nic.conflicts')}</p>}

        {!DEMO && (ai.follow_up_question || ai.clarification_question) && (
          <div className="card subcard">
            {convTurns.length > 0 && (
              <div className="stack" style={{ gap: 6, marginBottom: 10 }}>
                {convTurns.map((turn, idx) => (
                  <p key={idx} className={turn.role === 'citizen' ? 'note' : 'note teal'} style={{ margin: 0 }}>
                    <b>{turn.role === 'citizen' ? t('nic.you') : t('nic.assistant')}:</b> {turn.text}
                  </p>
                ))}
              </div>
            )}
            <p><b>{t('clarificationQuestion')}:</b> {ai.follow_up_question || ai.clarification_question}</p>
            <Field label={t('clarificationPlaceholder')}>
              <input value={clarifyAnswer} onChange={e => setClarifyAnswer(e.target.value)} />
            </Field>
            <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="btn sm primary"
                disabled={busy || !clarifyAnswer.trim()}
                onClick={() => {
                  const reply = clarifyAnswer.trim()
                  const qKey = String(ai.follow_up_key || ai.clarification_key || '')
                  const qText = String(ai.follow_up_question || ai.clarification_question || '')
                  const nextAsked = qKey && !askedQuestionsRef.current.includes(qKey)
                    ? [...askedQuestionsRef.current, qKey]
                    : askedQuestionsRef.current
                  setAskedQuestions(nextAsked)
                  askedQuestionsRef.current = nextAsked
                  setConvTurns(prev => [
                    ...prev,
                    ...(qText ? [{ role: 'assistant' as const, text: qText }] : []),
                    { role: 'citizen' as const, text: reply },
                  ])
                  setClarifyAnswer('')
                  const combined = `${textRef.current} ${reply}`.trim()
                  setText(combined)
                  textRef.current = combined
                  void runUnderstanding({
                    overrideText: combined,
                    overrideClarify: reply,
                    overrideAsked: nextAsked,
                    overrideCat: category,
                    overrideSub: subcategory,
                  })
                }}
              >
                {t('updateUnderstanding')}
              </button>
              {!ai.clarification_required && ai.follow_up_key && (
                <button
                  type="button"
                  className="btn sm"
                  disabled={busy}
                  onClick={() => {
                    const qKey = String(ai.follow_up_key)
                    const nextAsked = askedQuestionsRef.current.includes(qKey)
                      ? askedQuestionsRef.current
                      : [...askedQuestionsRef.current, qKey]
                    setAskedQuestions(nextAsked)
                    askedQuestionsRef.current = nextAsked
                    void runUnderstanding({ overrideAsked: nextAsked, overrideCat: category, overrideSub: subcategory })
                  }}
                >
                  {t('nic.skipFollowUp')}
                </button>
              )}
            </div>
          </div>
        )}
        {!DEMO && !aiStale && ai.conversation_status === 'ready_for_review' && (
          <p className="note teal" role="status"><CheckCircle2 size={14} style={{ verticalAlign: '-2px', marginRight: 6 }} />{t('nic.ready')}</p>
        )}

        <Field label={t('title')}><input value={title} onChange={e => { setTitle(e.target.value); setTitleEdited(true) }} /></Field>
        <div className="grid two">
          <Field label={t('category')}><select value={category} onChange={e => {
            const nextCat = e.target.value
            setCatEdited(true)
            setCategory(nextCat)
            const nextSubs: string[] = meta?.categories[nextCat]?.subcategories ?? []
            setSubcategory(nextSubs.includes(subcategory) ? subcategory : (nextSubs[0] || 'general'))
          }}>
            {Object.keys(meta?.categories ?? {}).map(k => <option key={k} value={k}>{t(`c.${k}`)}</option>)}
          </select></Field>
          <Field label={t('subcategory')}><select value={displaySub} onChange={e => { setCatEdited(true); setSubcategory(e.target.value) }}>
            {Array.from(new Set([...catSubs, 'general'])).map(s => <option key={s} value={s}>{t(`sc.${s}`)}</option>)}
          </select></Field>
        </div>

        {(meta?.categories?.[category]?.custom_fields ?? []).length > 0 && (
          <div className="card subcard" style={{ marginTop: 8 }}>
            <small className="muted" style={{ fontWeight: 700, display: 'block', marginBottom: 6 }}>{t('policy.dynamicFields')}</small>
            <div className="grid two">
              {(meta?.categories?.[category]?.custom_fields ?? []).map((cf: any) => {
                if (cf.show_when && customValues[cf.show_when.field] !== cf.show_when.equals) return null
                const label = (lang === 'hi' ? cf.label_hi : lang === 'mr' ? cf.label_mr : cf.label) || cf.label
                const val = customValues[cf.key] ?? (cf.type === 'boolean' ? false : '')
                return (
                  <Field key={cf.key} label={`${label}${cf.required ? ' *' : ''}`}>
                    {cf.type === 'select' ? (
                      <select
                        required={Boolean(cf.required)}
                        value={String(val)}
                        onChange={e => setCustomValues(prev => ({ ...prev, [cf.key]: e.target.value }))}
                      >
                        <option value="">—</option>
                        {(cf.options || []).map((opt: string) => <option key={opt} value={opt}>{opt}</option>)}
                      </select>
                    ) : cf.type === 'boolean' ? (
                      <input
                        type="checkbox"
                        checked={Boolean(val)}
                        onChange={e => setCustomValues(prev => ({ ...prev, [cf.key]: e.target.checked }))}
                      />
                    ) : (
                      <input
                        type={cf.type === 'number' ? 'number' : cf.type === 'date' ? 'date' : 'text'}
                        required={Boolean(cf.required)}
                        min={cf.min}
                        max={cf.max}
                        value={String(val)}
                        onChange={e => setCustomValues(prev => ({
                          ...prev,
                          [cf.key]: cf.type === 'number' ? (e.target.value === '' ? '' : Number(e.target.value)) : e.target.value,
                        }))}
                      />
                    )}
                  </Field>
                )
              })}
            </div>
          </div>
        )}

        <div className="card subcard">
          <dl>
            <dt>{t('department')}</dt>
            <dd>
              {t(`d.${meta?.categories[category]?.department}`)}
              {ai.field_provenance?.department && (
                <span className={`badge ${ai.field_provenance.department === 'explicit' ? 'good' : ai.field_provenance.department === 'uncertain' ? 'wait' : 'neutral'}`} style={{ marginLeft: 6 }}>
                  {t(`nic.prov.${ai.field_provenance.department}`)}
                </span>
              )}
            </dd>
            <dt>{t('urgency')}</dt><dd><span className={`badge ${(ai.urgency || ai.severity || (ai.urgency_indicators?.length ? 'high' : 'medium')) === 'high' ? 'bad' : 'wait'}`}>{t(ai.urgency || ai.severity || (ai.urgency_indicators?.length ? 'high' : 'medium'))}</span></dd>
            {ai.public_impact?.length > 0 && <><dt>{t('nic.publicImpact')}</dt><dd>{ai.public_impact.map((imp: string) => t(`nic.impact.${imp}`)).join(', ')}</dd></>}
            {ai.affected_asset && <><dt>{t('affectedAsset')}</dt><dd>{t(`asset.${ai.affected_asset}`)}</dd></>}
            {ai.symptoms?.length > 0 && <><dt>{t('symptoms')}</dt><dd>{ai.symptoms.map((s: string) => t(`sym.${s}`)).join(', ')}</dd></>}
            {ai.duration && (
              <>
                <dt>{t('duration')}</dt>
                <dd>
                  {ai.duration}
                  {ai.field_provenance?.duration && <span className="badge neutral" style={{ marginLeft: 6 }}>{t(`nic.prov.${ai.field_provenance.duration}`)}</span>}
                </dd>
              </>
            )}
            <dt>{t('extractedLocationNote')}</dt><dd>{[area, street, landmark, ward].filter(Boolean).join(', ') || '—'}</dd>
          </dl>
          <div>
            <small className="muted">{t('uncalibratedConfidence')} (<span className="tabular">{confPct}%</span>)</small>
            <div className="conf-track"><i style={{ width: `${Math.min(100, Math.max(0, confPct))}%` }} /></div>
          </div>
        </div>

        <Field label={t('address')}><input value={address} onChange={e => markLocChange('address', setAddress)(e.target.value)} /></Field>
        {!DEMO && (
          <GpsCapture
            gps={gps}
            state={gpsState}
            measuredAccuracy={gpsMeasuredAcc}
            maxAccuracy={maxGpsAccuracy}
            onCapture={setGps}
            onStateChange={(next, acc) => {
              setGpsState(next)
              setGpsMeasuredAcc(acc ?? null)
            }}
          />
        )}
        {!DEMO && <Field label={t('photoOptional')}><input type="file" accept="image/*" capture="environment" onChange={e => setFile(e.target.files?.[0] ?? null)} /></Field>}
        {!hasLocation && <p className="note warn">{t('needLocation')}</p>}
        {!DEMO && (!gps || gpsState !== 'captured') && (
          <p className="note warn" role="status">{t('gps.blockedSubmit')}</p>
        )}
        <label className="check"><input type="checkbox" checked={sure} disabled={aiStale} onChange={e => setSure(e.target.checked)} /> <span>{t('confirm')}</span></label>
        {sure && !aiStale && <><Otp onToken={setToken} resetKey={otpReset} />
          <button className="btn primary big-btn" disabled={busy || !token || !hasLocation || (!DEMO && (!gps || gpsState !== 'captured')) || title.trim().length < 3} onClick={submit}>{t('submit')}</button></>}
      </section>}
      <Err code={error} />
    </main>
  )
}

export function PublicCards({ rows }: { rows: any[] }) {
  const { t, when } = useT()
  if (!rows.length) return <EmptyState message={t('empty')} />
  return <div className="grid public-grid">{rows.map(c => (
    <article className="card pub-card" key={c.ref}>
      <div className="pub-card-head">
        <span className="mono pub-card-ref">{c.ref}</span>
        <Badge status={c.status} />
      </div>
      <h3 className="pub-card-cat">{t(`sc.${c.subcategory}`)}</h3>
      <div className="pub-meta">
        <span>{t(`c.${c.category}`)}</span>
        {c.area && <span><MapPin size={13} className="ico-accent" style={{ verticalAlign: '-2px' }} /> {c.area}</span>}
      </div>
      <div className="pub-meta">
        <span><Clock size={12} style={{ verticalAlign: '-1px' }} /> {when(c.created_at)}</span>
        {c.resolved_at && <span><Calendar size={12} style={{ verticalAlign: '-1px' }} /> {when(c.resolved_at)}</span>}
      </div>
      {c.note && <p className="pub-note">{c.note}</p>}
      {c.photos?.length > 0 && <div className="photos">{c.photos.map((p: any) => <Photo key={p.id} id={p.id} isPublic caption={t(p.kind)} />)}</div>}
    </article>
  ))}</div>
}

export function PublicPage() {
  const { t } = useT()
  const [f, setF] = useState({ q: '', category: '', area: '', status: '', date_from: '', date_to: '', order: 'latest' })
  const query = new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString()
  const { data, error } = useLoad<any[]>(`/public/complaints?${query}`)
  const { data: meta } = useLoad('/meta')
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value })
  return (
    <main className="page">
      <div className="page-head"><h2>{t('public')}</h2></div>
      {data && data.length > 0 && (
        <div className="chart-grid">
          <DonutChart
            title={t('chart.statusDist')}
            data={[
              { label: t('pending'), value: data.filter(x => !['Resolved', 'In Progress'].includes(x.status)).length, color: '#d97706' },
              { label: t('inProgress'), value: data.filter(x => x.status === 'In Progress').length, color: '#2563eb' },
              { label: t('resolved'), value: data.filter(x => x.status === 'Resolved').length, color: '#0d9488' },
            ]}
          />
          <DonutChart
            title={t('chart.categoryDist')}
            data={Object.entries(
              data.reduce<Record<string, number>>((acc, x) => {
                if (x.category) acc[x.category] = (acc[x.category] ?? 0) + 1
                return acc
              }, {}),
            ).map(([k, v]) => ({ label: t(`c.${k}`), value: v }))}
          />
        </div>
      )}
      <div className="filters">
        <input placeholder={t('search')} aria-label={t('search')} value={f.q} onChange={set('q')} />
        <input placeholder={t('area')} aria-label={t('area')} value={f.area} onChange={set('area')} />
        <select aria-label={t('category')} value={f.category} onChange={set('category')}>
          <option value="">{t('category')}: {t('all')}</option>
          {Object.keys(meta?.categories ?? {}).map(k => <option key={k} value={k}>{t(`c.${k}`)}</option>)}
        </select>
        <select aria-label={t('status')} value={f.status} onChange={set('status')}>
          <option value="">{t('status')}: {t('all')}</option>
          <option value="pending">{t('pending')}</option>
          <option value="In Progress">{t('inProgress')}</option>
          <option value="Resolved">{t('resolved')}</option>
        </select>
        <label className="field"><span>{t('from')}</span><input type="date" aria-label={t('from')} value={f.date_from} onChange={set('date_from')} /></label>
        <label className="field"><span>{t('to')}</span><input type="date" aria-label={t('to')} value={f.date_to} onChange={set('date_to')} /></label>
        <select aria-label={t('latestFirst')} value={f.order} onChange={set('order')}>
          <option value="latest">{t('latestFirst')}</option><option value="oldest">{t('oldestFirst')}</option>
        </select>
      </div>
      <Err code={error} />
      {data ? <PublicCards rows={data} /> : <Skeleton />}
      {!DEMO && (
        <div style={{ marginTop: 20 }}>
          <SectionErrorBoundary fallback={<section className="card"><p className="muted" style={{ margin: 0 }}>{t('hotspot.unavailable')}</p></section>}>
            <HotspotPanel endpoint="/public/hotspots" />
          </SectionErrorBoundary>
        </div>
      )}
    </main>
  )
}
