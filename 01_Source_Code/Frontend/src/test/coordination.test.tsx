import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { CoordinationPanel, OfficerTasksView } from '../Coordination'
import { I18nProvider } from '../i18n'
import en from '../i18n/en.json'
import hi from '../i18n/hi.json'
import mr from '../i18n/mr.json'
import { mockFetchRoutes } from './helpers'

describe('Multi-Department Coordination UI (Phase 3A)', () => {
  it('allows Admin to view suggestions, add a department task, and displays progress', async () => {
    const user = userEvent.setup()
    const { calls } = mockFetchRoutes({
      'GET /admin/complaints/GRV-1001/tasks': {
        json: {
          ref: 'GRV-1001',
          progress: { has_tasks: true, total: 1, active: 1, completed: 0, percent: 0, all_non_cancelled_completed: false },
          suggestions: [
            { department: 'Water Supply', role: 'lead', source_category: 'water', reason: 'primary_category', advisory: true, already_added: true },
            { department: 'Public Works', role: 'supporting', source_category: 'roads', reason: 'secondary_issue_detected', advisory: true, already_added: false },
          ],
          tasks: [
            {
              id: 1,
              department: 'Water Supply',
              role: 'lead',
              status: 'assigned',
              assigned_officer_id: 2,
              assigned_officer_login: 'OFF001',
              assigned_officer_name: 'Water Officer',
              notes: 'Internal note',
              sla_due: null,
              escalation_eligible: false,
              depends_on_task_ids: [],
            },
          ],
          history: [],
        },
      },
      'GET /admin/coordination/departments': {
        json: [
          { department: 'Water Supply', default_sla_hours: 48 },
          { department: 'Public Works', default_sla_hours: 168 },
        ],
      },
      'GET /admin/users': {
        json: [{ id: 2, login_id: 'OFF001', name: 'Water Officer', role: 'officer', active: true }],
      },
      'POST /admin/complaints/GRV-1001/tasks': {
        json: { id: 2, department: 'Public Works', role: 'supporting', status: 'pending' },
      },
    })

    render(<I18nProvider><CoordinationPanel user={{ role: 'admin', id: 1 }} complaintRef="GRV-1001" /></I18nProvider>)
    expect(await screen.findByText('Multi-department coordination')).toBeInTheDocument()
    expect(screen.getByText(/advisory only/i)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Add task' }))
    await waitFor(() => {
      const post = calls.find(c => c.method === 'POST' && c.path === '/admin/complaints/GRV-1001/tasks')
      expect(post).toBeTruthy()
      expect((post?.body as { department: string }).department).toBe('Public Works')
    })
  })

  it('allows Officer to start and complete their own assigned department task', async () => {
    const user = userEvent.setup()
    const { calls } = mockFetchRoutes({
      'GET /officer/tasks': {
        json: [
          {
            id: 7,
            ref: 'GRV-1005',
            department: 'Public Works',
            role: 'supporting',
            status: 'in_progress',
            assigned_officer_id: 3,
            complaint_title: 'Pothole after leak',
            complaint_area: 'MG Road',
            notes: '',
            sla_due: null,
          },
        ],
      },
      'PATCH /officer/tasks/7': { json: { id: 7, status: 'completed' } },
    })

    render(<I18nProvider><OfficerTasksView /></I18nProvider>)
    expect(await screen.findByText('Pothole after leak')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Complete' }))
    await waitFor(() => {
      const patch = calls.find(c => c.method === 'PATCH' && c.path === '/officer/tasks/7')
      expect((patch?.body as { status: string }).status).toBe('completed')
    })
  })

  it('preserves exact EN/HI/MR key parity for all Phase 3A coordination keys', () => {
    expect(Object.keys(en).sort()).toEqual(Object.keys(hi).sort())
    expect(Object.keys(en).sort()).toEqual(Object.keys(mr).sort())
    for (const k of [
      'e.invalid_department',
      'e.duplicate_department_task',
      'e.circular_dependency',
      'e.dependency_incomplete',
      'e.coordination_incomplete',
      'coord.title',
    ]) {
      expect(en[k as keyof typeof en]).toBeTruthy()
      expect(hi[k as keyof typeof hi]).toBeTruthy()
      expect(mr[k as keyof typeof mr]).toBeTruthy()
    }
  })
})
