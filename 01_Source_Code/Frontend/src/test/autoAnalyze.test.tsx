import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Register } from '../Citizen'
import { I18nProvider } from '../i18n'
import { SAMPLE_META } from './helpers'

class FakeSpeechRecognition {
  static instances: FakeSpeechRecognition[] = []
  lang = ''
  continuous = true
  interimResults = false
  maxAlternatives = 1
  onresult: ((e: unknown) => void) | null = null
  onerror: ((e: unknown) => void) | null = null
  onend: (() => void) | null = null
  constructor() { FakeSpeechRecognition.instances.push(this) }
  start() {}
  stop() { this.onend?.() }
  abort() { this.onend?.() }
}

function jsonResp(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function makeUnderstanding(overrides: Record<string, unknown> = {}) {
  return {
    original_text: 'Sample complaint',
    summary: 'Sample summary',
    language: 'en',
    main_problem: 'sample problem',
    category: 'water',
    subcategory: 'leakage',
    department: 'Water Supply',
    affected_asset: 'water_pipe',
    symptoms: ['leaking'],
    duration: null,
    location: { area: null, street: null, landmark: null, ward: null, exact_address: null },
    area: null,
    street: null,
    landmark: null,
    ward: null,
    exact_address: null,
    multiple_issues: false,
    detected_issues: [],
    secondary_issues: [],
    urgency_indicators: [],
    missing_information: ['location'],
    clarification_required: false,
    clarification_question: null,
    confidence: 0.85,
    disagreements: [],
    sensitive: false,
    human_review_required: false,
    duplicates: [],
    ...overrides,
  }
}

describe('Citizen Portal Automatic AI Analysis', () => {
  beforeEach(() => {
    sessionStorage.setItem('citizen_token', 'test-citizen-tok')
  })
  afterEach(() => {
    sessionStorage.clear()
    vi.useRealTimers()
    vi.restoreAllMocks()
    FakeSpeechRecognition.instances = []
    delete (window as unknown as Record<string, unknown>).SpeechRecognition
    delete (window as unknown as Record<string, unknown>).webkitSpeechRecognition
  })

  it('auto-analyzes 550ms after typing stops (not on every keystroke) and never auto-submits', async () => {
    vi.useFakeTimers()
    const calls: string[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input)
      if (url.endsWith('/meta')) return jsonResp(SAMPLE_META)
      if (url.endsWith('/ai/understand')) {
        calls.push(url)
        return jsonResp(makeUnderstanding({ summary: 'water pipe - leaking', category: 'water', subcategory: 'leakage' }))
      }
      if (url.endsWith('/complaints/')) {
        calls.push('SUBMIT')
        return jsonResp({})
      }
      return jsonResp({ detail: 'unexpected' }, 404)
    })

    render(<I18nProvider><Register /></I18nProvider>)
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    const textarea = screen.getByLabelText('Describe the problem')

    fireEvent.change(textarea, { target: { value: 'Water pipe is' } })
    act(() => { vi.advanceTimersByTime(250) })
    fireEvent.change(textarea, { target: { value: 'Water pipe is leaking badly' } })
    act(() => { vi.advanceTimersByTime(450) })
    expect(calls).toHaveLength(0)

    await act(async () => { vi.advanceTimersByTime(150) })
    expect(calls).toHaveLength(1)
    expect(calls).not.toContain('SUBMIT')
    expect(screen.getByText('Review AI understanding')).toBeInTheDocument()
    expect(screen.getByText(/water pipe - leaking/)).toBeInTheDocument()
  })

  it('ignores empty or short complaints without calling /api/ai/understand', async () => {
    vi.useFakeTimers()
    const understandCalls: string[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input)
      if (url.endsWith('/meta')) return jsonResp(SAMPLE_META)
      if (url.endsWith('/ai/understand')) {
        understandCalls.push(url)
        return jsonResp(makeUnderstanding())
      }
      return jsonResp({})
    })

    render(<I18nProvider><Register /></I18nProvider>)
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    const textarea = screen.getByLabelText('Describe the problem')

    fireEvent.change(textarea, { target: { value: '   ' } })
    await act(async () => { vi.advanceTimersByTime(2000) })
    fireEvent.change(textarea, { target: { value: 'short' } })
    await act(async () => { vi.advanceTimersByTime(2000) })

    expect(understandCalls).toHaveLength(0)
  })

  it('auto-analyzes immediately after voice transcription finishes', async () => {
    ;(window as unknown as Record<string, unknown>).SpeechRecognition = FakeSpeechRecognition
    const calls: string[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input)
      if (url.endsWith('/meta')) return jsonResp(SAMPLE_META)
      if (url.endsWith('/ai/understand')) {
        calls.push(url)
        return jsonResp(makeUnderstanding({ summary: 'voice pothole', category: 'roads', subcategory: 'pothole', department: 'Public Works' }))
      }
      return jsonResp({})
    })

    render(<I18nProvider><Register /></I18nProvider>)
    fireEvent.click(await screen.findByRole('button', { name: 'Tap and speak' }))
    const rec = FakeSpeechRecognition.instances[0]
    act(() => {
      rec.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'Big pothole on Baner Road' } }],
      })
    })
    fireEvent.click(screen.getByRole('button', { name: 'Stop recording' }))

    await waitFor(() => expect(calls).toHaveLength(1))
    expect(await screen.findByText(/voice pothole/)).toBeInTheDocument()
  })

  it('shows loading state, cancels outdated requests, and ignores stale responses', async () => {
    vi.useFakeTimers()
    let reqCount = 0
    let resolveFirst!: (r: Response) => void
    let resolveSecond!: (r: Response) => void
    const signals: (AbortSignal | undefined)[] = []

    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = String(input)
      if (url.endsWith('/meta')) return Promise.resolve(jsonResp(SAMPLE_META))
      if (url.endsWith('/ai/understand')) {
        reqCount += 1
        signals.push(init?.signal ?? undefined)
        if (reqCount === 1) {
          return new Promise<Response>(res => { resolveFirst = res })
        }
        return new Promise<Response>(res => { resolveSecond = res })
      }
      return Promise.resolve(jsonResp({}))
    })

    render(<I18nProvider><Register /></I18nProvider>)
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    const textarea = screen.getByLabelText('Describe the problem')

    // First request starts after 1.5s.
    fireEvent.change(textarea, { target: { value: 'Old water leakage complaint' } })
    await act(async () => { vi.advanceTimersByTime(1500) })
    expect(reqCount).toBe(1)
    expect(screen.getByText('AI is analyzing...')).toBeInTheDocument()

    // User types a new complaint while #1 is in flight -> #1 must be aborted.
    fireEvent.change(textarea, { target: { value: 'New garbage pile complaint' } })
    expect(signals[0]?.aborted).toBe(true)

    await act(async () => { vi.advanceTimersByTime(1500) })
    expect(reqCount).toBe(2)

    // Resolve #2 first, then stale #1 -> #1 MUST NOT overwrite #2.
    await act(async () => {
      resolveSecond(jsonResp(makeUnderstanding({ summary: 'FRESH GARBAGE SUMMARY', category: 'sanitation', subcategory: 'garbage', department: 'Sanitation' })))
    })
    expect(screen.getByText(/FRESH GARBAGE SUMMARY/)).toBeInTheDocument()

    await act(async () => {
      resolveFirst(jsonResp(makeUnderstanding({ summary: 'STALE WATER SUMMARY', category: 'water', subcategory: 'leakage' })))
    })
    expect(screen.getByText(/FRESH GARBAGE SUMMARY/)).toBeInTheDocument()
    expect(screen.queryByText(/STALE WATER SUMMARY/)).not.toBeInTheDocument()
    expect(screen.queryByText('AI is analyzing...')).not.toBeInTheDocument()
  })

  it('preserves manually edited area, title, and category during auto-analysis', async () => {
    vi.useFakeTimers()
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input)
      if (url.endsWith('/meta')) return jsonResp(SAMPLE_META)
      if (url.endsWith('/ai/understand')) {
        return jsonResp(makeUnderstanding({
          summary: 'AI suggested summary',
          category: 'roads',
          subcategory: 'pothole',
          department: 'Public Works',
          area: 'Wakad',
        }))
      }
      return jsonResp({})
    })

    render(<I18nProvider><Register /></I18nProvider>)
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    fireEvent.change(screen.getByLabelText('Area / ward'), { target: { value: 'Kothrud' } })
    fireEvent.change(screen.getByLabelText('Describe the problem'), { target: { value: 'Huge pothole near main square' } })
    await act(async () => { vi.advanceTimersByTime(1500) })

    expect(screen.getByLabelText('Area / ward')).toHaveValue('Kothrud')

    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'My custom title' } })
    fireEvent.change(screen.getByLabelText('Category'), { target: { value: 'sanitation' } })

    fireEvent.change(screen.getByLabelText('Describe the problem'), { target: { value: 'Huge pothole and garbage near square' } })
    await act(async () => { vi.advanceTimersByTime(1500) })

    expect(screen.getByLabelText('Area / ward')).toHaveValue('Kothrud')
    expect(screen.getByLabelText('Title')).toHaveValue('My custom title')
    expect(screen.getByLabelText('Category')).toHaveValue('sanitation')
  })

  it('handles API errors gracefully and allows manual Analyze fallback retry', async () => {
    vi.useFakeTimers()
    let fail = true
    let count = 0
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input)
      if (url.endsWith('/meta')) return jsonResp(SAMPLE_META)
      if (url.endsWith('/ai/understand')) {
        count += 1
        if (fail) return jsonResp({ detail: 'failed' }, 500)
        return jsonResp(makeUnderstanding({ summary: 'Recovered analysis' }))
      }
      return jsonResp({})
    })

    render(<I18nProvider><Register /></I18nProvider>)
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    fireEvent.change(screen.getByLabelText('Describe the problem'), { target: { value: 'Water pipe leaking near station' } })
    await act(async () => { vi.advanceTimersByTime(1500) })

    expect(count).toBe(1)
    expect(screen.getByText(/Something went wrong|failed/i)).toBeInTheDocument()

    // Manual Analyze button retries cleanly.
    fail = false
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /Analyse with AI/i }))
    })
    expect(count).toBe(2)
    expect(screen.getByText(/Recovered analysis/)).toBeInTheDocument()
  })
})
