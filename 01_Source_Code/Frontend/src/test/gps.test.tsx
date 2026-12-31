import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Register } from '../Citizen'
import { I18nProvider } from '../i18n'
import { SAMPLE_META } from './helpers'

function jsonResp(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function makeUnderstanding(overrides: Record<string, unknown> = {}) {
  return {
    original_text: 'Water pipe leaking near Baner Road',
    summary: 'Water pipe leaking — Baner',
    language: 'en',
    main_problem: 'water pipe - leaking',
    category: 'water',
    subcategory: 'leakage',
    department: 'Water Supply',
    affected_asset: 'water_pipe',
    symptoms: ['leaking'],
    duration: null,
    location: { area: 'Baner', street: 'Baner Road', landmark: null, ward: null, exact_address: null },
    area: 'Baner',
    street: 'Baner Road',
    landmark: null,
    ward: null,
    exact_address: null,
    missing_information: [],
    clarification_required: false,
    clarification_question: null,
    follow_up_key: 'duration',
    follow_up_question: 'How long has this problem been happening?',
    confidence: 0.88,
    duplicates: [],
    recurrences: [],
    sensitive: false,
    human_review_required: false,
    ...overrides,
  }
}

describe('Mandatory GPS location capture in Citizen Portal', () => {
  beforeEach(() => {
    sessionStorage.setItem('citizen_token', 'test-citizen-tok')
  })
  afterEach(() => {
    sessionStorage.clear()
    vi.restoreAllMocks()
  })

  it('blocks submit until valid GPS is captured, shows all states, and preserves GPS across edits & follow-ups', async () => {
    const user = userEvent.setup()
    let capturedSubmitBody: Record<string, unknown> | null = null
    let geoCallback: PositionCallback | null = null

    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        getCurrentPosition: vi.fn((ok: PositionCallback) => {
          geoCallback = ok
        }),
      },
    })

    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/citizen/me')) return jsonResp({ citizen_code: 'CIT-1001', login_id: 'test.cit', display_name: 'Test Citizen' })
      if (url.endsWith('/meta')) return jsonResp({ ...SAMPLE_META, max_gps_accuracy_m: 100 })
      if (url.endsWith('/ai/understand')) return jsonResp(makeUnderstanding())
      if (url.endsWith('/otp/send')) return jsonResp({ sent: true, dev_code: '123456' })
      if (url.endsWith('/otp/verify')) return jsonResp({ otp_token: 'tok-gps-1' })
      if (url.endsWith('/complaints/')) {
        capturedSubmitBody = JSON.parse(String(init?.body || '{}'))
        return jsonResp({ ref: 'GRV-2001', tracking_code: 'TRK-GPS', category: 'water', department: 'Water Supply' })
      }
      return jsonResp({})
    }))

    render(<I18nProvider><Register /></I18nProvider>)
    await user.type(await screen.findByLabelText('Describe the problem'), 'Water pipe leaking near Baner Road')
    await user.click(screen.getByRole('button', { name: /Analyse with AI/i }))

    expect(await screen.findByText('Location not captured')).toBeInTheDocument()
    expect(screen.getByText(/Manually typed addresses cannot replace GPS coordinates/i)).toBeInTheDocument()

    // Confirm + OTP without GPS -> Submit stays DISABLED.
    await user.click(screen.getByRole('checkbox', { name: /I have checked these details/i }))
    await user.type(screen.getByLabelText('Mobile number'), '9876543210')
    await user.click(screen.getByRole('button', { name: 'Send OTP' }))
    await user.type(await screen.findByLabelText('6-digit OTP'), '123456')
    await user.click(screen.getByRole('button', { name: '✓' }))
    expect(screen.getByRole('button', { name: 'Submit complaint' })).toBeDisabled()

    // Requesting location transient state.
    await user.click(screen.getByRole('button', { name: /Capture GPS location/i }))
    expect(screen.getAllByText('Requesting location').length).toBeGreaterThanOrEqual(1)

    // Resolve with valid coordinates & accuracy.
    const capturedMs = Date.now()
    act(() => {
      geoCallback?.({
        coords: {
          latitude: 18.559123,
          longitude: 73.786789,
          accuracy: 16.4,
          altitude: null,
          altitudeAccuracy: null,
          heading: null,
          speed: null,
        } as GeolocationCoordinates,
        timestamp: capturedMs,
      } as GeolocationPosition)
    })

    expect(await screen.findByText('Location captured')).toBeInTheDocument()
    expect(screen.getByText('18.559123')).toBeInTheDocument()
    expect(screen.getByText('73.786789')).toBeInTheDocument()
    expect(screen.getByText('±16 m')).toBeInTheDocument()
    expect(screen.getByText(/does not verify identity or physical presence/i)).toBeInTheDocument()

    // Answer follow-up question and edit manual address -> GPS MUST stay preserved!
    await user.type(screen.getByLabelText('Type your answer here'), 'Since yesterday morning')
    await user.click(screen.getByRole('button', { name: 'Update understanding' }))
    await waitFor(() => expect(screen.getByText('Location captured')).toBeInTheDocument())
    expect(screen.getByText('18.559123')).toBeInTheDocument()

    await user.type(screen.getByLabelText(/Exact address/i), 'House No. 12, Baner Road')
    expect(screen.getByText('Location captured')).toBeInTheDocument()
    expect(screen.getByText('18.559123')).toBeInTheDocument()

    // Re-check confirmation after address change and submit.
    await user.click(screen.getAllByRole('button', { name: 'Update understanding' })[0])
    await waitFor(() => expect(screen.getByRole('checkbox', { name: /I have checked these details/i })).toBeEnabled())
    await user.click(screen.getByRole('checkbox', { name: /I have checked these details/i }))
    await user.click(screen.getByRole('button', { name: 'Submit complaint' }))

    await waitFor(() => expect(capturedSubmitBody).not.toBeNull())
    expect(capturedSubmitBody!.latitude).toBeCloseTo(18.559123)
    expect(capturedSubmitBody!.longitude).toBeCloseTo(73.786789)
    expect(capturedSubmitBody!.gps_accuracy).toBeCloseTo(16.4)
    expect(capturedSubmitBody!.gps_captured_at).toBe(new Date(capturedMs).toISOString())
  })

  it('handles permission denied, unavailable, and low accuracy with retry blocking submit', async () => {
    const user = userEvent.setup()
    let mode: 'denied' | 'timeout' | 'unavailable' | 'low' | 'ok' = 'denied'
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        getCurrentPosition: vi.fn((ok: PositionCallback, err: PositionErrorCallback) => {
          if (mode === 'denied') err({ code: 1, message: 'denied' } as GeolocationPositionError)
          else if (mode === 'timeout') err({ code: 3, message: 'timeout' } as GeolocationPositionError)
          else if (mode === 'unavailable') err({ code: 2, message: 'unavailable' } as GeolocationPositionError)
          else if (mode === 'low') {
            ok({
              coords: { latitude: 18.559, longitude: 73.786, accuracy: 245 } as GeolocationCoordinates,
              timestamp: Date.now(),
            } as GeolocationPosition)
          } else {
            ok({
              coords: { latitude: 18.559, longitude: 73.786, accuracy: 22 } as GeolocationCoordinates,
              timestamp: Date.now(),
            } as GeolocationPosition)
          }
        }),
      },
    })

    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/meta')) return jsonResp({ ...SAMPLE_META, max_gps_accuracy_m: 100 })
      if (url.endsWith('/ai/understand')) return jsonResp(makeUnderstanding())
      return jsonResp({})
    }))

    render(<I18nProvider><Register /></I18nProvider>)
    await user.type(await screen.findByLabelText('Describe the problem'), 'Water pipe leaking near Baner Road')
    await user.click(screen.getByRole('button', { name: /Analyse with AI/i }))
    await screen.findByText('Location not captured')

    // Permission denied
    await user.click(screen.getByRole('button', { name: /Capture GPS location/i }))
    expect(await screen.findByText('Location permission denied')).toBeInTheDocument()
    expect(screen.getByText(/submission is blocked until you allow location access/i)).toBeInTheDocument()

    // Timeout (code=3) distinguished cleanly from unavailable (code=2)
    mode = 'timeout'
    await user.click(screen.getByRole('button', { name: /Retry location capture/i }))
    expect(await screen.findByText('Location request timed out')).toBeInTheDocument()
    expect(screen.getByText(/request timed out before GPS coordinates/i)).toBeInTheDocument()

    // Unavailable (code=2)
    mode = 'unavailable'
    await user.click(screen.getByRole('button', { name: /Retry location capture/i }))
    expect(await screen.findByText('Location unavailable')).toBeInTheDocument()

    // Low accuracy
    mode = 'low'
    await user.click(screen.getByRole('button', { name: /Retry location capture/i }))
    expect(await screen.findByText('Location accuracy too low')).toBeInTheDocument()
    expect(screen.getByText(/±245 m; required ≤ 100 m/i)).toBeInTheDocument()

    // Retry succeeds with valid accuracy
    mode = 'ok'
    await user.click(screen.getByRole('button', { name: /Retry location capture/i }))
    expect(await screen.findByText('Location captured')).toBeInTheDocument()
    expect(screen.getByText('±22 m')).toBeInTheDocument()
  })
})
