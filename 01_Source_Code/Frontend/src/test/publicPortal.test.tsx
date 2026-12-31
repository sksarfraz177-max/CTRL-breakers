import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { PublicPage } from '../Citizen'
import { HotspotPanel } from '../HotspotMap'
import { I18nProvider } from '../i18n'
import { Photo, SectionErrorBoundary } from '../ui'
import { mockFetchRoutes } from './helpers'

describe('Public Portal stability, useT fallback & photo fallback', () => {
  it('renders HotspotPanel safely even WITHOUT an enclosing I18nProvider (no null useT crash)', async () => {
    mockFetchRoutes({
      'GET /meta': { json: { categories: { water: { department: 'Water Supply', subcategories: ['leakage'] } } } },
      'GET /public/hotspots?days=90': {
        json: {
          zones: [{ zone: 'Shivajinagar', total: 4, open: 1, resolved: 3, breached: 0, intensity: 'medium', categories: { water: 4 } }],
          estimate_type: 'aggregated_ward_counts',
        },
      },
    })

    // Deliberately render without I18nProvider to verify safe default context fallback
    render(<HotspotPanel endpoint="/public/hotspots" />)
    expect(await screen.findByText('Shivajinagar')).toBeInTheDocument()
  })

  it('renders PublicPage cleanly with HotspotPanel and zero private GPS/phone exposure', async () => {
    mockFetchRoutes({
      'GET /meta': { json: { categories: { water: { department: 'Water Supply', subcategories: ['leakage'] } } } },
      'GET /public/complaints?order=latest': {
        json: [{
          ref: 'GRV-1006',
          category: 'water',
          subcategory: 'leakage',
          area: 'Shivajinagar',
          status: 'Resolved',
          created_at: '2026-12-20T10:00:00',
          resolved_at: '2026-12-21T10:00:00',
          note: 'Pipe repaired',
          photos: [{ id: 7, kind: 'after' }],
        }],
      },
      'GET /public/hotspots?days=90': { json: { zones: [] } },
    })

    render(<I18nProvider><PublicPage /></I18nProvider>)
    expect(await screen.findByText('GRV-1006')).toBeInTheDocument()
    expect(screen.getByText('Pipe repaired')).toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/latitude|longitude|\d{10}/i)
  })

  it('shows neutral fallback on broken public photo and does not retry in a loop', async () => {
    render(<I18nProvider><Photo id={999} isPublic caption="After" /></I18nProvider>)
    const img = await screen.findByRole('img', { name: 'After' })
    fireEvent.error(img)
    expect(await screen.findByRole('img', { name: 'Photo unavailable' })).toBeInTheDocument()
    expect(screen.queryByRole('img', { name: 'After' })).not.toBeInTheDocument()
  })

  it('isolates child render crashes inside SectionErrorBoundary', () => {
    const Boom = () => { throw new Error('test boom') }
    render(
      <SectionErrorBoundary fallback={<p>Safe fallback</p>}>
        <Boom />
      </SectionErrorBoundary>,
    )
    expect(screen.getByText('Safe fallback')).toBeInTheDocument()
  })
})
