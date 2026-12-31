import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { PolicyManager } from '../PolicyManager'
import { I18nProvider, useT } from '../i18n'
import en from '../i18n/en.json'
import hi from '../i18n/hi.json'
import mr from '../i18n/mr.json'
import { mockFetchRoutes } from './helpers'

const BASE_DOC = {
  categories: {
    water: {
      department: 'Water Supply',
      sla_hours: 48,
      enabled: true,
      generic_keywords: ['water'],
      subcategories: { leakage: { keywords: ['leak'], enabled: true } },
      escalation_tiers: [],
    },
    other: {
      department: 'General Administration',
      sla_hours: 120,
      enabled: true,
      generic_keywords: [],
      subcategories: { general: { keywords: [], enabled: true } },
      escalation_tiers: [],
    },
  },
  urgent_keywords: ['urgent'],
  sensitive_protect_baseline: true,
  extra_sensitive_keywords: [],
}

const POLICIES = [
  {
    id: 3,
    version_number: 3,
    name: 'Scheduled Future Policy',
    description: 'Future rollout',
    status: 'published',
    effective_from: new Date(Date.now() + 7 * 86400_000).toISOString(),
    created_at: '2026-12-01T10:00:00+00:00',
    updated_at: '2026-12-01T10:00:00+00:00',
    created_by: 'ADMIN',
    reviewed_by: 'ADMIN',
    reviewed_at: '2026-12-01T10:05:00+00:00',
    published_at: '2026-12-01T10:10:00+00:00',
    rollback_reason: null,
  },
  {
    id: 2,
    version_number: 2,
    name: 'Draft v2 Parks',
    description: 'Add parks category',
    status: 'draft',
    effective_from: null,
    created_at: '2026-12-02T10:00:00+00:00',
    updated_at: '2026-12-02T10:00:00+00:00',
    created_by: 'ADMIN',
    reviewed_by: null,
    reviewed_at: null,
    published_at: null,
    rollback_reason: null,
  },
  {
    id: 1,
    version_number: 1,
    name: 'Active Policy v1',
    description: 'Current active',
    status: 'published',
    effective_from: '2026-11-01T00:00:00+00:00',
    created_at: '2026-11-01T00:00:00+00:00',
    updated_at: '2026-11-01T00:00:00+00:00',
    created_by: 'ADMIN',
    reviewed_by: 'ADMIN',
    reviewed_at: '2026-11-01T00:00:00+00:00',
    published_at: '2026-11-01T00:00:00+00:00',
    rollback_reason: null,
  },
]

function LangSwitcherWrapper() {
  const { lang, setLang } = useT()
  return (
    <>
      <select aria-label="test-lang" value={lang} onChange={e => setLang(e.target.value as 'en' | 'hi' | 'mr')}>
        <option value="en">EN</option>
        <option value="hi">HI</option>
        <option value="mr">MR</option>
      </select>
      <PolicyManager />
    </>
  )
}

describe('Admin Policy Manager (Phase 2D)', () => {
  it('renders overview metrics, scheduled future badge, and version history', async () => {
    mockFetchRoutes({
      'GET /admin/policies': { json: { active_policy_id: 1, active_version_number: 1, policies: POLICIES } },
      'GET /admin/policies/active': {
        json: {
          source: 'versioned',
          policy_version_id: 1,
          version_number: 1,
          name: 'Active Policy v1',
          effective_from: '2026-11-01T00:00:00+00:00',
        },
      },
    })

    render(<I18nProvider><PolicyManager /></I18nProvider>)
    expect(await screen.findByText('Policy version history')).toBeInTheDocument()
    expect(screen.getAllByText('Active Policy v1').length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText('Draft v2 Parks')).toBeInTheDocument()
    expect(screen.getByText('Scheduled')).toBeInTheDocument()
    expect(screen.getByText('v3')).toBeInTheDocument()
  })

  it('creates a draft, edits a category, saves draft, and locks published versions read-only', async () => {
    const user = userEvent.setup()
    const createdDoc = { ...POLICIES[1], id: 4, version_number: 4, name: 'Civic Draft v4', policy_document: BASE_DOC }
    const { calls } = mockFetchRoutes({
      'GET /admin/policies': { json: { active_policy_id: 1, active_version_number: 1, policies: POLICIES } },
      'GET /admin/policies/active': {
        json: { source: 'versioned', policy_version_id: 1, version_number: 1, name: 'Active Policy v1', effective_from: '2026-11-01T00:00:00+00:00' },
      },
      'POST /admin/policies': { json: createdDoc },
      'GET /admin/policies/4': { json: createdDoc },
      'PUT /admin/policies/4': { json: createdDoc },
      'GET /admin/policies/1': { json: { ...POLICIES[2], policy_document: BASE_DOC } },
    })

    render(<I18nProvider><PolicyManager /></I18nProvider>)
    await screen.findByText('Policy version history')

    // Create draft
    await user.type(screen.getByLabelText('Policy name'), 'Civic Draft v4')
    await user.click(screen.getByRole('button', { name: 'Create draft' }))
    expect(await screen.findByText(/Editing draft v4/)).toBeInTheDocument()

    // Add custom category & save
    await user.type(screen.getByPlaceholderText('e.g. parks'), 'parks')
    await user.click(screen.getByRole('button', { name: 'Add category' }))
    expect(screen.getByText('parks')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save draft' }))
    await waitFor(() => {
      const putCall = calls.find(c => c.method === 'PUT' && c.path === '/admin/policies/4')
      expect(putCall).toBeTruthy()
      const body = putCall?.body as { policy_document: { categories: Record<string, unknown> } }
      expect(body.policy_document.categories.parks).toBeTruthy()
    })

    // Published version is read-only
    await user.click(screen.getByRole('tab', { name: 'Overview & History' }))
    const viewButtons = await screen.findAllByRole('button', { name: 'View' })
    await user.click(viewButtons[1]) // v1 published
    expect(await screen.findByText(/Viewing read-only v1/)).toBeInTheDocument()
    expect(screen.getByText(/read-only/i, { selector: 'p.note' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save draft' })).not.toBeInTheDocument()
  })

  it('displays policy change visualizer diff and database-backed impact stats', async () => {
    const user = userEvent.setup()
    mockFetchRoutes({
      'GET /admin/policies': { json: { active_policy_id: 1, active_version_number: 1, policies: POLICIES } },
      'GET /admin/policies/active': {
        json: { source: 'versioned', policy_version_id: 1, version_number: 1, name: 'Active Policy v1', effective_from: '2026-11-01T00:00:00+00:00' },
      },
      'GET /admin/policies/2': { json: { ...POLICIES[1], policy_document: BASE_DOC } },
      'GET /admin/policies/2/diff': {
        json: {
          policy_id: 2,
          version_number: 2,
          compared_against: { source: 'versioned', policy_id: 1, version_number: 1 },
          diff: {
            valid: true,
            changes: [
              {
                path: 'categories.water.sla_hours',
                area: 'sla',
                change_type: 'modified',
                previous: 48,
                new: 36,
                explanation: "Category 'water' SLA changed from 48h to 36h (-12h).",
              },
              {
                path: 'categories.parks',
                area: 'category',
                change_type: 'added',
                previous: null,
                new: { department: 'Parks', sla_hours: 96, enabled: true },
                explanation: "Added category 'parks'.",
              },
            ],
            summary: { total: 2, added: 1, removed: 0, modified: 1 },
          },
          impact: {
            totals: {
              affected_categories: 2,
              total_complaints: 14,
              pending_complaints: 6,
              recent_complaints: 4,
              assigned_officers: 3,
              potentially_affected_by_sla: 6,
              potentially_affected_by_department: 0,
            },
            by_category: [
              {
                category: 'water',
                total_complaints: 14,
                pending_complaints: 6,
                recent_complaints: 4,
                assigned_officers: 3,
                potentially_affected_by_sla: 6,
                potentially_affected_by_department: 0,
              },
            ],
          },
        },
      },
    })

    render(<I18nProvider><PolicyManager /></I18nProvider>)
    await screen.findByText('Policy version history')
    const diffButtons = screen.getAllByRole('button', { name: 'Change Visualizer' })
    await user.click(diffButtons[1]) // Row for v2
    expect(await screen.findByText('Policy change visualizer (v2)')).toBeInTheDocument()
    expect(screen.getByText('categories.water.sla_hours')).toBeInTheDocument()
    expect(screen.getByText('48')).toBeInTheDocument()
    expect(screen.getByText('36')).toBeInTheDocument()
    expect(screen.getByText(/Existing complaints retain their original handling/)).toBeInTheDocument()
    expect(screen.getAllByText('14').length).toBeGreaterThanOrEqual(1)
  })

  it('blocks publish on critical conflict with no bypass and requires acknowledgement for high conflict', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)

    const inReviewPolicy = { ...POLICIES[1], id: 2, status: 'in_review' as const }
    const { calls } = mockFetchRoutes({
      'GET /admin/policies': { json: { active_policy_id: 1, active_version_number: 1, policies: [inReviewPolicy] } },
      'GET /admin/policies/active': {
        json: { source: 'versioned', policy_version_id: 1, version_number: 1, name: 'Active Policy v1', effective_from: '2026-11-01T00:00:00+00:00' },
      },
      'GET /admin/policies/2': { json: { ...inReviewPolicy, policy_document: BASE_DOC } },
      'GET /admin/policies/2/conflicts': {
        json: {
          policy_id: 2,
          version_number: 2,
          conflicts: [
            {
              code: 'duplicate_keyword_cross_category',
              severity: 'high',
              path: 'keywords.pipe',
              details: { keyword: 'pipe', categories: ['water', 'sanitation'] },
              reason_key: 'policy.conflict.reason.duplicate_keyword_cross_category',
              suggestion_key: 'policy.conflict.suggest.duplicate_keyword_cross_category',
              blocking: true,
            },
          ],
          summary: { total: 1, blocking_count: 1, by_severity: { critical: 0, high: 1, medium: 0, warning: 0 }, can_publish: false },
        },
      },
      'POST /admin/policies/2/publish': { json: { policy: { ...inReviewPolicy, status: 'published' }, superseded_ids: [1], conflict_summary: { can_publish: true } } },
    })

    render(<I18nProvider><PolicyManager /></I18nProvider>)
    await screen.findByText('Draft v2 Parks')
    await user.click(screen.getAllByRole('button', { name: 'Conflicts & Review' })[0])

    const publishBtn = await screen.findByRole('button', { name: 'Publish policy' })
    expect(publishBtn).toBeDisabled()

    await user.click(screen.getByRole('checkbox', { name: 'I acknowledge this high-severity conflict' }))
    await user.type(screen.getByLabelText('Acknowledgement reason (min. 5 characters)'), 'Reviewed by department heads')
    expect(publishBtn).toBeEnabled()

    await user.click(publishBtn)
    await waitFor(() => {
      const pubCall = calls.find(c => c.method === 'POST' && c.path === '/admin/policies/2/publish')
      expect(pubCall).toBeTruthy()
      const body = pubCall?.body as { acknowledgements: Array<{ code: string; path: string; reason: string }> }
      expect(body.acknowledgements).toEqual([
        { code: 'duplicate_keyword_cross_category', path: 'keywords.pipe', reason: 'Reviewed by department heads' },
      ])
    })

    // Critical conflict case: never has bypass checkbox and stays disabled
    cleanup()
    vi.restoreAllMocks()
    mockFetchRoutes({
      'GET /admin/policies': { json: { active_policy_id: 1, active_version_number: 1, policies: [inReviewPolicy] } },
      'GET /admin/policies/active': {
        json: { source: 'versioned', policy_version_id: 1, version_number: 1, name: 'Active Policy v1', effective_from: '2026-11-01T00:00:00+00:00' },
      },
      'GET /admin/policies/2': { json: { ...inReviewPolicy, policy_document: BASE_DOC } },
      'GET /admin/policies/2/conflicts': {
        json: {
          policy_id: 2,
          version_number: 2,
          conflicts: [
            {
              code: 'invalid_sla_value',
              severity: 'critical',
              path: 'categories.water.sla_hours',
              details: { value: 0 },
              reason_key: 'policy.conflict.reason.invalid_sla_value',
              suggestion_key: 'policy.conflict.suggest.invalid_sla_value',
              blocking: true,
            },
          ],
          summary: { total: 1, blocking_count: 1, by_severity: { critical: 1, high: 0, medium: 0, warning: 0 }, can_publish: false },
        },
      },
    })

    render(<I18nProvider><PolicyManager /></I18nProvider>)
    await screen.findByText('Draft v2 Parks')
    await user.click(screen.getAllByRole('button', { name: 'Conflicts & Review' })[0])
    expect(await screen.findByText('No bypass allowed (critical)')).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: 'I acknowledge this high-severity conflict' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Publish policy' })).toBeDisabled()
  })

  it('maintains exact EN/HI/MR key parity and switches Policy Manager language cleanly', async () => {
    expect(Object.keys(en).sort()).toEqual(Object.keys(hi).sort())
    expect(Object.keys(en).sort()).toEqual(Object.keys(mr).sort())
    expect(en['e.policy_managed_sla']).toBeTruthy()
    expect(hi['e.policy_managed_sla']).toBeTruthy()
    expect(mr['e.policy_managed_sla']).toBeTruthy()

    const user = userEvent.setup()
    mockFetchRoutes({
      'GET /admin/policies': { json: { active_policy_id: null, active_version_number: null, policies: [] } },
      'GET /admin/policies/active': { json: { source: 'baseline_fallback', policy_version_id: null, version_number: null, name: 'Catalog Baseline', effective_from: null } },
    })

    render(<I18nProvider><LangSwitcherWrapper /></I18nProvider>)
    expect(await screen.findByText('Policy version history')).toBeInTheDocument()

    await user.selectOptions(screen.getByLabelText('test-lang'), 'hi')
    expect(await screen.findByText('नीति संस्करण इतिहास')).toBeInTheDocument()

    await user.selectOptions(screen.getByLabelText('test-lang'), 'mr')
    expect(await screen.findByText('धोरण आवृत्ती इतिहास')).toBeInTheDocument()
  })

  it('displays backend error when a workflow action fails with HTTP 409', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const draft = POLICIES[1]
    mockFetchRoutes({
      'GET /admin/policies': { json: { active_policy_id: 1, active_version_number: 1, policies: [draft] } },
      'GET /admin/policies/active': {
        json: { source: 'versioned', policy_version_id: 1, version_number: 1, name: 'Active Policy v1', effective_from: '2026-11-01T00:00:00+00:00' },
      },
      'GET /admin/policies/2': { json: { ...draft, policy_document: BASE_DOC } },
      'GET /admin/policies/2/conflicts': {
        json: { policy_id: 2, version_number: 2, conflicts: [], summary: { total: 0, blocking_count: 0, by_severity: { critical: 0, high: 0, medium: 0, warning: 0 }, can_publish: true } },
      },
      'POST /admin/policies/2/submit-review': { status: 409, json: { detail: 'invalid_status' } },
    })

    render(<I18nProvider><PolicyManager /></I18nProvider>)
    await screen.findByText('Draft v2 Parks')
    await user.click(screen.getAllByRole('button', { name: 'Conflicts & Review' })[0])
    await user.click(await screen.findByRole('button', { name: 'Submit for review' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("This action is not allowed for the policy's current status.")
  })

  it('preserves structured HTTP 409 conflict details and renders them inline on publish failure', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const inReview = { ...POLICIES[1], id: 2, status: 'in_review' as const }
    mockFetchRoutes({
      'GET /admin/policies': { json: { active_policy_id: 1, active_version_number: 1, policies: [inReview] } },
      'GET /admin/policies/active': {
        json: { source: 'versioned', policy_version_id: 1, version_number: 1, name: 'Active Policy v1', effective_from: '2026-11-01T00:00:00+00:00' },
      },
      'GET /admin/policies/2': { json: { ...inReview, policy_document: BASE_DOC } },
      'GET /admin/policies/2/conflicts': {
        json: { policy_id: 2, version_number: 2, conflicts: [], summary: { total: 0, blocking_count: 0, by_severity: { critical: 0, high: 0, medium: 0, warning: 0 }, can_publish: true } },
      },
      'POST /admin/policies/2/publish': {
        status: 409,
        json: {
          detail: {
            error: 'policy_conflicts_blocking',
            summary: { total: 1, blocking_count: 1, by_severity: { critical: 1, high: 0, medium: 0, warning: 0 }, can_publish: false },
            conflicts: [
              {
                code: 'invalid_sla_value',
                severity: 'critical',
                path: 'categories.water.sla_hours',
                details: { value: 0 },
                reason_key: 'policy.conflict.reason.invalid_sla_value',
                suggestion_key: 'policy.conflict.suggest.invalid_sla_value',
                blocking: true,
              },
            ],
          },
        },
      },
    })

    render(<I18nProvider><PolicyManager /></I18nProvider>)
    await screen.findByText('Draft v2 Parks')
    await user.click(screen.getAllByRole('button', { name: 'Conflicts & Review' })[0])
    await user.click(await screen.findByRole('button', { name: 'Publish policy' }))
    expect(await screen.findByText('categories.water.sla_hours')).toBeInTheDocument()
    expect(screen.getByText(/SLA hours must be a whole number between 1 and 2160/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Refresh conflicts' })).toBeInTheDocument()
  })

  it('localizes policy diff explanations in Hindi and Marathi using explanation_key', async () => {
    const user = userEvent.setup()
    mockFetchRoutes({
      'GET /admin/policies': { json: { active_policy_id: 1, active_version_number: 1, policies: POLICIES } },
      'GET /admin/policies/active': {
        json: { source: 'versioned', policy_version_id: 1, version_number: 1, name: 'Active Policy v1', effective_from: '2026-11-01T00:00:00+00:00' },
      },
      'GET /admin/policies/2/diff': {
        json: {
          policy_id: 2,
          version_number: 2,
          compared_against: { source: 'versioned', policy_id: 1, version_number: 1 },
          diff: {
            valid: true,
            changes: [
              {
                path: 'categories.water.sla_hours',
                area: 'sla',
                change_type: 'modified',
                previous: 48,
                new: 36,
                explanation: "Category 'water' SLA changed from 48h to 36h (-12h).",
                explanation_key: 'policy.diff.explain.sla_changed_delta',
                explanation_params: { category: 'water', previous: 48, new: 36, delta: '-12' },
              },
            ],
            summary: { total: 1, added: 0, removed: 0, modified: 1 },
          },
          impact: null,
        },
      },
    })

    render(<I18nProvider><LangSwitcherWrapper /></I18nProvider>)
    await screen.findByText('Policy version history')
    await user.click(screen.getAllByRole('button', { name: 'Change Visualizer' })[1])
    expect(await screen.findByText("Category 'water' SLA changed from 48h to 36h (-12h).")).toBeInTheDocument()

    await user.selectOptions(screen.getByLabelText('test-lang'), 'hi')
    expect(await screen.findByText("श्रेणी 'water' का SLA 48 घंटे से बदलकर 36 घंटे (-12 घंटे) किया गया।")).toBeInTheDocument()

    await user.selectOptions(screen.getByLabelText('test-lang'), 'mr')
    expect(await screen.findByText("श्रेणी 'water' चा SLA 48 तासांवरून 36 तास (-12 तास) केला गेला.")).toBeInTheDocument()
  })
})
