import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { I18nProvider } from '../i18n'
import { Staff } from '../Staff'
import { mockFetchRoutes } from './helpers'

const TRUTH_STUB = {
  cycle_number: 1,
  assessment_status: 'supported_pending_verification',
  basis_level: 'medium',
  recommended_action_key: 'truth.a.await_verifier_review',
  evidence_completeness: { status: 'complete', has_fresh_after_photo: true, has_before_photo: true, has_inspection_photo: false, active_flags: [] },
  resolution_consistency: { status: 'consistent' },
  verification_status: { status: 'pending_review', separation_of_duties_ok: true },
  citizen_feedback_status: { feedback_status: 'not_received', historical_reopen_count: 0, current_cycle_reopened: false },
  contradictions: [],
  epistemic_breakdown: { verified_facts: [], reported_claims: [], inferences: [], missing_evidence: [] },
  limitations: [],
  snapshots: [],
}

function makeComplaint(overrides: Record<string, unknown> = {}) {
  return {
    id: 2,
    ref: 'GRV-1002',
    title: 'Large pothole on Baner Road',
    description: 'Deep pothole near City School.',
    category: 'roads',
    subcategory: 'pothole',
    department: 'Public Works',
    status: 'Assigned',
    created_at: '2026-12-06T10:00:00',
    area: 'Baner',
    urgency: 'medium',
    sensitive: false,
    human_reviewed: false,
    visible: false,
    public_photos: false,
    public_note: null,
    sla_hours_left: 48,
    breach_risk: 'low',
    history: [],
    reports: [],
    evidence: [],
    feedback: null,
    ...overrides,
  }
}

async function loginAs(user: ReturnType<typeof userEvent.setup>, id: string, pw: string) {
  render(<I18nProvider><Staff /></I18nProvider>)
  await user.type(screen.getByLabelText('Staff ID'), id)
  await user.type(screen.getByLabelText('Password'), pw)
  await user.click(screen.getByRole('button', { name: 'Log in' }))
}

describe('Staff Portals (Officer, Verifier, Admin)', () => {
  it('supports Officer workflow: start assigned complaint and submit progress update', async () => {
    const user = userEvent.setup()
    let complaint = makeComplaint({ status: 'Assigned' })
    const { calls } = mockFetchRoutes({
      'POST /auth/login': {
        json: { token: 'off-jwt', user: { id: 3, login_id: 'OFF002', name: 'Sneha Patil', role: 'officer', department: 'Public Works', language: 'en' } },
      },
      'PUT /auth/language/en': { json: { ok: true } },
      'GET /staff/notifications': { json: [] },
      'GET /staff/complaints': () => ({ json: [complaint] }),
      'GET /staff/complaints/GRV-1002': () => ({ json: complaint }),
      'GET /staff/complaints/GRV-1002/memory': { json: { relation_type: null, reopen_count: 0, duplicates: [], recurrences: [] } },
      'GET /staff/complaints/GRV-1002/truth': { json: TRUTH_STUB },
      'GET /staff/complaints/GRV-1002/tasks': { json: { ref: 'GRV-1002', progress: { has_tasks: false, total: 0, completed: 0, percent: 0 }, tasks: [] } },
      'POST /officer/GRV-1002/start': () => {
        complaint = { ...complaint, status: 'In Progress' }
        return { json: { ok: true } }
      },
      'POST /officer/GRV-1002/progress': { json: { ok: true } },
    })

    await loginAs(user, 'OFF002', 'test-off-pass')
    expect(await screen.findByText('Large pothole on Baner Road')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Open' }))

    await user.click(await screen.findByRole('button', { name: 'Start work' }))
    expect(await screen.findByLabelText('Work report')).toBeInTheDocument()

    await user.type(screen.getByLabelText('Work report'), 'Cold-mix patch crew dispatched to site.')
    await user.click(screen.getByRole('button', { name: 'Add progress update' }))

    await waitFor(() => {
      const progressCall = calls.find(c => c.path === '/officer/GRV-1002/progress')
      expect(progressCall?.headers.Authorization).toBe('Bearer off-jwt')
      expect(progressCall?.body).toEqual({ text: 'Cold-mix patch crew dispatched to site.' })
    })
  })

  it('blocks Verifier inspection on unreviewed sensitive cases and approves verified resolutions', async () => {
    const user = userEvent.setup()
    const sensitive = makeComplaint({
      id: 7,
      ref: 'GRV-1007',
      title: 'Sensitive unreviewed case',
      status: 'Pending Verification',
      sensitive: true,
      human_reviewed: false,
    })
    const awaiting = makeComplaint({
      id: 4,
      ref: 'GRV-1004',
      title: 'Drainage blockage cleared',
      category: 'sanitation',
      subcategory: 'drainage',
      department: 'Sanitation',
      status: 'Resolution Under Verification',
    })
    const { calls } = mockFetchRoutes({
      'POST /auth/login': {
        json: { token: 'ver-jwt', user: { id: 2, login_id: 'VER001', name: 'Rohan Verifier', role: 'verifier', department: '', language: 'en' } },
      },
      'PUT /auth/language/en': { json: { ok: true } },
      'GET /staff/notifications': { json: [] },
      'GET /staff/complaints': { json: [sensitive, awaiting] },
      'GET /staff/complaints/GRV-1007': { json: sensitive },
      'GET /staff/complaints/GRV-1007/memory': { json: { relation_type: null, reopen_count: 0, duplicates: [], recurrences: [] } },
      'GET /staff/complaints/GRV-1007/truth': { json: { ...TRUTH_STUB, assessment_status: 'blocked_human_review' } },
      'GET /staff/complaints/GRV-1007/tasks': { json: { ref: 'GRV-1007', progress: { has_tasks: false, total: 0, completed: 0, percent: 0 }, tasks: [] } },
      'GET /staff/complaints/GRV-1004': { json: awaiting },
      'GET /staff/complaints/GRV-1004/memory': { json: { relation_type: null, reopen_count: 0, duplicates: [], recurrences: [] } },
      'GET /staff/complaints/GRV-1004/truth': { json: TRUTH_STUB },
      'GET /staff/complaints/GRV-1004/tasks': { json: { ref: 'GRV-1004', progress: { has_tasks: false, total: 0, completed: 0, percent: 0 }, tasks: [] } },
      'POST /verifier/GRV-1004/review': { json: { ok: true } },
    })

    await loginAs(user, 'VER001', 'test-ver-pass')
    const openBtns = await screen.findAllByRole('button', { name: 'Open' })
    expect(openBtns).toHaveLength(2)

    // Open unreviewed sensitive complaint -> inspection buttons are blocked.
    await user.click(openBtns[0])
    expect(await screen.findByText(/Mandatory Main Admin human review is required/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Verified genuine' })).not.toBeInTheDocument()

    // Go back and approve resolution on GRV-1004.
    await user.click(screen.getByRole('button', { name: 'Back' }))
    const nextOpenBtns = await screen.findAllByRole('button', { name: 'Open' })
    await user.click(nextOpenBtns[1])

    await user.type(await screen.findByLabelText('Note'), 'Verified clean drain flow on site.')
    await user.click(screen.getByRole('button', { name: 'Approve resolution' }))

    await waitFor(() => {
      const reviewCall = calls.find(c => c.path === '/verifier/GRV-1004/review')
      expect(reviewCall?.headers.Authorization).toBe('Bearer ver-jwt')
      expect(reviewCall?.body).toEqual({ approve: true, quality: 3, text: 'Verified clean drain flow on site.' })
    })
  })

  it('enforces Admin visibility controls individually and blocks publishing unreviewed sensitive cases', async () => {
    const user = userEvent.setup()
    let resolved: Record<string, unknown> = makeComplaint({
      id: 8,
      ref: 'GRV-1008',
      title: 'Pipeline repaired at Gate 2',
      category: 'water',
      subcategory: 'leakage',
      department: 'Water Supply',
      status: 'Resolved',
      visible: false,
    })
    const sensitive = makeComplaint({
      id: 7,
      ref: 'GRV-1007',
      title: 'Bribe allegation',
      status: 'Pending Verification',
      sensitive: true,
      human_reviewed: false,
    })
    const { calls } = mockFetchRoutes({
      'POST /auth/login': {
        json: { token: 'adm-jwt', user: { id: 1, login_id: 'ADMIN', name: 'Main Admin', role: 'admin', department: '', language: 'en' } },
      },
      'PUT /auth/language/en': { json: { ok: true } },
      'GET /staff/notifications': { json: [] },
      'GET /admin/users': { json: [] },
      'GET /staff/complaints': () => ({ json: [resolved, sensitive] }),
      'GET /staff/complaints/GRV-1008': () => ({ json: resolved }),
      'GET /staff/complaints/GRV-1008/memory': { json: { relation_type: null, reopen_count: 0, duplicates: [], recurrences: [] } },
      'GET /staff/complaints/GRV-1008/truth': { json: TRUTH_STUB },
      'GET /admin/complaints/GRV-1008/tasks': { json: { ref: 'GRV-1008', progress: { has_tasks: false, total: 0, completed: 0, percent: 0 }, tasks: [], suggestions: [], history: [] } },
      'GET /admin/complaints/GRV-1007/tasks': { json: { ref: 'GRV-1007', progress: { has_tasks: false, total: 0, completed: 0, percent: 0 }, tasks: [], suggestions: [], history: [] } },
      'GET /admin/coordination/departments': { json: [] },
      'GET /staff/complaints/GRV-1007': { json: sensitive },
      'GET /staff/complaints/GRV-1007/memory': { json: { relation_type: null, reopen_count: 0, duplicates: [], recurrences: [] } },
      'GET /staff/complaints/GRV-1007/truth': { json: { ...TRUTH_STUB, assessment_status: 'blocked_human_review' } },
      'POST /admin/visibility': call => {
        const body = call.body as { visible: boolean; public_photos: boolean; public_note: string | null }
        resolved = { ...resolved, visible: body.visible, public_photos: body.public_photos, public_note: body.public_note }
        return { json: { ok: true } }
      },
    })

    await loginAs(user, 'ADMIN', 'test-adm-pass')
    const openBtns = await screen.findAllByRole('button', { name: 'Open' })
    await user.click(openBtns[0])

    // Publish GRV-1008 individually with note and photos.
    await user.type(await screen.findByLabelText('Public resolution note'), 'Joint replaced and pressure tested.')
    await user.click(screen.getByRole('checkbox', { name: /Include photos/i }))
    await user.click(screen.getByRole('button', { name: 'Publish' }))

    await waitFor(() => {
      const visCall = calls.find(c => c.path === '/admin/visibility')
      expect(visCall?.headers.Authorization).toBe('Bearer adm-jwt')
      expect(visCall?.body).toEqual({
        ids: [8],
        visible: true,
        public_photos: true,
        public_note: 'Joint replaced and pressure tested.',
      })
    })

    // Return and open unreviewed sensitive complaint -> Publish button must be disabled.
    await user.click(screen.getByRole('button', { name: 'Back' }))
    const nextOpenBtns = await screen.findAllByRole('button', { name: 'Open' })
    await user.click(nextOpenBtns[1])

    expect(await screen.findByText(/Mandatory Main Admin human review is required/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Publish' })).toBeDisabled()
  })

  it('shows Admin final approval controls on Pending Admin Approval and disables public photos before Resolved', async () => {
    const user = userEvent.setup()
    const pendingAdmin = makeComplaint({
      id: 11,
      ref: 'GRV-1011',
      title: 'Valve repair verified by IVO',
      status: 'Pending Admin Approval',
      visible: false,
      public_photos: false,
    })
    const { calls } = mockFetchRoutes({
      'POST /auth/login': {
        json: { token: 'adm-jwt', user: { id: 1, login_id: 'ADMIN', name: 'Main Admin', role: 'admin', department: '', language: 'en' } },
      },
      'PUT /auth/language/en': { json: { ok: true } },
      'GET /staff/notifications': { json: [] },
      'GET /admin/users': { json: [] },
      'GET /staff/complaints': () => ({ json: [pendingAdmin] }),
      'GET /staff/complaints/GRV-1011': () => ({ json: pendingAdmin }),
      'GET /staff/complaints/GRV-1011/memory': { json: { relation_type: null, reopen_count: 0, duplicates: [], recurrences: [] } },
      'GET /staff/complaints/GRV-1011/truth': { json: TRUTH_STUB },
      'GET /admin/complaints/GRV-1011/tasks': { json: { ref: 'GRV-1011', progress: { has_tasks: false, total: 0, completed: 0, percent: 0 }, tasks: [], suggestions: [], history: [] } },
      'POST /admin/complaints/GRV-1011/decide': { json: { ok: true } },
    })

    await loginAs(user, 'ADMIN', 'test-adm-pass')
    await user.click(await screen.findByRole('button', { name: 'Open' }))

    // Public photos checkbox is disabled until Resolved.
    expect(await screen.findByRole('checkbox', { name: /Include photos/i })).toBeDisabled()
    expect(screen.getByText(/only be enabled after the complaint is Resolved/i)).toBeInTheDocument()

    // Admin actions available and require note >= 5 chars.
    expect(screen.getByRole('button', { name: 'Approve & Resolve' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Return for rework' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Send for re-inspection' })).toBeDisabled()

    await user.type(screen.getByLabelText('Note'), 'Final review complete and approved.')
    await user.click(screen.getByRole('button', { name: 'Approve & Resolve' }))

    await waitFor(() => {
      const decideCall = calls.find(c => c.path === '/admin/complaints/GRV-1011/decide')
      expect(decideCall?.body).toEqual({
        action: 'final_approve',
        text: 'Final review complete and approved.',
      })
    })
  })
})
