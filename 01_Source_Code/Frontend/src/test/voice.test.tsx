import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Register } from '../Citizen'
import { I18nProvider } from '../i18n'
import { mockFetchRoutes, SAMPLE_META } from './helpers'

class FakeSpeechRecognition {
  static instances: FakeSpeechRecognition[] = []
  lang = ''
  continuous = true
  interimResults = false
  maxAlternatives = 1
  started = false
  stopped = false
  aborted = false
  onresult: ((e: unknown) => void) | null = null
  onerror: ((e: unknown) => void) | null = null
  onend: (() => void) | null = null

  constructor() {
    FakeSpeechRecognition.instances.push(this)
  }

  start() {
    this.started = true
  }

  stop() {
    this.stopped = true
    this.onend?.()
  }

  abort() {
    this.aborted = true
    this.onend?.()
  }
}

class FakeMediaRecorder {
  static instances: FakeMediaRecorder[] = []
  state = 'inactive'
  mimeType = 'audio/webm'
  ondataavailable: ((e: { data: Blob }) => void) | null = null
  onstop: (() => void) | null = null
  onerror: (() => void) | null = null

  constructor() {
    FakeMediaRecorder.instances.push(this)
  }

  start() {
    this.state = 'recording'
  }

  stop() {
    this.state = 'inactive'
    this.ondataavailable?.({ data: new Blob([new Uint8Array(256)], { type: 'audio/webm' }) })
    this.onstop?.()
  }
}

describe('Automatic multilingual Voice Assistant', () => {
  beforeEach(() => {
    sessionStorage.setItem('citizen_token', 'test-citizen-tok')
  })
  afterEach(() => {
    sessionStorage.clear()
    FakeSpeechRecognition.instances = []
    FakeMediaRecorder.instances = []
    delete (window as unknown as Record<string, unknown>).SpeechRecognition
    delete (window as unknown as Record<string, unknown>).webkitSpeechRecognition
    delete (window as unknown as Record<string, unknown>).MediaRecorder
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  it('hides manual language dropdown and uses server_stt auto-detection with metadata & editable transcript', async () => {
    const user = userEvent.setup()
    const stopTrack = vi.fn()
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [{ stop: stopTrack }] }) },
    })
    ;(window as unknown as Record<string, unknown>).MediaRecorder = FakeMediaRecorder

    mockFetchRoutes({
      'GET /meta': { json: { ...SAMPLE_META, server_stt: true } },
      'POST /ai/transcribe': {
        json: {
          text: 'आमच्या गल्लीत खूप कचरा साचला आहे',
          detected_language: 'mr',
          language_probability: 0.89,
          script: 'devanagari',
          uncertain: false,
          engine: 'faster-whisper',
          model: 'tiny',
          no_speech: false,
        },
      },
      'POST /ai/understand': {
        json: {
          summary: 'Garbage accumulation',
          category: 'sanitation',
          subcategory: 'garbage',
          department: 'Sanitation',
          urgency: 'medium',
          confidence: 0.9,
          duplicates: [],
          recurrences: [],
        },
      },
    })

    render(<I18nProvider><Register /></I18nProvider>)
    const micBtn = await screen.findByRole('button', { name: 'Tap and speak' })
    expect(screen.queryByLabelText(/Spoken language/i)).not.toBeInTheDocument()

    await user.click(micBtn)
    await waitFor(() => expect(FakeMediaRecorder.instances).toHaveLength(1))
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))

    expect(await screen.findByDisplayValue('आमच्या गल्लीत खूप कचरा साचला आहे')).toBeInTheDocument()
    expect(screen.queryByText(/Detected language:/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Devanagari/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/89%/)).not.toBeInTheDocument()
    expect(document.querySelector('.voice-card select')).toBeNull()
    expect(stopTrack).toHaveBeenCalled()
  })

  it('passes detected spoken language to /ai/understand and asks to repeat on unclear speech', async () => {
    const user = userEvent.setup()
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [{ stop: vi.fn() }] }) },
    })
    ;(window as unknown as Record<string, unknown>).MediaRecorder = FakeMediaRecorder

    const seenUnderstandBodies: Array<Record<string, unknown>> = []
    const origFetch = globalThis.fetch
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/meta')) {
        return new Response(JSON.stringify({ ...SAMPLE_META, server_stt: true }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      if (url.endsWith('/ai/transcribe')) {
        return new Response(JSON.stringify({
          text: 'हमारे इलाके में पानी नहीं आ रहा है',
          detected_language: 'hi',
          language_probability: 0.92,
          script: 'devanagari',
          uncertain: false,
          needs_repeat: false,
          engine: 'faster-whisper',
          model: 'tiny',
          no_speech: false,
        }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      if (url.endsWith('/ai/understand')) {
        seenUnderstandBodies.push(JSON.parse(String(init?.body || '{}')))
        return new Response(JSON.stringify({
          summary: 'No water supply',
          category: 'water',
          subcategory: 'no_supply',
          department: 'Water Supply',
          urgency: 'medium',
          confidence: 0.9,
          duplicates: [],
          recurrences: [],
        }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      return origFetch(input, init)
    }))

    render(<I18nProvider><Register /></I18nProvider>)
    await user.click(await screen.findByRole('button', { name: 'Tap and speak' }))
    await waitFor(() => expect(FakeMediaRecorder.instances).toHaveLength(1))
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))

    await waitFor(() => expect(seenUnderstandBodies.length).toBeGreaterThanOrEqual(1))
    expect(seenUnderstandBodies[0].language).toBe('hi')
    // Citizen UI must NOT show detected language badge, language name, or confidence.
    expect(screen.queryByText(/Detected language:/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/92%/)).not.toBeInTheDocument()
    expect(screen.queryByText(/^Hindi$/i)).not.toBeInTheDocument()

    // Now simulate unclear speech -> citizen asked to repeat clearly.
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/ai/transcribe')) {
        return new Response(JSON.stringify({
          text: '',
          detected_language: null,
          language_probability: null,
          script: 'unknown',
          uncertain: true,
          needs_repeat: true,
          engine: 'faster-whisper',
          model: 'tiny',
          no_speech: true,
        }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      return new Response(JSON.stringify({ ...SAMPLE_META, server_stt: true }), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }))

    await user.click(screen.getByRole('button', { name: 'Tap and speak' }))
    await waitFor(() => expect(FakeMediaRecorder.instances).toHaveLength(2))
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    expect(await screen.findByText(/Your speech was unclear/i)).toBeInTheDocument()
  })

  it('does not expose language uncertainty badge or confidence percentage to citizens', async () => {
    const user = userEvent.setup()
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [{ stop: vi.fn() }] }) },
    })
    ;(window as unknown as Record<string, unknown>).MediaRecorder = FakeMediaRecorder

    mockFetchRoutes({
      'GET /meta': { json: { ...SAMPLE_META, server_stt: true } },
      'POST /ai/transcribe': {
        json: {
          text: 'रस्ता खराब है',
          detected_language: 'hi',
          language_probability: 0.44,
          script: 'devanagari',
          uncertain: true,
          engine: 'faster-whisper',
          model: 'base',
          no_speech: false,
        },
      },
    })

    render(<I18nProvider><Register /></I18nProvider>)
    await user.click(await screen.findByRole('button', { name: 'Tap and speak' }))
    await waitFor(() => expect(FakeMediaRecorder.instances).toHaveLength(1))
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))

    expect(await screen.findByDisplayValue('रस्ता खराब है')).toBeInTheDocument()
    expect(screen.queryByText(/Language detection is uncertain/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Detected language:/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/44%/)).not.toBeInTheDocument()
  })

  it('uses browser SpeechRecognition fallback silently without dropdown or premature cutoff', async () => {
    const user = userEvent.setup()
    ;(window as unknown as Record<string, unknown>).SpeechRecognition = FakeSpeechRecognition
    mockFetchRoutes({ 'GET /meta': { json: SAMPLE_META } })

    render(<I18nProvider><Register /></I18nProvider>)
    expect(screen.queryByLabelText(/Spoken language/i)).not.toBeInTheDocument()

    const micBtn = await screen.findByRole('button', { name: 'Tap and speak' })
    await user.click(micBtn)
    const rec = FakeSpeechRecognition.instances[0]
    expect(rec.lang).toBe('en-IN')
    expect(rec.continuous).toBe(true)
    expect(rec.interimResults).toBe(true)
    expect(micBtn).toHaveAttribute('aria-pressed', 'true')

    // First final phrase must NOT immediately cut off recording before manual stop / silence timeout.
    act(() => {
      rec.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'Water pipe leaking near Baner Road' } }],
      })
    })
    expect(rec.stopped).toBe(false)

    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    await waitFor(() => {
      expect(rec.stopped).toBe(true)
      expect(micBtn).toHaveAttribute('aria-pressed', 'false')
    })
    expect(screen.getByDisplayValue('Water pipe leaking near Baner Road')).toBeInTheDocument()
  })

  it('maps permission, device, network, no-speech errors honestly and aborts on unmount', async () => {
    const user = userEvent.setup()
    ;(window as unknown as Record<string, unknown>).SpeechRecognition = FakeSpeechRecognition
    mockFetchRoutes({ 'GET /meta': { json: SAMPLE_META } })

    const { unmount } = render(<I18nProvider><Register /></I18nProvider>)
    const micBtn = await screen.findByRole('button', { name: 'Tap and speak' })

    await user.click(micBtn)
    act(() => { FakeSpeechRecognition.instances[0].onerror?.({ error: 'not-allowed' }) })
    expect(await screen.findByText(/Microphone permission was denied/i)).toBeInTheDocument()

    await user.click(micBtn)
    act(() => { FakeSpeechRecognition.instances[1].onerror?.({ error: 'audio-capture' }) })
    expect(await screen.findByText(/No microphone was found/i)).toBeInTheDocument()

    await user.click(micBtn)
    act(() => { FakeSpeechRecognition.instances[2].onerror?.({ error: 'network' }) })
    expect(await screen.findByText(/needs an internet connection/i)).toBeInTheDocument()

    await user.click(micBtn)
    act(() => { FakeSpeechRecognition.instances[3].onerror?.({ error: 'no-speech' }) })
    expect(await screen.findByText(/No speech was detected/i)).toBeInTheDocument()

    await user.click(micBtn)
    const active = FakeSpeechRecognition.instances[4]
    unmount()
    expect(active.aborted).toBe(true)
  })

  it('rejects unsupported Japanese language without manual dropdown, retries with auto-detect, and handles getUserMedia denial', async () => {
    const user = userEvent.setup()
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [{ stop: vi.fn() }] }) },
    })
    ;(window as unknown as Record<string, unknown>).MediaRecorder = FakeMediaRecorder

    const seenLangParams: Array<string | null> = []
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/meta')) {
        return new Response(JSON.stringify({ ...SAMPLE_META, server_stt: true }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      if (url.endsWith('/ai/transcribe')) {
        const fd = init?.body as FormData
        seenLangParams.push(fd?.get?.('language') ? String(fd.get('language')) : null)
        if (seenLangParams.length === 1) {
          return new Response(JSON.stringify({
            text: '',
            detected_language: 'ja',
            language_probability: 0.96,
            language_source: 'auto',
            script: 'unknown',
            uncertain: true,
            unsupported_language: true,
            needs_repeat: true,
            engine: 'faster-whisper',
            model: 'base',
            no_speech: false,
          }), { status: 200, headers: { 'Content-Type': 'application/json' } })
        }
        return new Response(JSON.stringify({
          text: 'आमच्या रस्त्यावर मोठे खड्डे पडले आहेत',
          detected_language: 'mr',
          language_probability: 0.91,
          language_source: 'auto',
          script: 'devanagari',
          uncertain: false,
          unsupported_language: false,
          needs_repeat: false,
          engine: 'faster-whisper',
          model: 'base',
          no_speech: false,
        }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      return new Response(JSON.stringify({}), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }))

    render(<I18nProvider><Register /></I18nProvider>)
    await user.click(await screen.findByRole('button', { name: 'Tap and speak' }))
    await waitFor(() => expect(FakeMediaRecorder.instances).toHaveLength(1))
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))

    expect(await screen.findByText(/Only Hindi, English, and Marathi are supported/i)).toBeInTheDocument()
    // Strictly auto-detect only: no manual language selector anywhere inside voice-card.
    expect(screen.queryByLabelText(/Select language to retry/i)).not.toBeInTheDocument()
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument()

    // Retry sends NO forced language hint; auto-detect picks up Marathi cleanly.
    await user.click(screen.getByRole('button', { name: /Retry recording/i }))
    await waitFor(() => expect(FakeMediaRecorder.instances).toHaveLength(2))
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))

    await waitFor(() => expect(seenLangParams).toEqual([null, null]))
    expect(screen.getByLabelText(/Describe the problem/i)).toHaveValue('आमच्या रस्त्यावर मोठे खड्डे पडले आहेत')
    expect(screen.queryByText(/Detected language:/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/91%/)).not.toBeInTheDocument()

    // Simulate getUserMedia microphone permission denial.
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: { getUserMedia: vi.fn().mockRejectedValue(Object.assign(new Error('denied'), { name: 'NotAllowedError' })) },
    })
    await user.click(screen.getByRole('button', { name: /Retry recording/i }))
    expect(await screen.findByText(/Microphone permission was denied/i)).toBeInTheDocument()
  })

  it('shows warning when browser does not support SpeechRecognition', async () => {
    const user = userEvent.setup()
    mockFetchRoutes({ 'GET /meta': { json: SAMPLE_META } })

    render(<I18nProvider><Register /></I18nProvider>)
    await user.click(await screen.findByRole('button', { name: 'Tap and speak' }))
    expect(await screen.findByText(/Voice input is not supported/i)).toBeInTheDocument()
    expect(screen.getByText('Error')).toBeInTheDocument()
  })

  it('shows explicit Ready, Listening, Processing, and Error microphone states with manual typing and clear controls', async () => {
    const user = userEvent.setup()
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [{ stop: vi.fn() }] }) },
    })
    ;(window as unknown as Record<string, unknown>).MediaRecorder = FakeMediaRecorder

    let resolveTranscribe!: (r: Response) => void
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/meta')) {
        return new Response(JSON.stringify({ ...SAMPLE_META, server_stt: true }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      if (url.endsWith('/ai/transcribe')) {
        return new Promise<Response>(res => { resolveTranscribe = res })
      }
      return new Response(JSON.stringify({ summary: 'Water leak', category: 'water', subcategory: 'leakage', department: 'Water Supply', urgency: 'medium', confidence: 0.85, duplicates: [], recurrences: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }))

    render(<I18nProvider><Register /></I18nProvider>)
    // Ready state initially
    expect(await screen.findByText('Ready')).toBeInTheDocument()

    // Listening state while recording
    await user.click(screen.getByRole('button', { name: 'Tap and speak' }))
    expect(await screen.findByText('Listening')).toBeInTheDocument()

    // Processing state while transcribing
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    expect(await screen.findByText('Processing')).toBeInTheDocument()

    // Resolve transcription -> back to Ready with editable transcript & Clear text control
    act(() => {
      resolveTranscribe(new Response(JSON.stringify({
        text: 'Water pipe leaking near Baner Road',
        detected_language: 'en',
        language_probability: 0.94,
        script: 'latin',
        uncertain: false,
        needs_repeat: false,
        engine: 'faster-whisper',
        model: 'base',
        no_speech: false,
      }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    })
    expect(await screen.findByDisplayValue('Water pipe leaking near Baner Road')).toBeInTheDocument()
    expect(screen.getByText('Ready')).toBeInTheDocument()
    expect(screen.getByText(/Review or edit the text below/i)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Clear text' }))
    expect(screen.getByLabelText(/Describe the problem/i)).toHaveValue('')

    // Error state + manual text-entry focus button on mic permission denial
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: { getUserMedia: vi.fn().mockRejectedValue(Object.assign(new Error('denied'), { name: 'NotAllowedError' })) },
    })
    await user.click(screen.getByRole('button', { name: /Retry recording/i }))
    expect(await screen.findByText('Error')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Type complaint manually' }))
    expect(screen.getByLabelText(/Describe the problem/i)).toHaveFocus()
  })

  it('deduplicates cumulative SpeechRecognition segments and runaway repeated words', async () => {
    const user = userEvent.setup()
    ;(window as unknown as Record<string, unknown>).SpeechRecognition = FakeSpeechRecognition
    mockFetchRoutes({ 'GET /meta': { json: SAMPLE_META } })

    render(<I18nProvider><Register /></I18nProvider>)
    await user.click(await screen.findByRole('button', { name: 'Tap and speak' }))
    const rec = FakeSpeechRecognition.instances[0]
    act(() => {
      rec.onresult?.({
        resultIndex: 0,
        results: [
          { isFinal: true, 0: { transcript: 'Water' } },
          { isFinal: true, 0: { transcript: 'Water pipe' } },
          { isFinal: true, 0: { transcript: 'Water pipe leaking leaking leaking near Baner Road' } },
        ],
      })
    })
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    expect(await screen.findByDisplayValue('Water pipe leaking near Baner Road')).toBeInTheDocument()
  })
})
