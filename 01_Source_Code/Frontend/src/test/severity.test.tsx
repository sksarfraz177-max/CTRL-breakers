import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { CitizenAuth } from '../CitizenAuth'
import { I18nProvider } from '../i18n'
import { SeverityPanel } from '../SeverityPanel'

function jsonResp(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('Civic Severity Intelligence UI', () => {
  it('shows factors, unknown fields, audit history, and Admin override with mandatory reason', async () => {
    const user = userEvent.setup()
    let level = 'medium'
    let overrideBody: Record<string, unknown> | null = null

    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/override')) {
        overrideBody = JSON.parse(String(init?.body || '{}'))
        level = String(overrideBody!.priority_level)
        return jsonResp({ ok: true })
      }
      if (url.includes('/severity/complaints/GRV-1001')) {
        return jsonResp({
          ref: 'GRV-1001',
          redacted: false,
          priority_level: level,
          severity_score: 32,
          source: overrideBody ? 'admin_override' : 'auto_engine',
          trigger: overrideBody ? 'admin_override' : 'intake',
          factors: {
            public_safety: { score: 0, status: 'no_explicit_hazard', critical_hazard_rule: false },
            essential_services: { score: 12, critical_facility: false },
            public_impact: { score: 0, indicators: 'unknown' },
            duration: { score: 0, reported_duration: 'unknown' },
            community_voice: { score: 0, confirmed_distinct_citizens: 1, suggested_reports_excluded: 2 },
            sla: { score: 0, status: 'on_track', active_escalations: 0 },
          },
          reasons: ['essential_water_disruption'],
          unknown_fields: ['public_impact', 'duration'],
          override_reason: overrideBody ? String(overrideBody.reason) : null,
          can_override: true,
          history: [{
            id: 1,
            priority_level: level,
            previous_priority: 'medium',
            source: overrideBody ? 'admin_override' : 'auto_engine',
            trigger: overrideBody ? 'admin_override' : 'intake',
            actor: overrideBody ? 'ADMIN' : 'system',
            override_reason: overrideBody ? String(overrideBody.reason) : null,
            created_at: '2026-12-30T10:00:00',
          }],
        })
      }
      return jsonResp({})
    }))

    render(<I18nProvider><SeverityPanel complaintRef="GRV-1001" user={{ role: 'admin' }} /></I18nProvider>)
    expect(await screen.findByText('Civic Severity Intelligence (Priority)')).toBeInTheDocument()
    expect(screen.getByText(/Missing facts marked unknown/i)).toBeInTheDocument()
    expect(screen.getByText(/confirmed distinct: 1, suggested excluded: 2/i)).toBeInTheDocument()

    await user.selectOptions(screen.getByLabelText('Override priority'), 'critical')
    await user.type(screen.getByLabelText('Mandatory override reason'), 'High pedestrian volume near site')
    await user.click(screen.getByRole('button', { name: 'Apply override' }))

    await waitFor(() => expect(overrideBody).toEqual({ priority_level: 'critical', reason: 'High pedestrian volume near site' }))
    expect(await screen.findByText(/Active Admin override reason/i)).toBeInTheDocument()
  })

  it('keeps Officer view read-only and displays citizen-safe priority in Citizen Dashboard', async () => {
    const user = userEvent.setup()
    sessionStorage.setItem('citizen_token', 'tok-sev')
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/severity/complaints/GRV-1001')) {
        return jsonResp({
          ref: 'GRV-1001',
          redacted: false,
          priority_level: 'high',
          severity_score: 48,
          source: 'auto_engine',
          factors: {},
          reasons: ['essential_water_disruption', 'critical_facility_affected'],
          unknown_fields: [],
          can_override: false,
          history: [],
        })
      }
      if (url.endsWith('/citizen/me')) {
        return jsonResp({ citizen_code: 'CIT-1001', login_id: 'sev_cit', phone_masked: '******1001' })
      }
      if (url.endsWith('/citizen/complaints/GRV-1001')) {
        return jsonResp({
          ref: 'GRV-1001',
          title: 'Water outage near school',
          description: 'No water supply',
          category: 'water',
          subcategory: 'no_supply',
          department: 'Water Supply',
          area: 'Baner',
          status: 'Pending Verification',
          created_at: '2026-12-30T10:00:00',
          history: [{ status: 'Pending Verification', at: '2026-12-30T10:00:00' }],
          priority_summary: {
            level: 'high',
            reasons: ['essential_water_disruption', 'critical_facility_affected'],
            redacted: false,
          },
        })
      }
      if (url.endsWith('/citizen/complaints')) {
        return jsonResp([{
          ref: 'GRV-1001',
          title: 'Water outage near school',
          category: 'water',
          subcategory: 'no_supply',
          department: 'Water Supply',
          area: 'Baner',
          status: 'Pending Verification',
          created_at: '2026-12-30T10:00:00',
          priority_summary: { level: 'high', reasons: ['essential_water_disruption', 'critical_facility_affected'], redacted: false },
        }])
      }
      return jsonResp({})
    }))

    const { unmount } = render(<I18nProvider><SeverityPanel complaintRef="GRV-1001" user={{ role: 'officer' }} /></I18nProvider>)
    expect(await screen.findByText('High')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Apply override' })).not.toBeInTheDocument()
    unmount()

    render(<I18nProvider><CitizenAuth /></I18nProvider>)
    await user.click(await screen.findByRole('button', { name: 'View details' }))

    expect(await screen.findByText(/Priority/i)).toBeInTheDocument()
    expect(screen.getByText(/Drinking water disruption/)).toBeInTheDocument()
    expect(screen.getByText(/Near school \/ hospital/)).toBeInTheDocument()
    expect(screen.queryByText(/48 \/ 100/)).not.toBeInTheDocument()
    sessionStorage.removeItem('citizen_token')
  })
})
