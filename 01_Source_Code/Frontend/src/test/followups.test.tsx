import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { AdminFollowUpsPanel, OfficerFollowUpsPanel } from '../FollowUps'
import { I18nProvider } from '../i18n'
import en from '../i18n/en.json'
import hi from '../i18n/hi.json'
import mr from '../i18n/mr.json'
import { mockFetchRoutes } from './helpers'

describe('Proactive AI Follow-up Agent UI (Phase 3C)', () => {
  it('allows Admin to draft and approve a follow-up with honest delivery status', async () => {
    const user = userEvent.setup()
    const { calls } = mockFetchRoutes({
      'GET /admin/followups/recommendations': {
        json: [
          {
            dedup_key: 'overdue_sla:1:complaint',
            ref: 'GRV-1001',
            trigger_type: 'overdue_sla',
            audience: 'citizen',
            language: 'en',
            department: 'Water Supply',
            reason_key: 'followup.reason.overdue_sla',
            preview_message: 'Follow-up for GRV-1001 (water): SLA deadline has passed.',
          },
        ],
      },
      'GET /admin/followups': {
        json: [
          {
            id: 5,
            ref: 'GRV-1001',
            audience: 'citizen',
            language: 'en',
            status: 'draft',
            delivery_status: 'not_sent',
            message_text: 'Follow-up for GRV-1001 (water): SLA deadline has passed.',
            created_at: '2026-12-30T01:00:00',
          },
        ],
      },
      'POST /admin/followups/drafts': { json: { id: 6 } },
      'POST /admin/followups/5/approve': { json: { id: 5, status: 'approved', delivery_status: 'pending_channel' } },
    })

    render(<I18nProvider><AdminFollowUpsPanel open={() => {}} /></I18nProvider>)
    expect(await screen.findByText('Recommended follow-ups')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Create draft' }))
    await waitFor(() => {
      expect(calls.find(c => c.method === 'POST' && c.path === '/admin/followups/drafts')).toBeTruthy()
    })
    await user.click(screen.getByRole('button', { name: 'Approve' }))
    await waitFor(() => {
      expect(calls.find(c => c.method === 'POST' && c.path === '/admin/followups/5/approve')).toBeTruthy()
    })
  })

  it('allows Officer to respond to assigned follow-up items', async () => {
    const user = userEvent.setup()
    const { calls } = mockFetchRoutes({
      'GET /officer/followups': {
        json: [
          {
            id: 8,
            ref: 'GRV-1002',
            reason_key: 'followup.reason.overdue_sla',
            message_text: 'Please provide factual update.',
            officer_response: null,
            created_at: '2026-12-30T01:00:00',
          },
        ],
      },
      'POST /officer/followups/8/respond': { json: { id: 8, officer_response: 'Repair team arriving tomorrow' } },
    })

    render(<I18nProvider><OfficerFollowUpsPanel /></I18nProvider>)
    await user.type(await screen.findByLabelText('Officer factual response'), 'Repair team arriving tomorrow')
    await user.click(screen.getByRole('button', { name: 'Save response' }))
    await waitFor(() => {
      const post = calls.find(c => c.method === 'POST' && c.path === '/officer/followups/8/respond')
      expect((post?.body as { response: string }).response).toBe('Repair team arriving tomorrow')
    })
  })

  it('maintains exact EN/HI/MR key parity for Phase 3C follow-up keys', () => {
    expect(Object.keys(en).sort()).toEqual(Object.keys(hi).sort())
    expect(Object.keys(en).sort()).toEqual(Object.keys(mr).sort())
    expect(en['e.duplicate_followup']).toBeTruthy()
    expect(hi['e.duplicate_followup']).toBeTruthy()
    expect(mr['e.delivery_channel_unconfigured']).toBeTruthy()
  })
})
