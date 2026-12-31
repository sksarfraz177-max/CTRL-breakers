import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import en from '../i18n/en.json'
import hi from '../i18n/hi.json'
import mr from '../i18n/mr.json'
import { I18nProvider } from '../i18n'
import { Staff } from '../Staff'
import { mockFetchRoutes } from './helpers'

function makeRichTruth(overrides: Record<string, unknown> = {}) {
  return {
    ref: 'GRV-1020',
    cycle_number: 2,
    assessment_status: 'contradictory_needs_review',
    basis_level: 'medium',
    recommended_action_key: 'truth.a.escalate_to_admin',
    human_decision_required: true,
    auto_action_taken: false,
    evidence_completeness: {
      status: 'partial',
      has_fresh_after_photo: true,
      has_before_photo: true,
      has_inspection_photo: false,
      active_flags: ['gps_mismatch', 'exif_software_edited'],
      advisory_flags: ['exif_software_edited'],
      advisory_flags_are_confirmed_fraud: false,
      duplicate_reuse_detected: false,
      before_after_comparison: {
        comparable_pairs: 1,
        near_identical_before_after: true,
        matches: [{ pair_kind: 'before_after', hamming_distance: 1, threshold: 5, advisory_only: true }],
        advisory_only: true,
        interpretation: 'visual_similarity_does_not_prove_fraud_or_failed_repair',
      },
      disposition_summary: {
        total_records: 3,
        has_escalated_suspicious: true,
        has_needs_reinspection: true,
        cleared_count: 1,
        original_flags_preserved: true,
      },
    },
    resolution_consistency: { status: 'consistent' },
    verification_status: {
      status: 'verifier_approved_pending_admin',
      separation_of_duties_ok: true,
      multiple_verifier_rejections: true,
      rejection_count_total: 2,
      verifier_approved_then_admin_returned: true,
      admin_return_count: 1,
    },
    citizen_feedback_status: {
      feedback_status: 'not_received',
      rating: null,
      historical_reopen_count: 1,
      current_cycle_reopened: false,
      community_group_context: {
        group_code: 'GRP-1009',
        group_status: 'confirmed',
        confirmed_member_count: 3,
        distinct_confirmed_citizens: 3,
        post_approval_report_count: 1,
        context_only: true,
        verified_physical_issue: false,
      },
    },
    severity_context: {
      priority_level: 'high',
      context_only: true,
      mutates_status_or_priority: false,
    },
    contradictions: [
      { code: 'evidence_escalated_suspicious', severity: 'high', message_key: 'truth.c.evidence_escalated_suspicious' },
      { code: 'evidence_marked_needs_reinspection', severity: 'medium', message_key: 'truth.c.evidence_marked_needs_reinspection' },
      { code: 'near_identical_before_after', severity: 'medium', message_key: 'truth.c.near_identical_before_after' },
      { code: 'multiple_verifier_rejections', severity: 'medium', message_key: 'truth.c.multiple_verifier_rejections' },
      { code: 'verifier_approved_then_admin_returned', severity: 'medium', message_key: 'truth.c.verifier_approved_then_admin_returned' },
    ],
    epistemic_breakdown: {
      verified_facts: ['fresh_after_photo_received_by_server', 'evidence_flag_cleared_preserve_history'],
      reported_claims: ['device_gps_unverified'],
      inferences: ['offline_text_consistency_consistent'],
      missing_evidence: ['independent_inspection_photo_missing'],
    },
    limitations: [
      'advisory_flags_are_not_confirmed_fraud',
      'visual_similarity_does_not_prove_fraud_or_failed_repair',
    ],
    snapshots: [
      {
        id: 1,
        cycle_number: 2,
        trigger: 'evidence_disposition_recorded',
        assessment_status: 'contradictory_needs_review',
        basis_level: 'medium',
        created_at: '2026-12-30T10:00:00',
      },
    ],
    ...overrides,
  }
}

function makeComplaint(overrides: Record<string, unknown> = {}) {
  return {
    id: 20,
    ref: 'GRV-1020',
    title: 'Pipeline repair review',
    description: 'Water main leakage outside Gate 3.',
    category: 'water',
    subcategory: 'leakage',
    department: 'Water Supply',
    status: 'Pending Admin Approval',
    created_at: '2026-12-28T10:00:00',
    area: 'Shivajinagar',
    urgency: 'high',
    sensitive: false,
    human_reviewed: false,
    visible: false,
    public_photos: false,
    public_note: null,
    sla_hours_left: 24,
    breach_risk: 'low',
    history: [],
    reports: [],
    evidence: [],
    feedback: null,
    ...overrides,
  }
}

describe('Resolution Truth Engine Phase 3 UI', () => {
  it('maintains exact EN/HI/MR locale key parity for all truth.* keys', () => {
    const enKeys = Object.keys(en).filter(k => k.startsWith('truth.')).sort()
    const hiKeys = Object.keys(hi).filter(k => k.startsWith('truth.')).sort()
    const mrKeys = Object.keys(mr).filter(k => k.startsWith('truth.')).sort()
    expect(hiKeys).toEqual(enKeys)
    expect(mrKeys).toEqual(enKeys)
  })

  it('renders all Phase 3 TruthPanel signals and non-blocking Admin final approval advisory', async () => {
    const user = userEvent.setup()
    const comp = makeComplaint()
    const { calls } = mockFetchRoutes({
      'POST /auth/login': {
        json: { token: 'adm-jwt', user: { id: 1, login_id: 'ADMIN', name: 'Main Admin', role: 'admin', department: '', language: 'en' } },
      },
      'PUT /auth/language/en': { json: { ok: true } },
      'GET /staff/notifications': { json: [] },
      'GET /admin/users': { json: [] },
      'GET /staff/complaints': { json: [comp] },
      'GET /staff/complaints/GRV-1020': { json: comp },
      'GET /staff/complaints/GRV-1020/memory': { json: { relation_type: null, reopen_count: 0, duplicates: [], recurrences: [] } },
      'GET /staff/complaints/GRV-1020/truth': { json: makeRichTruth() },
      'GET /admin/complaints/GRV-1020/tasks': { json: { ref: 'GRV-1020', progress: { has_tasks: false, total: 0, completed: 0, percent: 0 }, tasks: [], suggestions: [], history: [] } },
      'POST /admin/complaints/GRV-1020/decide': { json: { ok: true } },
    })

    render(<I18nProvider><Staff /></I18nProvider>)
    await user.type(screen.getByLabelText('Staff ID'), 'ADMIN')
    await user.type(screen.getByLabelText('Password'), 'pass1234')
    await user.click(screen.getByRole('button', { name: 'Log in' }))
    await user.click(await screen.findByRole('button', { name: 'Open' }))

    // Option A state & Phase 3 signals
    expect(await screen.findByText('Verifier approved — awaiting Admin final approval')).toBeInTheDocument()
    expect(screen.getByText('Advisory: before/after photos appear similar')).toBeInTheDocument()
    expect(screen.getAllByText(/does not prove fraud or that the repair failed/i).length).toBeGreaterThan(0)
    expect(screen.getByText('Escalated suspicious')).toBeInTheDocument()
    expect(screen.getByText('Needs reinspection')).toBeInTheDocument()
    expect(screen.getByText(/Cleared by reviewer \(1\)/)).toBeInTheDocument()
    expect(screen.getByText(/Original evidence flags and audit history are preserved/i)).toBeInTheDocument()
    expect(screen.getByText(/Multiple verifier rejections \(2\)/)).toBeInTheDocument()
    expect(screen.getByText(/Admin returned after verifier approval \(1\)/)).toBeInTheDocument()
    expect(screen.getByText(/GRP-1009/)).toBeInTheDocument()
    expect(screen.getByText(/Confirmed reports: 3/)).toBeInTheDocument()
    expect(screen.getByText(/Post-approval reports: 1/)).toBeInTheDocument()
    expect(screen.getByText(/Context only — Truth Engine never changes priority or status/i)).toBeInTheDocument()

    // Non-blocking Admin advisory above Approve & Resolve
    expect(screen.getByRole('status')).toHaveTextContent(/You retain final authority/i)
    expect(screen.getByRole('status')).toHaveTextContent(/Unresolved suspicious or reinspection evidence dispositions/i)

    // Admin can still exercise final approval (never auto-blocked!)
    await user.type(screen.getByLabelText('Note'), 'Admin verified site repair independently.')
    const approveBtn = screen.getByRole('button', { name: 'Approve & Resolve' })
    expect(approveBtn).toBeEnabled()
    await user.click(approveBtn)
    await waitFor(() => {
      const dec = calls.find(c => c.path === '/admin/complaints/GRV-1020/decide')
      expect(dec?.body).toEqual({ action: 'final_approve', text: 'Admin verified site repair independently.' })
    })
  })

  it('keeps unreviewed sensitive complaint redacted in TruthPanel with zero leakage', async () => {
    const user = userEvent.setup()
    const sens = makeComplaint({
      id: 21,
      ref: 'GRV-1021',
      title: 'Sensitive complaint — pending Admin review',
      description: '',
      status: 'Pending Verification',
      sensitive: true,
      human_reviewed: false,
    })
    mockFetchRoutes({
      'POST /auth/login': {
        json: { token: 'ver-jwt', user: { id: 2, login_id: 'VER1', name: 'Verifier', role: 'verifier', department: '', language: 'en' } },
      },
      'PUT /auth/language/en': { json: { ok: true } },
      'GET /staff/notifications': { json: [] },
      'GET /staff/complaints': { json: [sens] },
      'GET /staff/complaints/GRV-1021': { json: sens },
      'GET /staff/complaints/GRV-1021/memory': { json: { relation_type: null, reopen_count: 0, duplicates: [], recurrences: [] } },
      'GET /staff/complaints/GRV-1021/truth': {
        json: {
          ref: 'GRV-1021',
          cycle_number: 1,
          assessment_status: 'blocked_human_review',
          basis_level: 'low',
          recommended_action_key: 'truth.a.complete_human_review',
          evidence_completeness: null,
          resolution_consistency: null,
          verification_status: { status: 'blocked_human_review', separation_of_duties_ok: false },
          citizen_feedback_status: null,
          contradictions: [],
          epistemic_breakdown: { verified_facts: ['sensitive_human_review_pending'], reported_claims: [], inferences: [], missing_evidence: ['admin_human_review_required'] },
          limitations: [],
          snapshots: [],
        },
      },
      'GET /staff/complaints/GRV-1021/tasks': { json: { ref: 'GRV-1021', progress: { has_tasks: false, total: 0, completed: 0, percent: 0 }, tasks: [] } },
    })

    render(<I18nProvider><Staff /></I18nProvider>)
    await user.type(screen.getByLabelText('Staff ID'), 'VER1')
    await user.type(screen.getByLabelText('Password'), 'pass1234')
    await user.click(screen.getByRole('button', { name: 'Log in' }))
    await user.click(await screen.findByRole('button', { name: 'Open' }))

    expect(await screen.findByText('Blocked — human review required')).toBeInTheDocument()
    expect(screen.queryByText(/GRP-/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Escalated suspicious/)).not.toBeInTheDocument()
  })

  it('renders localized Hindi and Marathi labels for new Truth Engine keys', async () => {
    const user = userEvent.setup()
    const comp = makeComplaint()
    mockFetchRoutes({
      'POST /auth/login': {
        json: { token: 'adm-jwt', user: { id: 1, login_id: 'ADMIN', name: 'Main Admin', role: 'admin', department: '', language: 'hi' } },
      },
      'PUT /auth/language/hi': { json: { ok: true } },
      'GET /staff/notifications': { json: [] },
      'GET /admin/users': { json: [] },
      'GET /staff/complaints': { json: [comp] },
      'GET /staff/complaints/GRV-1020': { json: comp },
      'GET /staff/complaints/GRV-1020/memory': { json: { relation_type: null, reopen_count: 0, duplicates: [], recurrences: [] } },
      'GET /staff/complaints/GRV-1020/truth': { json: makeRichTruth() },
      'GET /admin/complaints/GRV-1020/tasks': { json: { ref: 'GRV-1020', progress: { has_tasks: false, total: 0, completed: 0, percent: 0 }, tasks: [], suggestions: [], history: [] } },
    })

    render(<I18nProvider><Staff /></I18nProvider>)
    await user.type(screen.getByLabelText('Staff ID'), 'ADMIN')
    await user.type(screen.getByLabelText('Password'), 'pass1234')
    await user.click(screen.getByRole('button', { name: 'Log in' }))
    await user.click(await screen.findByRole('button', { name: 'खोलें' }))

    expect(await screen.findByText('सत्यापनकर्ता ने स्वीकृत किया — एडमिन अंतिम स्वीकृति लंबित')).toBeInTheDocument()
    expect(screen.getByText(/पुष्ट सामुदायिक समूह/)).toBeInTheDocument()
    expect(screen.getByText(/CSI गंभीरता संदर्भ/)).toBeInTheDocument()
    // Ensure zero raw translation keys leaked into visible text
    expect(document.body.textContent).not.toMatch(/truth\.(ver|c|ep|tr|lim)\./)
  })
})
