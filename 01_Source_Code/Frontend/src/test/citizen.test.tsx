import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { Register } from '../Citizen'
import { CitizenAuth } from '../CitizenAuth'
import { I18nProvider } from '../i18n'
import { mockFetchRoutes, SAMPLE_META } from './helpers'

function renderWithI18n(ui: React.ReactElement) {
  return render(<I18nProvider>{ui}</I18nProvider>)
}

describe('Citizen Portal', () => {
  beforeEach(() => {
    sessionStorage.setItem('citizen_token', 'test-citizen-tok')
  })
  afterEach(() => {
    sessionStorage.clear()
  })

  it('shows AI understanding preview, clarification question, and stale-location guard', async () => {
    const user = userEvent.setup()
    const { calls } = mockFetchRoutes({
      'GET /citizen/me': { json: { citizen_code: 'CIT-1001', login_id: 'test.cit', display_name: 'Test Citizen' } },
      'GET /meta': { json: SAMPLE_META },
      'POST /ai/understand': {
        json: {
          original_text: 'Clean drinking water pipe leaking near Gate 2 on MG Road.',
          summary: 'water pipe - leaking — MG Road',
          language: 'en',
          main_problem: 'water pipe - leaking',
          category: 'water',
          subcategory: 'leakage',
          department: 'Water Supply',
          affected_asset: 'water_pipe',
          symptoms: ['leaking'],
          duration: null,
          location: { area: 'Shivaji Nagar', street: 'MG Road', landmark: 'Gate 2', ward: null, exact_address: null },
          area: 'Shivaji Nagar',
          street: 'MG Road',
          landmark: 'Gate 2',
          ward: null,
          exact_address: null,
          multiple_issues: false,
          detected_issues: [],
          secondary_issues: [],
          urgency_indicators: [],
          missing_information: ['details'],
          clarification_required: true,
          clarification_question: 'Could you briefly describe what is happening?',
          confidence: 0.82,
          disagreements: [],
          sensitive: false,
          human_review_required: false,
          duplicates: [],
        },
      },
    })

    renderWithI18n(<Register />)
    await user.type(await screen.findByLabelText('Describe the problem'), 'Clean drinking water pipe leaking near Gate 2 on MG Road.')
    await user.click(screen.getByRole('button', { name: /Analyse with AI/i }))

    expect(await screen.findByText('Review AI understanding')).toBeInTheDocument()
    expect(screen.getByText(/water pipe - leaking — MG Road/)).toBeInTheDocument()
    expect(screen.getByText('Could you briefly describe what is happening?')).toBeInTheDocument()
    expect(screen.getByText('Water Supply Department')).toBeInTheDocument()

    // Changing a location field marks the preview stale and disables confirmation.
    const areaInput = screen.getByLabelText('Area / ward')
    await user.clear(areaInput)
    await user.type(areaInput, 'Kothrud')
    expect(screen.getByText(/Location changed/i)).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: /I have checked these details/i })).toBeDisabled()

    await user.click(screen.getAllByRole('button', { name: 'Update understanding' })[0])
    await waitFor(() => {
      expect(calls.filter(c => c.path === '/ai/understand')).toHaveLength(2)
    })
    expect(screen.getByRole('checkbox', { name: /I have checked these details/i })).toBeEnabled()
  })

  it('registers a complaint with OTP and retries a failed optional photo without duplicating the complaint', async () => {
    const user = userEvent.setup()
    Object.defineProperty(navigator, 'geolocation', {
      configurable: true,
      value: {
        getCurrentPosition: (ok: PositionCallback) => ok({
          coords: { latitude: 18.559, longitude: 73.786, accuracy: 15 } as GeolocationCoordinates,
          timestamp: Date.now(),
        } as GeolocationPosition),
      },
    })
    let photoAttempts = 0
    const { calls } = mockFetchRoutes({
      'GET /meta': { json: SAMPLE_META },
      'POST /ai/understand': {
        json: {
          summary: 'Water pipe leaking near Gate 2',
          category: 'water',
          subcategory: 'leakage',
          department: 'Water Supply',
          area: 'Shivaji Nagar',
          street: 'MG Road',
          landmark: 'Gate 2',
          ward: 'Ward 4',
          location: { area: 'Shivaji Nagar', street: 'MG Road', landmark: 'Gate 2', ward: 'Ward 4' },
          symptoms: ['leaking'],
          missing_information: [],
          clarification_required: false,
          confidence: 0.9,
          duplicates: [],
          sensitive: false,
          human_review_required: false,
        },
      },
      'POST /otp/send': { json: { sent: true, dev_code: '123456' } },
      'POST /otp/verify': { json: { otp_token: 'otp-tok-submit' } },
      'POST /complaints/': {
        json: { ref: 'GRV-1099', tracking_code: 'CODE-XYZ', category: 'water', department: 'Water Supply' },
      },
      'POST /complaints/GRV-1099/photo': () => {
        photoAttempts += 1
        if (photoAttempts === 1) return { status: 400, json: { detail: 'invalid_image' } }
        return { json: { ok: true } }
      },
    })

    renderWithI18n(<Register />)
    await user.type(await screen.findByLabelText('Describe the problem'), 'Water pipe leaking heavily near Gate 2 on MG Road.')
    await user.type(screen.getByLabelText('Area / ward'), 'Shivaji Nagar')
    await user.click(screen.getByRole('button', { name: /Analyse with AI/i }))

    await screen.findByText('Review AI understanding')
    const photoInput = screen.getByLabelText('Photo of the problem (optional)')
    const badFile = new File(['bad-bytes'], 'broken.jpg', { type: 'image/jpeg' })
    await user.upload(photoInput, badFile)

    await user.click(screen.getByRole('button', { name: /Capture GPS location/i }))
    expect(await screen.findByText('Location captured')).toBeInTheDocument()

    await user.click(screen.getByRole('checkbox', { name: /I have checked these details/i }))
    await user.type(screen.getByLabelText('Mobile number'), '9876543210')
    await user.click(screen.getByRole('button', { name: 'Send OTP' }))

    expect(await screen.findByText('123456')).toBeInTheDocument()
    await user.type(screen.getByLabelText('6-digit OTP'), '123456')
    await user.click(screen.getByRole('button', { name: '✓' }))

    const submitBtn = screen.getByRole('button', { name: 'Submit complaint' })
    await waitFor(() => expect(submitBtn).toBeEnabled())
    await user.click(submitBtn)

    expect(await screen.findByText('GRV-1099')).toBeInTheDocument()
    expect(screen.getByText('CODE-XYZ')).toBeInTheDocument()
    expect(await screen.findByText(/Your complaint has already been registered/i)).toBeInTheDocument()
    expect(screen.getByText('Use a JPEG, PNG or WEBP image.')).toBeInTheDocument()

    // Retry upload with a new image; must NOT create a second complaint.
    const goodFile = new File(['img-bytes'], 'ok.jpg', { type: 'image/jpeg' })
    await user.upload(screen.getByLabelText('Photo of the problem (optional)'), goodFile)
    await user.click(screen.getByRole('button', { name: 'Retry photo upload' }))

    expect(await screen.findByText('Optional photo uploaded successfully.')).toBeInTheDocument()
    expect(calls.filter(c => c.path === '/complaints/')).toHaveLength(1)
    expect(calls.filter(c => c.path === '/complaints/GRV-1099/photo')).toHaveLength(2)
  })

  it('displays tracked complaint ID, category, department, status, and history in authenticated Citizen Dashboard', async () => {
    const user = userEvent.setup()
    mockFetchRoutes({
      'GET /citizen/me': {
        json: { citizen_code: 'CIT-1008', login_id: 'cit_track', phone_masked: '******1008', display_name: 'Track Citizen' },
      },
      'GET /citizen/complaints': {
        json: [{
          ref: 'GRV-1008',
          title: 'Main water pipeline repaired',
          category: 'water',
          subcategory: 'leakage',
          department: 'Water Supply',
          area: 'Shivaji Nagar',
          status: 'Resolved',
          created_at: '2026-12-01T10:00:00',
          resolved_at: '2026-12-03T10:00:00',
        }],
      },
      'GET /citizen/complaints/GRV-1008': {
        json: {
          ref: 'GRV-1008',
          title: 'Main water pipeline repaired',
          description: 'Drinking water pipe leak near Gate 2.',
          category: 'water',
          subcategory: 'leakage',
          department: 'Water Supply',
          area: 'Shivaji Nagar',
          status: 'Resolved',
          created_at: '2026-12-01T10:00:00',
          resolved_at: '2026-12-03T10:00:00',
          history: [
            { status: 'Pending Verification', at: '2026-12-01T10:00:00' },
            { status: 'Resolved', at: '2026-12-03T10:00:00' },
          ],
          feedback: 4,
        },
      },
    })

    renderWithI18n(<CitizenAuth />)
    expect(await screen.findByText('GRV-1008')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'View details' }))

    expect(await screen.findByText('Drinking water pipe leak near Gate 2.')).toBeInTheDocument()
    expect(screen.getAllByText(/Water Supply Department/).length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText(/Status history/i)).toBeInTheDocument()
  })
})
