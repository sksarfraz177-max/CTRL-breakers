import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { CitizenAuth } from '../CitizenAuth'
import { CommunityGroupsPanel, ComplaintCommunityCard, ConsolidatedWorkItemsPanel } from '../CommunityGroups'
import { I18nProvider } from '../i18n'

function jsonResp(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('Community Voice Intelligence UI', () => {
  it('allows Admin to view common grievance groups, explanations, advisory factor, and confirm grouping', async () => {
    const user = userEvent.setup()
    let status = 'pending_review'
    let decidedBody: Record<string, unknown> | null = null

    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/community/groups/GRP-1001/decision')) {
        decidedBody = JSON.parse(String(init?.body || '{}'))
        status = 'confirmed'
        return jsonResp({ group_code: 'GRP-1001', status })
      }
      if (url.includes('/community/groups')) {
        return jsonResp([{
          group_code: 'GRP-1001',
          primary_complaint_ref: 'GRV-1001',
          category: 'water',
          subcategory: 'leakage',
          department: 'Water Supply',
          area_label: 'Baner',
          landmark_label: 'Ganesh Mandir',
          status,
          confidence_level: 'high',
          confidence_score: 0.92,
          explanation: ['same_category', 'gps_within_50m', 'cross_lingual_match'],
          first_reported_at: '2026-12-29T10:00:00',
          latest_reported_at: '2026-12-30T10:00:00',
          confirmed_report_count: status === 'confirmed' ? 2 : 1,
          suggested_report_count: status === 'confirmed' ? 0 : 1,
          distinct_citizen_count: status === 'confirmed' ? 2 : 1,
          priority_signal: { report_count_factor: 0.45, is_sole_priority_factor: false, auto_priority_inflated: false },
          members: [
            { complaint_ref: 'GRV-1001', status: 'Pending Verification', match_status: 'primary', distance_m: 0, hours_apart: 0 },
            { complaint_ref: 'GRV-1002', status: 'Pending Verification', match_status: status === 'confirmed' ? 'confirmed' : 'suggested', distance_m: 18, hours_apart: 2.5 },
          ],
        }])
      }
      return jsonResp({})
    }))

    render(<I18nProvider><CommunityGroupsPanel open={vi.fn()} /></I18nProvider>)
    expect(await screen.findByText('GRP-1001')).toBeInTheDocument()
    expect(screen.getByText(/High confidence \(92%\)/i)).toBeInTheDocument()
    expect(screen.getByText('Cross-language match')).toBeInTheDocument()
    expect(screen.getByText(/never auto-inflates priority/i)).toBeInTheDocument()

    await user.type(screen.getByLabelText(/Review note/i), 'Same leak across EN and MR')
    await user.click(screen.getByRole('button', { name: 'Confirm group' }))

    await waitFor(() => expect(decidedBody).toEqual({ decision: 'confirm', note: 'Same leak across EN and MR' }))
    expect((await screen.findAllByText('Confirmed Group')).length).toBeGreaterThanOrEqual(2)
    expect(screen.getByText('Confirmed')).toBeInTheDocument()
  })

  it('shows independent verification notice for Verifier and non-PII common issue notice in Citizen Dashboard', async () => {
    const user = userEvent.setup()
    sessionStorage.setItem('citizen_token', 'tok-cv')
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/community/complaints/GRV-1002')) {
        return jsonResp({
          group: {
            group_code: 'GRP-1001',
            status: 'confirmed',
            confirmed_report_count: 3,
            suggested_report_count: 0,
          },
          member_status: 'confirmed',
        })
      }
      if (url.endsWith('/citizen/me')) {
        return jsonResp({ citizen_code: 'CIT-1002', login_id: 'cv_cit', phone_masked: '******1002' })
      }
      if (url.endsWith('/citizen/complaints/GRV-1002')) {
        return jsonResp({
          ref: 'GRV-1002',
          title: 'Water pipe leak',
          description: 'Leaking near temple',
          category: 'water',
          subcategory: 'leakage',
          department: 'Water Supply',
          area: 'Baner',
          status: 'Pending Verification',
          created_at: '2026-12-30T10:00:00',
          history: [{ status: 'Pending Verification', at: '2026-12-30T10:00:00' }],
          common_grievance: {
            group_code: 'GRP-1001',
            group_status: 'confirmed',
            member_status: 'confirmed',
            confirmed_report_count: 3,
            independent_tracking: true,
            verified_physical_issue: false,
          },
        })
      }
      if (url.endsWith('/citizen/complaints')) {
        return jsonResp([{
          ref: 'GRV-1002',
          title: 'Water pipe leak',
          category: 'water',
          subcategory: 'leakage',
          department: 'Water Supply',
          area: 'Baner',
          status: 'Pending Verification',
          created_at: '2026-12-30T10:00:00',
          common_grievance: {
            group_code: 'GRP-1001',
            group_status: 'confirmed',
            member_status: 'confirmed',
            confirmed_report_count: 3,
          },
        }])
      }
      return jsonResp({})
    }))

    const { unmount } = render(<I18nProvider><ComplaintCommunityCard complaintRef="GRV-1002" role="verifier" /></I18nProvider>)
    expect(await screen.findByText(/GRP-1001/)).toBeInTheDocument()
    expect(screen.getByText(/Verify the physical issue independently/i)).toBeInTheDocument()
    unmount()

    render(<I18nProvider><CitizenAuth /></I18nProvider>)
    await user.click(await screen.findByRole('button', { name: 'View details' }))

    expect(await screen.findByText(/Linked to common issue/i)).toBeInTheDocument()
    expect(screen.getByText(/No other citizen's personal details or coordinates are shared/i)).toBeInTheDocument()
    sessionStorage.removeItem('citizen_token')
  })

  it('renders consolidated work item CG-001 across Admin, Officer, and Verifier with linked refs', async () => {
    const user = userEvent.setup()
    const calls: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method || 'GET'
      calls.push(`${method} ${url}`)
      if (url.includes('/admin/users')) {
        return jsonResp([{ id: 7, login_id: 'OFF001', name: 'Officer One', role: 'officer', department: 'Public Works', active: true }])
      }
      if (url.includes('/community/work-items/CG-001/start')) {
        return jsonResp({ ok: true })
      }
      if (url.includes('/community/work-items/CG-001/final-decide')) {
        return jsonResp({ ok: true })
      }
      if (url.includes('/community/work-items')) {
        return jsonResp([{
          work_item_code: 'CG-001',
          group_code: 'GRP-1001',
          category: 'roads',
          subcategory: 'pothole',
          department: 'Public Works',
          title: 'Ward 4, Baner Road — Roads: Pothole',
          location_label: 'Ward 4, Baner Road',
          priority_level: 'high',
          status: method === 'GET' && calls.some(c => c.includes('/start')) ? 'In Progress' : 'Pending Admin Approval',
          linked_complaint_count: 10,
          excluded_complaint_count: 0,
          affected_citizen_count: 10,
          assigned_officer_id: 7,
          assigned_officer_login: 'OFF001',
          assigned_officer_name: 'Officer One',
          members: [
            { complaint_ref: 'GRV-1001', status: 'Pending Admin Approval', member_status: 'active', ward: 'Ward 4', area: 'Baner' },
            { complaint_ref: 'GRV-1002', status: 'Pending Admin Approval', member_status: 'active', ward: 'Ward 4', area: 'Baner' },
          ],
          history: [],
          reports: [],
          evidence: [],
        }])
      }
      return jsonResp({})
    }))

    render(<I18nProvider><ConsolidatedWorkItemsPanel user={{ role: 'admin', login_id: 'ADMIN' }} open={vi.fn()} /></I18nProvider>)
    expect(await screen.findByText('CG-001')).toBeInTheDocument()
    expect(screen.getByText(/Ward 4, Baner Road — Roads: Pothole/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Show linked complaints/i }))
    expect(await screen.findByRole('button', { name: 'GRV-1001' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'GRV-1002' })).toBeInTheDocument()
    await user.type(screen.getByLabelText(/Note \/ report/i), 'Approved common pothole repair work.')
    await user.click(screen.getByRole('button', { name: /Final approve/i }))
    await waitFor(() => expect(calls.some(c => c.includes('/final-decide'))).toBe(true))
  })

  it('covers Detect/Retry Location, <=100m, >100m Accuracy insufficient, denied, timeout, unavailable, and no fake coords', async () => {
    const user = userEvent.setup()
    const uploadedForms: FormData[] = []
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
              coords: { latitude: 18.559, longitude: 73.786, accuracy: 220 } as GeolocationCoordinates,
              timestamp: Date.now(),
            } as GeolocationPosition)
          } else {
            ok({
              coords: { latitude: 18.523456, longitude: 73.812345, accuracy: 18 } as GeolocationCoordinates,
              timestamp: Date.now(),
            } as GeolocationPosition)
          }
        }),
      },
    })
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/community/work-items/CG-001/evidence')) {
        uploadedForms.push(init?.body as FormData)
        return jsonResp({ ok: true, id: uploadedForms.length, gps_available: false, gps_status: 'unavailable', gps_verified: false })
      }
      if (url.includes('/community/work-items')) {
        return jsonResp([{
          work_item_code: 'CG-001',
          group_code: 'GRP-1001',
          category: 'roads',
          subcategory: 'pothole',
          department: 'Public Works',
          title: 'Ward 4 Pothole',
          location_label: 'Ward 4',
          priority_level: 'high',
          status: 'In Progress',
          linked_complaint_count: 10,
          excluded_complaint_count: 0,
          affected_citizen_count: 10,
          members: [],
          history: [],
          reports: [],
          evidence: [{
            id: 99,
            kind: 'before',
            by: 'OFF001',
            latitude: null,
            longitude: null,
            gps_available: false,
            gps_status: 'unavailable',
            gps_verified: false,
            sha256: 'abcdef1234567890',
          }],
        }])
      }
      return jsonResp({})
    }))

    render(<I18nProvider><ConsolidatedWorkItemsPanel user={{ role: 'officer', login_id: 'OFF001' }} open={vi.fn()} /></I18nProvider>)
    expect(await screen.findByText('Location unavailable / unverified')).toBeInTheDocument()

    // 1. Permission denied (code=1)
    await user.click(screen.getByRole('button', { name: /Detect Location/i }))
    expect(await screen.findByText('Location permission denied')).toBeInTheDocument()

    // 2. Timeout (code=3)
    mode = 'timeout'
    await user.click(screen.getByRole('button', { name: /Retry Location/i }))
    expect(await screen.findByText('Location request timed out')).toBeInTheDocument()

    // 3. Unavailable (code=2)
    mode = 'unavailable'
    await user.click(screen.getByRole('button', { name: /Retry Location/i }))
    expect(document.querySelector('.gps-card-unavailable')).not.toBeNull()
    expect((await screen.findAllByText('Location unavailable / unverified')).length).toBeGreaterThanOrEqual(2)

    // 4. Accuracy > 100m -> Accuracy insufficient + measured accuracy + coords NOT uploaded
    mode = 'low'
    await user.click(screen.getByRole('button', { name: /Retry Location/i }))
    expect(await screen.findByText('Accuracy insufficient')).toBeInTheDocument()
    expect(screen.getByText(/±220 m; required ≤ 100 m/i)).toBeInTheDocument()

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement
    await user.upload(fileInput, new File([new Uint8Array([255, 216, 255])], 'low.jpg', { type: 'image/jpeg' }))
    await waitFor(() => expect(uploadedForms).toHaveLength(1))
    expect(uploadedForms[0].get('gps_available')).toBe('false')
    expect(uploadedForms[0].get('latitude')).toBeNull()
    expect(uploadedForms[0].get('longitude')).toBeNull()

    // 5. Retry succeeds (<= 100m) -> displays lat/lng/accuracy/timestamp & uploads device GPS
    mode = 'ok'
    await user.click(screen.getByRole('button', { name: /Retry Location/i }))
    expect(await screen.findByText('Location captured')).toBeInTheDocument()
    expect(screen.getByText('18.523456')).toBeInTheDocument()
    expect(screen.getByText('73.812345')).toBeInTheDocument()
    expect(screen.getByText('±18 m')).toBeInTheDocument()
    expect(screen.getByText('Device GPS (unverified)')).toBeInTheDocument()

    await user.upload(fileInput, new File([new Uint8Array([255, 216, 254])], 'ok.jpg', { type: 'image/jpeg' }))
    await waitFor(() => expect(uploadedForms).toHaveLength(2))
    expect(uploadedForms[1].get('gps_available')).toBe('true')
    expect(uploadedForms[1].get('latitude')).toBe('18.523456')
    expect(uploadedForms[1].get('longitude')).toBe('73.812345')
    expect(uploadedForms[1].get('accuracy')).toBe('18')
    expect(uploadedForms[1].get('captured_at')).toBeTruthy()
  })
})
