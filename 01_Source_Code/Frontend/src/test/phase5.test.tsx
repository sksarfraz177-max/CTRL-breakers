import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Register } from '../Citizen'
import { CitizenAuth } from '../CitizenAuth'
import { I18nProvider } from '../i18n'
import { clearMemoryDraftsForTest, saveDraft } from '../offlineQueue'
import { SAMPLE_META } from './helpers'

function jsonResp(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('Phase 5 Trust, Safety & UX', () => {
  beforeEach(() => {
    sessionStorage.setItem('citizen_token', 'test-citizen-tok')
    clearMemoryDraftsForTest()
    vi.restoreAllMocks()
  })
  afterEach(() => {
    sessionStorage.clear()
  })

  it('hides empty tracking_code box and Copy button on idempotent_replay and shows OTP notice', async () => {
    const user = userEvent.setup()
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        getCurrentPosition: (ok: PositionCallback) => ok({
          coords: { latitude: 18.559, longitude: 73.786, accuracy: 12 } as GeolocationCoordinates,
          timestamp: Date.now(),
        } as GeolocationPosition),
      },
    })
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/citizen/me')) return jsonResp({ citizen_code: 'CIT-1001', login_id: 'test.cit', display_name: 'Test Citizen' })
      if (url.endsWith('/meta')) return jsonResp(SAMPLE_META)
      if (url.endsWith('/ai/understand')) {
        return jsonResp({
          summary: 'Water leak',
          language: 'en',
          category: 'water',
          subcategory: 'leakage',
          department: 'Water Supply',
          location: { area: 'Baner', street: null, landmark: null, ward: null, exact_address: null },
          area: 'Baner',
          missing_information: [],
          clarification_required: false,
          confidence: 0.9,
          duplicates: [],
          recurrences: [],
          sensitive: false,
        })
      }
      if (url.endsWith('/otp/send')) return jsonResp({ sent: true, dev_code: '123456' })
      if (url.endsWith('/otp/verify')) return jsonResp({ otp_token: 'tok-abc' })
      if (url.endsWith('/complaints/')) {
        return jsonResp({ ref: 'GRV-1055', tracking_code: null, category: 'water', department: 'Water Supply', idempotent_replay: true })
      }
      return jsonResp({})
    }))

    render(<I18nProvider><Register /></I18nProvider>)
    fireEvent.change(await screen.findByLabelText('Describe the problem'), { target: { value: 'Water pipe leaking near Baner' } })
    await user.click(await screen.findByRole('button', { name: /Analyse with AI/i }))
    await waitFor(() => expect(screen.getByText('Review AI understanding')).toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: /Capture GPS location/i }))
    await screen.findByText('Location captured')
    await user.click(screen.getByRole('checkbox'))
    await user.type(screen.getByPlaceholderText('9876543210'), '9876543210')
    await user.click(screen.getByRole('button', { name: 'Send OTP' }))
    await user.type(await screen.findByPlaceholderText('000000'), '123456')
    await user.click(screen.getByRole('button', { name: '✓' }))
    await user.click(await screen.findByRole('button', { name: 'Submit complaint' }))

    expect(await screen.findByText('GRV-1055')).toBeInTheDocument()
    expect(screen.getByText(/Complaint Already Registered/i)).toBeInTheDocument()
    expect(screen.getByText(/track progress using OTP verification/i)).toBeInTheDocument()
    expect(screen.queryByText('Tracking code')).not.toBeInTheDocument()
    // Exactly one Copy button (for Complaint ID only — no empty Tracking Code Copy button!).
    expect(screen.getAllByRole('button', { name: /Copy/i })).toHaveLength(1)
  })

  it('shows reconnect banner for pending offline drafts and lets citizen retry while keeping text', async () => {
    const user = userEvent.setup()
    await saveDraft({
      id: 'p1',
      idempotencyKey: 'idemp_retry_keep_000001',
      title: 'Saved leak draft',
      description: 'Major leak saved while offline',
      language: 'en',
      category: 'water',
      subcategory: 'leakage',
      area: 'Wakad',
      street: '',
      landmark: '',
      ward: '',
      address: '',
      clarificationAnswer: '',
      state: 'pending_submission',
      lastError: 'offline',
    })
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).endsWith('/meta')) return jsonResp(SAMPLE_META)
      return jsonResp({})
    }))

    render(<I18nProvider><Register /></I18nProvider>)
    expect(await screen.findByText(/You are back online/i)).toBeInTheDocument()
    const retryButtons = screen.getAllByRole('button', { name: 'Retry' })
    await user.click(retryButtons[0])
    expect(screen.getByLabelText('Describe the problem')).toHaveValue('Major leak saved while offline')
    expect(screen.getByLabelText('Area / ward')).toHaveValue('Wakad')
  })

  it('refreshes expanded complaint details in Citizen Dashboard after status update', async () => {
    const user = userEvent.setup()
    let status = 'Verified'
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/citizen/me')) {
        return jsonResp({ citizen_code: 'CIT-1010', login_id: 'cit_ref', phone_masked: '******1010' })
      }
      if (url.endsWith('/citizen/complaints/GRV-1010')) {
        return jsonResp({
          ref: 'GRV-1010',
          title: 'Dark lane',
          description: 'Streetlight off',
          category: 'electricity',
          subcategory: 'streetlight',
          department: 'Electricity',
          area: 'Baner',
          status,
          created_at: '2026-12-28T10:00:00',
          history: [{ status, at: '2026-12-28T10:00:00' }],
        })
      }
      if (url.endsWith('/citizen/complaints')) {
        return jsonResp([{
          ref: 'GRV-1010',
          title: 'Dark lane',
          category: 'electricity',
          subcategory: 'streetlight',
          department: 'Electricity',
          area: 'Baner',
          status,
          created_at: '2026-12-28T10:00:00',
        }])
      }
      return jsonResp({})
    }))

    render(<I18nProvider><CitizenAuth /></I18nProvider>)
    await user.click(await screen.findByRole('button', { name: 'View details' }))
    expect(await screen.findByText('Streetlight off')).toBeInTheDocument()
    expect(screen.getAllByText('Verified').length).toBeGreaterThanOrEqual(1)

    status = 'In Progress'
    await user.click(screen.getByRole('button', { name: 'Refresh' }))
    await waitFor(() => expect(screen.getAllByText('In Progress').length).toBeGreaterThanOrEqual(2))
  })
})
