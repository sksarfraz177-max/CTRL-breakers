import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { PublicPage } from '../Citizen'
import { HotspotPanel } from '../HotspotMap'
import { I18nProvider } from '../i18n'
import { SAMPLE_META } from './helpers'

function jsonResp(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('Phase 4 Intelligence Upgrade UI', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('filters hotspots by timeframe/category, filters pattern kinds, and submits Admin preventive decision', async () => {
    const user = userEvent.setup()
    const calls: { url: string; method: string; body?: string }[] = []

    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method || 'GET'
      calls.push({ url, method, body: typeof init?.body === 'string' ? init.body : undefined })
      if (url.endsWith('/meta')) return jsonResp(SAMPLE_META)
      if (url.includes('/admin/memory/root-causes/decision')) {
        return jsonResp({ ok: true, id: 1, decision: 'approved', auto_executed: false })
      }
      if (url.includes('/hotspots')) {
        return jsonResp({
          granularity: 'aggregated_zone_only',
          coordinates_exposed: false,
          zones: [{ zone: 'Ward 5', total: 3, open: 2, resolved: 1, breached: 1, intensity: 'high', categories: { water: 2, roads: 1 } }],
        })
      }
      return jsonResp({
        hypothesis_type: 'possible_root_cause',
        estimate_type: 'historical_heuristic',
        hypotheses: [
          {
            pattern_key: 'ward:5|water|leakage',
            locality_key: 'ward:5',
            locality_label: 'Wakad (Ward 5)',
            category: 'water',
            subcategory: 'leakage',
            pattern_kind: 'recurring_incidents_over_time',
            report_count: 2,
            failed_repair_count: 1,
            truth_contradiction_count: 1,
            possible_cause_key: 'aging_pipeline_or_joint_failure',
            preventive_action_key: 'inspect_pressure_valves_and_pipe_joints',
            cross_category_refs: ['GRV-1099'],
            citations: [{ ref: 'GRV-1001', sla_breached: true, failed_repair: true }],
          },
          {
            pattern_key: 'ward:4|electricity|streetlight',
            locality_key: 'ward:4',
            locality_label: 'Baner (Ward 4)',
            category: 'electricity',
            subcategory: 'streetlight',
            pattern_kind: 'single_incident_multiple_reports',
            report_count: 2,
            failed_repair_count: 0,
            truth_contradiction_count: 0,
            possible_cause_key: 'feeder_timer_or_wiring_fault_on_pole_line',
            preventive_action_key: 'inspect_pole_line_insulation_and_timer_box',
            citations: [{ ref: 'GRV-1002' }],
          },
        ],
      })
    }))

    render(
      <I18nProvider>
        <HotspotPanel endpoint="/staff/memory/hotspots" rootCauseEndpoint="/staff/memory/root-causes" canDecide />
      </I18nProvider>
    )

    await waitFor(() => expect(screen.getByText(/Wakad \(Ward 5\)/)).toBeInTheDocument())
    expect(screen.getByText(/Failed repair signals: 1/)).toBeInTheDocument()
    expect(screen.getByText(/Truth contradictions: 1/)).toBeInTheDocument()
    expect(screen.getByText(/GRV-1099/)).toBeInTheDocument()

    // Filter pattern chips to recurring only.
    await user.click(screen.getByRole('button', { name: 'Recurring over time' }))
    expect(screen.getByText(/Wakad \(Ward 5\)/)).toBeInTheDocument()
    expect(screen.queryByText(/Baner \(Ward 4\)/)).not.toBeInTheDocument()

    // Change timeframe -> triggers backend query with days=30.
    await user.selectOptions(screen.getByLabelText('Period'), '30')
    await waitFor(() => expect(calls.some(c => c.url.includes('days=30'))).toBe(true))

    // Submit Admin preventive approval.
    await user.type(screen.getByLabelText(/Review reason/i), 'Schedule valve inspection next week')
    await user.click(screen.getByRole('button', { name: 'Approve Inspection' }))
    await waitFor(() => expect(calls.some(c => c.method === 'POST' && c.url.includes('/root-causes/decision'))).toBe(true))
  })

  it('connects privacy-safe /public/hotspots to PublicPage without exposing root-cause admin controls', async () => {
    const urls: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      urls.push(url)
      if (url.endsWith('/meta')) return jsonResp(SAMPLE_META)
      if (url.includes('/public/hotspots')) {
        return jsonResp({
          granularity: 'aggregated_zone_only',
          coordinates_exposed: false,
          zones: [{ zone: 'Ward 1', total: 2, open: 1, resolved: 1, breached: 0, intensity: 'medium', categories: { water: 2 } }],
        })
      }
      return jsonResp([])
    }))

    render(<I18nProvider><PublicPage /></I18nProvider>)
    await waitFor(() => expect(urls.some(u => u.includes('/public/hotspots'))).toBe(true))
    expect(await screen.findByText(/Ward \/ Area Hotspot Overview/i)).toBeInTheDocument()
    expect(screen.queryByText(/Approve Inspection/i)).not.toBeInTheDocument()
  })
})
