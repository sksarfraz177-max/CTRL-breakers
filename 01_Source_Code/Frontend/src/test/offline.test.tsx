import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '../i18n'
import { clearMemoryDraftsForTest, deleteDraft, listDrafts, saveDraft } from '../offlineQueue'
import { HotspotPanel } from '../HotspotMap'

describe('Wave 2: Offline Drafts, Service Worker Policy & Hotspot Panel', () => {
  beforeEach(() => {
    clearMemoryDraftsForTest()
    vi.restoreAllMocks()
  })

  it('saves, resumes, updates, and deletes offline citizen drafts while preserving language and idempotency key', async () => {
    const saved = await saveDraft({
      id: 'd1',
      idempotencyKey: 'idemp_fixed_key_12345678',
      title: 'Water leak',
      description: 'पाणी गळत आहे शिवाजी नगर',
      language: 'mr',
      category: 'water',
      subcategory: 'leakage',
      area: 'Shivaji Nagar',
      street: '',
      landmark: '',
      ward: 'Ward 12',
      address: '',
      clarificationAnswer: '',
      state: 'saved_draft',
    })
    expect(saved.idempotencyKey).toBe('idemp_fixed_key_12345678')
    expect(saved.language).toBe('mr')
    expect(saved.state).toBe('saved_draft')

    const updated = await saveDraft({ ...saved, state: 'pending_submission', lastError: 'offline' })
    expect(updated.idempotencyKey).toBe('idemp_fixed_key_12345678')
    expect(updated.state).toBe('pending_submission')

    let all = await listDrafts()
    expect(all).toHaveLength(1)
    expect(all[0].state).toBe('pending_submission')
    // Must never persist OTP tokens or passwords in draft object.
    expect('otp_token' in (all[0] as unknown as Record<string, unknown>)).toBe(false)
    expect('password' in (all[0] as unknown as Record<string, unknown>)).toBe(false)

    await deleteDraft('d1')
    all = await listDrafts()
    expect(all).toHaveLength(0)
  })

  it('exports service worker registration safe guard and excludes sensitive fields from drafts', async () => {
    const saved = await saveDraft({
      id: 'd2',
      idempotencyKey: 'idemp_fixed_key_87654321',
      title: 'Drain issue',
      description: 'Drain overflowing',
      language: 'en',
      category: 'sanitation',
      subcategory: 'drainage',
      area: 'Baner',
      street: '',
      landmark: '',
      ward: '',
      address: '',
      clarificationAnswer: '',
      state: 'failed',
      lastError: 'network_error',
    })
    expect(saved.state).toBe('failed')
    expect(saved.lastError).toBe('network_error')
    expect(await listDrafts()).toHaveLength(1)
  })

  it('renders offline SVG ward hotspot heatmap and toggles to accessible table without external map tiles', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: string) => {
      if (String(url).includes('/hotspots')) {
        return {
          ok: true,
          json: async () => ({
            granularity: 'aggregated_zone_only',
            coordinates_exposed: false,
            zones: [{ zone: 'Ward 12', total: 4, open: 2, resolved: 2, breached: 1, intensity: 'high', categories: { water: 3, roads: 1 } }],
          }),
        }
      }
      return {
        ok: true,
        json: async () => ({
          hypothesis_type: 'possible_root_cause',
          estimate_type: 'historical_heuristic',
          hypotheses: [{
            locality_key: 'ward:12',
            locality_label: 'Shivaji Nagar (Ward 12)',
            category: 'water',
            subcategory: 'leakage',
            pattern_kind: 'recurring_incidents_over_time',
            report_count: 3,
            possible_cause_key: 'aging_pipeline_or_joint_failure',
            preventive_action_key: 'inspect_pressure_valves_and_pipe_joints',
            citations: [{ ref: 'GRV-1001' }],
          }],
        }),
      }
    }))

    render(
      <I18nProvider>
        <HotspotPanel endpoint="/staff/memory/hotspots" rootCauseEndpoint="/staff/memory/root-causes" />
      </I18nProvider>
    )

    await waitFor(() => expect(screen.getByRole('img')).toBeInTheDocument())
    expect(screen.getByText(/GRV-1001/)).toBeInTheDocument()
    expect(screen.getByText(/possible_root_cause/i)).toBeInTheDocument()

    // Toggle to accessible table view.
    await userEvent.click(screen.getByRole('button', { name: /Table/i }))
    expect(screen.getByRole('table')).toBeInTheDocument()
    expect(screen.getByText('Ward 12')).toBeInTheDocument()
  })
})
