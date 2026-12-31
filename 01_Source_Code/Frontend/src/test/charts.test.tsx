import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { DonutChart, GroupedBarChart, MultiLineChart, StatusFlow } from '../Charts'
import { I18nProvider } from '../i18n'

describe('Real-data SVG Charts & StatusFlow', () => {
  it('renders DonutChart slices, hover readout, legend, and empty state', async () => {
    const user = userEvent.setup()
    const { rerender } = render(
      <I18nProvider>
        <DonutChart
          title="Status distribution"
          data={[
            { label: 'Pending', value: 2, color: '#d97706' },
            { label: 'Resolved', value: 2, color: '#0d9488' },
          ]}
        />
      </I18nProvider>,
    )

    expect(screen.getByRole('img', { name: 'Status distribution' })).toBeInTheDocument()
    expect(screen.getByText('4')).toBeInTheDocument()
    expect(screen.getAllByText('50%')).toHaveLength(2)

    await user.hover(screen.getByText('Pending'))
    expect(screen.queryByText('4')).not.toBeInTheDocument()
    expect(screen.getAllByText('2')).toHaveLength(3)

    rerender(
      <I18nProvider>
        <DonutChart title="Status distribution" data={[]} />
      </I18nProvider>,
    )
    expect(screen.getByText('Nothing to show yet')).toBeInTheDocument()
  })

  it('renders GroupedBarChart real series values and empty state', () => {
    const { rerender } = render(
      <I18nProvider>
        <GroupedBarChart
          title="Department workload"
          rows={[{ label: 'Water Supply', total: 5, resolved: 3 }]}
          series={[
            { key: 'total', label: 'Total', color: '#0f2d59' },
            { key: 'resolved', label: 'Resolved', color: '#0d9488' },
          ]}
        />
      </I18nProvider>,
    )

    expect(screen.getByRole('img', { name: 'Department workload' })).toBeInTheDocument()
    expect(screen.getByText('Water Supply')).toBeInTheDocument()
    expect(screen.getByText(/Total: 5 · Resolved: 3/)).toBeInTheDocument()

    rerender(
      <I18nProvider>
        <GroupedBarChart title="Department workload" rows={[]} series={[]} />
      </I18nProvider>,
    )
    expect(screen.getByText('Nothing to show yet')).toBeInTheDocument()
  })

  it('renders MultiLineChart for multi-point, single-point, and empty series', () => {
    const { rerender } = render(
      <I18nProvider>
        <MultiLineChart
          title="Monthly trends"
          rows={[
            { label: '2026-11', total: 4, resolved: 2 },
            { label: '2026-12', total: 8, resolved: 5 },
          ]}
          series={[
            { key: 'total', label: 'Total', color: '#0f2d59' },
            { key: 'resolved', label: 'Resolved', color: '#0d9488' },
          ]}
        />
      </I18nProvider>,
    )

    expect(screen.getByRole('img', { name: 'Monthly trends' })).toBeInTheDocument()
    expect(screen.getByText('2026-11')).toBeInTheDocument()
    expect(screen.getByText('2026-12')).toBeInTheDocument()

    rerender(
      <I18nProvider>
        <MultiLineChart
          title="Monthly trends"
          rows={[{ label: '2026-12', total: 3, resolved: 1 }]}
          series={[{ key: 'total', label: 'Total', color: '#0f2d59' }]}
        />
      </I18nProvider>,
    )
    expect(screen.getByText('2026-12')).toBeInTheDocument()

    rerender(
      <I18nProvider>
        <MultiLineChart title="Monthly trends" rows={[]} series={[]} />
      </I18nProvider>,
    )
    expect(screen.getByText('Nothing to show yet')).toBeInTheDocument()
  })

  it('renders StatusFlow with completed and active steps', () => {
    render(<I18nProvider><StatusFlow status="In Progress" /></I18nProvider>)
    const items = screen.getAllByRole('listitem')
    expect(items).toHaveLength(8)
    expect(items[0]).toHaveClass('done')
    expect(items[4]).toHaveClass('active')
    expect(items[6]).toHaveTextContent('Pending Admin Approval')
    expect(items[6]).not.toHaveClass('done')
  })
})
