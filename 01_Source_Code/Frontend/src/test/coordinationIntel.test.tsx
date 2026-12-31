import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { CoordinationIntel } from '../CoordinationIntel'
import { I18nProvider } from '../i18n'
import en from '../i18n/en.json'
import hi from '../i18n/hi.json'
import mr from '../i18n/mr.json'
import { mockFetchRoutes } from './helpers'

describe('Coordination Intelligence Dashboard (Phase 3B)', () => {
  it('renders active loops, overdue tasks, bottlenecks, and records an audited admin decision', async () => {
    const user = userEvent.setup()
    const { calls } = mockFetchRoutes({
      'GET /admin/coordination/intelligence': {
        json: {
          summary: {
            active_loops: 1,
            overdue_tasks: 1,
            at_risk_tasks: 0,
            blocked_tasks: 1,
            stalled_complaints: 0,
            bottlenecks: 1,
            recommendations: 1,
          },
          loops: [
            {
              dedup_key: 'ping_pong_department_handoff:1:task-1',
              loop_detected: true,
              loop_type: 'ping_pong_department_handoff',
              severity: 'high',
              ref: 'GRV-1001',
              departments_involved: ['Water Supply', 'Public Works'],
              handoff_history: [{ action: 'reassigned' }, { action: 'reassigned' }],
              reason_key: 'coord.intel.loop.ping_pong_department_handoff',
              recommended_action_key: 'coord.intel.rec.admin_intervention',
              auto_action_taken: false,
            },
          ],
          overdue_tasks: [
            {
              dedup_key: 'task:overdue:1',
              task_id: 1,
              ref: 'GRV-1001',
              department: 'Water Supply',
              sla_due: '2026-12-29T10:00:00',
            },
          ],
          at_risk_tasks: [],
          blocked_tasks: [],
          stalled_complaints: [],
          bottlenecks: [{ department: 'Water Supply', pressure_count: 2 }],
          recommendations: [
            {
              dedup_key: 'rec:admin_intervention:GRV-1001:loop1',
              type: 'admin_intervention',
              severity: 'high',
              ref: 'GRV-1001',
              departments_involved: ['Water Supply', 'Public Works'],
              task_ids: [1],
              reason_key: 'coord.intel.loop.ping_pong_department_handoff',
              recommended_action_key: 'coord.intel.rec.admin_intervention',
            },
          ],
          recent_decisions: [],
        },
      },
      'POST /admin/coordination/intelligence/decision': {
        json: { ok: true, recorded_action: 'coord_intel_decision' },
      },
    })

    const opened: string[] = []
    render(<I18nProvider><CoordinationIntel open={r => opened.push(r)} /></I18nProvider>)
    expect(await screen.findByText('No auto-action')).toBeInTheDocument()
    expect(screen.getAllByText(/A → B → A/).length).toBeGreaterThanOrEqual(1)

    await user.type(screen.getByLabelText('Decision reason (min. 5 characters)'), 'Joint review scheduled')
    await user.click(screen.getByRole('button', { name: 'Escalate' }))
    await waitFor(() => {
      const post = calls.find(c => c.method === 'POST' && c.path === '/admin/coordination/intelligence/decision')
      expect(post).toBeTruthy()
      expect((post?.body as { decision: string; reason: string }).decision).toBe('escalate')
    })
  })

  it('maintains exact EN/HI/MR key parity for Phase 3B intelligence keys', () => {
    expect(Object.keys(en).sort()).toEqual(Object.keys(hi).sort())
    expect(Object.keys(en).sort()).toEqual(Object.keys(mr).sort())
    expect(en['coord.intel.title']).toBeTruthy()
    expect(hi['coord.intel.title']).toBeTruthy()
    expect(mr['coord.intel.title']).toBeTruthy()
  })
})
