import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import App from '../App'
import { I18nProvider } from '../i18n'
import { mockFetchRoutes } from './helpers'

describe('Multilingual UI switching (EN / HI / MR)', () => {
  it('switches navigation and page content cleanly between English, Hindi, and Marathi', async () => {
    const user = userEvent.setup()
    mockFetchRoutes({
      'GET /public/stats': { json: { total: 2, resolved: 1, in_progress: 1, pending: 0 } },
      'GET /public/complaints': { json: [] },
    })

    render(<I18nProvider><App /></I18nProvider>)
    const nav = screen.getByRole('navigation', { name: 'Main' })

    // English default
    expect(document.documentElement.lang).toBe('en')
    expect(await within(nav).findByRole('button', { name: 'Public Dashboard' })).toBeInTheDocument()
    expect(within(nav).getByRole('button', { name: 'Staff Login' })).toBeInTheDocument()

    // Switch to Hindi
    const langSelect = screen.getByLabelText('language')
    await user.selectOptions(langSelect, 'hi')
    expect(document.documentElement.lang).toBe('hi')
    expect(localStorage.getItem('lang')).toBe('hi')
    expect(await within(nav).findByRole('button', { name: 'शिकायत दर्ज करें' })).toBeInTheDocument()
    expect(within(nav).getByRole('button', { name: 'कर्मचारी लॉगिन' })).toBeInTheDocument()

    // Switch to Marathi
    await user.selectOptions(langSelect, 'mr')
    expect(document.documentElement.lang).toBe('mr')
    expect(localStorage.getItem('lang')).toBe('mr')
    expect(await within(nav).findByRole('button', { name: 'तक्रार नोंदवा' })).toBeInTheDocument()
    expect(within(nav).getByRole('button', { name: 'माझे खाते' })).toBeInTheDocument()
    expect(within(nav).queryByRole('button', { name: 'तक्रार तपासा' })).not.toBeInTheDocument()
    expect(within(nav).getByRole('button', { name: 'सार्वजनिक डॅशबोर्ड' })).toBeInTheDocument()
  })
})
