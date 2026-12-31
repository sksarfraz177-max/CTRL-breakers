import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import en from '../i18n/en.json'
import hi from '../i18n/hi.json'
import mr from '../i18n/mr.json'
import { Register } from '../Citizen'
import { CitizenAuth } from '../CitizenAuth'
import { I18nProvider } from '../i18n'

function jsonResp(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('Citizen Registration, Login ID + Password & Dashboard', () => {
  beforeEach(() => {
    sessionStorage.clear()
    vi.restoreAllMocks()
  })

  it('maintains exact EN/HI/MR locale key parity for all ca.* keys', () => {
    const enKeys = Object.keys(en).filter(k => k.startsWith('ca.')).sort()
    const hiKeys = Object.keys(hi).filter(k => k.startsWith('ca.')).sort()
    const mrKeys = Object.keys(mr).filter(k => k.startsWith('ca.')).sort()
    expect(hiKeys).toEqual(enKeys)
    expect(mrKeys).toEqual(enKeys)
  })

  it('completes registration with OTP, redirects to login, logs in with Login ID + password, and logs out securely', async () => {
    const user = userEvent.setup()
    let loggedOut = false

    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/citizen/auth/check-login-id')) {
        return jsonResp({ login_id: 'riya_pune', available: true })
      }
      if (url.endsWith('/citizen/auth/register/otp')) {
        return jsonResp({ sent: true, resend_after: 30, dev_code: '654321' })
      }
      if (url.endsWith('/citizen/auth/register/complete')) {
        return jsonResp({
          registered: true,
          citizen: { citizen_code: 'CIT-1001', login_id: 'riya_pune', phone_masked: '******3210', display_name: 'Riya' },
        })
      }
      if (url.endsWith('/citizen/auth/login')) {
        const body = JSON.parse(String(init?.body || '{}'))
        expect(body.login_id).toBe('riya_pune')
        return jsonResp({
          token: 'cit-pw-token',
          citizen: { citizen_code: 'CIT-1001', login_id: 'riya_pune', phone_masked: '******3210', display_name: 'Riya' },
        })
      }
      if (url.endsWith('/citizen/me')) {
        return jsonResp({ citizen_code: 'CIT-1001', login_id: 'riya_pune', phone_masked: '******3210', display_name: 'Riya', complaint_count: 1 })
      }
      if (url.endsWith('/citizen/complaints')) {
        return jsonResp([{
          ref: 'GRV-1001',
          title: 'Main road water leakage',
          status: 'In Progress',
          area: 'Shivajinagar',
          created_at: '2026-12-28T10:00:00',
          priority_summary: { level: 'high', reasons: ['essential_water_disruption'], redacted: false },
        }])
      }
      if (url.endsWith('/citizen/auth/logout')) {
        loggedOut = true
        return jsonResp({ ok: true })
      }
      return jsonResp({})
    }))

    render(<I18nProvider><CitizenAuth /></I18nProvider>)

    // Switch to Sign Up tab and register
    await user.click(screen.getByRole('button', { name: 'Sign Up' }))
    await user.type(screen.getByPlaceholderText('Enter your full name'), 'Riya Sharma')
    await user.type(screen.getByPlaceholderText('10-digit mobile number'), '9876543210')
    await user.type(screen.getByPlaceholderText('name@example.com'), 'riya@example.com')
    await user.type(screen.getByPlaceholderText('Locality, ward, or street'), 'Shivajinagar Ward 4')
    await user.type(screen.getByPlaceholderText('e.g. asha_pune'), 'riya_pune')
    await user.click(screen.getByRole('button', { name: 'Check' }))
    expect(await screen.findByText('Login ID is available.')).toBeInTheDocument()

    await user.type(screen.getByPlaceholderText('Enter password'), 'Citizen@2026')
    await user.type(screen.getByPlaceholderText('Re-enter password'), 'Citizen@2026')
    await user.click(screen.getByRole('button', { name: 'Send OTP' }))

    // OTP verification screen
    expect(await screen.findByText(/654321/)).toBeInTheDocument()
    await user.type(screen.getByPlaceholderText('123456'), '654321')
    await user.click(screen.getByRole('button', { name: 'Verify OTP & Create Account' }))

    // Redirects to Login tab (no auto-login token)
    expect(await screen.findByText(/Registration successful/i)).toBeInTheDocument()
    expect(sessionStorage.getItem('citizen_token')).toBeNull()

    // Toggle password visibility and log in with Login ID + password
    const pwInput = screen.getByPlaceholderText('Enter password')
    expect(pwInput).toHaveAttribute('type', 'password')
    await user.click(screen.getByRole('button', { name: 'Show password' }))
    expect(pwInput).toHaveAttribute('type', 'text')
    await user.type(pwInput, 'Citizen@2026')
    await user.click(screen.getByRole('button', { name: 'Log in' }))

    // Citizen Dashboard opens
    expect(await screen.findByText('Citizen Dashboard')).toBeInTheDocument()
    expect(screen.getByText(/CIT-1001/)).toBeInTheDocument()
    expect(screen.getByText(/riya_pune/)).toBeInTheDocument()
    expect(await screen.findByText('GRV-1001')).toBeInTheDocument()
    expect(sessionStorage.getItem('citizen_token')).toBe('cit-pw-token')

    // Secure logout clears token
    await user.click(screen.getByRole('button', { name: 'Log out' }))
    await waitFor(() => expect(loggedOut).toBe(true))
    expect(sessionStorage.getItem('citizen_token')).toBeNull()
  })

  it('supports Forgot Password OTP recovery flow', async () => {
    const user = userEvent.setup()
    let resetDone = false

    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/citizen/auth/forgot/otp')) {
        return jsonResp({ sent: true, resend_after: 30, dev_code: '112233' })
      }
      if (url.endsWith('/citizen/auth/forgot/reset')) {
        resetDone = true
        return jsonResp({ ok: true })
      }
      return jsonResp({})
    }))

    render(<I18nProvider><CitizenAuth /></I18nProvider>)
    await user.click(screen.getByRole('button', { name: 'Forgot password?' }))
    await user.type(screen.getByPlaceholderText('10-digit mobile or Login ID'), 'riya_pune')
    await user.click(screen.getByRole('button', { name: 'Send OTP' }))

    expect(await screen.findByText(/112233/)).toBeInTheDocument()
    await user.type(screen.getByPlaceholderText('123456'), '112233')
    await user.type(screen.getByLabelText('New password'), 'NewPass#2026')
    await user.type(screen.getByLabelText('Confirm password'), 'NewPass#2026')
    await user.click(screen.getByRole('button', { name: 'Reset password' }))

    await waitFor(() => expect(resetDone).toBe(true))
    expect(await screen.findByText(/Password reset successfully/i)).toBeInTheDocument()
  })

  it('shows Sign In and Create Account gate on Register when unauthenticated or session expired', async () => {
    const user = userEvent.setup()
    const onOpenAuth = vi.fn()
    vi.stubGlobal('fetch', vi.fn(async () => jsonResp({})))
    const first = render(<I18nProvider><Register onOpenAuth={onOpenAuth} /></I18nProvider>)

    expect(screen.getByRole('heading', { name: 'Sign In Required to Register a Complaint' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Sign In' }))
    expect(onOpenAuth).toHaveBeenCalledWith('login')
    await user.click(screen.getByRole('button', { name: 'Create Account' }))
    expect(onOpenAuth).toHaveBeenCalledWith('register')
    first.unmount()

    // Expired token -> clears session and shows session expired warning inside gate.
    sessionStorage.setItem('citizen_token', 'expired-tok')
    vi.stubGlobal('fetch', vi.fn(async () => jsonResp({ detail: 'login_required' }, 401)))
    render(<I18nProvider><Register onOpenAuth={onOpenAuth} /></I18nProvider>)
    expect(await screen.findByText(/Your session has expired/i)).toBeInTheDocument()
    expect(sessionStorage.getItem('citizen_token')).toBeNull()
  })

  it('supports feedback, reopen, and clarification replies inside authenticated My Complaints', async () => {
    const user = userEvent.setup()
    sessionStorage.setItem('citizen_token', 'tok-life')
    let status = 'Resolved'
    let feedbackDetail: { rating: number; comment: string } | null = null
    const reopenHistory: { text: string; at: string }[] = []
    const clarifications: { text: string; at: string }[] = []

    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method || 'GET'
      const body = init?.body ? JSON.parse(String(init.body)) : {}
      if (url.endsWith('/citizen/me')) {
        return jsonResp({ citizen_code: 'CIT-1022', login_id: 'life_cit', phone_masked: '******1022' })
      }
      if (url.endsWith('/citizen/complaints/GRV-1022/feedback') && method === 'POST') {
        feedbackDetail = { rating: body.rating, comment: body.comment }
        return jsonResp({ ok: true, feedback_detail: feedbackDetail })
      }
      if (url.endsWith('/citizen/complaints/GRV-1022/reopen') && method === 'POST') {
        status = 'Reopened'
        feedbackDetail = null
        reopenHistory.push({ text: body.reason, at: '2026-12-31T08:00:00' })
        return jsonResp({ ok: true, status })
      }
      if (url.endsWith('/citizen/complaints/GRV-1022/clarify') && method === 'POST') {
        clarifications.push({ text: body.text, at: '2026-12-31T08:05:00' })
        return jsonResp({ ok: true })
      }
      if (url.endsWith('/citizen/complaints/GRV-1022')) {
        return jsonResp({
          ref: 'GRV-1022',
          title: 'Pipeline leak repaired',
          description: 'Water leak near school gate.',
          category: 'water',
          subcategory: 'leakage',
          department: 'Water Supply',
          area: 'Baner',
          status,
          created_at: '2026-12-28T10:00:00',
          resolved_at: status === 'Resolved' ? '2026-12-30T10:00:00' : null,
          history: [{ status, at: '2026-12-30T10:00:00' }],
          feedback: feedbackDetail ? feedbackDetail.rating : null,
          feedback_detail: feedbackDetail,
          reopen_history: reopenHistory,
          clarification_requested: true,
          clarification_replies: clarifications,
        })
      }
      if (url.endsWith('/citizen/complaints')) {
        return jsonResp([{
          ref: 'GRV-1022',
          title: 'Pipeline leak repaired',
          category: 'water',
          subcategory: 'leakage',
          department: 'Water Supply',
          area: 'Baner',
          status,
          created_at: '2026-12-28T10:00:00',
        }])
      }
      return jsonResp({})
    }))

    render(<I18nProvider><CitizenAuth /></I18nProvider>)
    await user.click(await screen.findByRole('button', { name: 'View details' }))

    // Clarification reply
    await user.type(await screen.findByLabelText('Your clarification reply'), 'Near gate number 2')
    await user.click(screen.getByRole('button', { name: 'Send Clarification' }))
    expect(await screen.findByText('Near gate number 2')).toBeInTheDocument()

    // Feedback submission (rating 4 + comment)
    await user.click(screen.getByRole('button', { name: '4' }))
    await user.type(screen.getByLabelText('Comment'), 'Good job')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByText(/4 \/ 5 — Good job/)).toBeInTheDocument()
    // Duplicate submission prevented (Send button disappears once submitted)
    expect(screen.queryByRole('button', { name: 'Send' })).not.toBeInTheDocument()

    // Reopen resolved complaint
    await user.type(screen.getByLabelText('Reason'), 'Pipe leaked again today')
    await user.click(screen.getByRole('button', { name: 'Reopen complaint' }))
    expect(await screen.findByText('Pipe leaked again today')).toBeInTheDocument()
    expect(screen.getAllByText('Reopened').length).toBeGreaterThanOrEqual(1)
    sessionStorage.removeItem('citizen_token')
  })
})
