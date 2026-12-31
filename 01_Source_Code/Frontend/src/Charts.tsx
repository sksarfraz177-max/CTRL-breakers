import { useState } from 'react'
import { useT } from './i18n'
import { EmptyState } from './ui'

const CHART_PALETTE = [
  '#0f2d59', // Navy
  '#0d9488', // Teal
  '#2563eb', // Royal Blue
  '#d97706', // Amber
  '#dc2626', // Crimson
  '#6366f1', // Indigo
  '#059669', // Emerald
  '#64748b', // Slate
]

export type ChartDatum = {
  label: string
  value: number
  color?: string
}

export function DonutChart({
  title,
  data,
  centerLabel,
  emptyMessage,
}: {
  title?: string
  data: ChartDatum[]
  centerLabel?: string
  emptyMessage?: string
}) {
  const { t } = useT()
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)
  const clean = data.filter(d => Number.isFinite(d.value) && d.value > 0)
  const total = clean.reduce((a, d) => a + d.value, 0)

  if (!total) {
    return (
      <div className="chart-box">
        {title && <h4 className="chart-title">{title}</h4>}
        <EmptyState message={emptyMessage || t('empty')} />
      </div>
    )
  }

  const size = 148
  const stroke = 20
  const r = (size - stroke) / 2
  const cx = size / 2
  const cy = size / 2
  const circ = 2 * Math.PI * r

  const arcs = clean.map((d, i) => {
    const startFrac = clean.slice(0, i).reduce((acc, item) => acc + item.value, 0) / total
    const frac = d.value / total
    const dash = Math.max(0.5, frac * circ)
    const rotation = startFrac * 360 - 90
    return {
      ...d,
      color: d.color || CHART_PALETTE[i % CHART_PALETTE.length],
      dash,
      rotation,
      pct: Math.round(frac * 100),
    }
  })

  const active = hoverIdx !== null ? arcs[hoverIdx] : null

  return (
    <div className="chart-box">
      {title && <h4 className="chart-title">{title}</h4>}
      <div className="donut-layout">
        <div className="donut-svg-wrap">
          <svg
            viewBox={`0 0 ${size} ${size}`}
            className="donut-svg"
            role="img"
            aria-label={title || 'Distribution chart'}
          >
            <circle cx={cx} cy={cy} r={r} fill="none" stroke="var(--line)" strokeWidth={stroke} />
            {arcs.map((seg, i) => (
              <circle
                key={`${seg.label}-${i}`}
                cx={cx}
                cy={cy}
                r={r}
                fill="none"
                stroke={seg.color}
                strokeWidth={hoverIdx === i ? stroke + 4 : stroke}
                strokeDasharray={`${seg.dash} ${circ - seg.dash}`}
                transform={`rotate(${seg.rotation} ${cx} ${cy})`}
                className="donut-seg"
                onMouseEnter={() => setHoverIdx(i)}
                onMouseLeave={() => setHoverIdx(null)}
              >
                <title>{`${seg.label}: ${seg.value} (${seg.pct}%)`}</title>
              </circle>
            ))}
          </svg>
          <div className="donut-center" aria-live="polite">
            <strong className="tabular">{active ? active.value : total}</strong>
            <span>{active ? `${active.pct}%` : (centerLabel || t('total'))}</span>
          </div>
        </div>
        <ul className="chart-legend">
          {arcs.map((seg, i) => (
            <li
              key={`${seg.label}-${i}`}
              className={hoverIdx === i ? 'on' : ''}
              onMouseEnter={() => setHoverIdx(i)}
              onMouseLeave={() => setHoverIdx(null)}
            >
              <span className="legend-dot" style={{ background: seg.color }} />
              <span className="legend-label">{seg.label}</span>
              <b className="tabular">{seg.value}</b>
              <small className="tabular">{seg.pct}%</small>
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}

export type BarSeries = {
  key: string
  label: string
  color: string
}

export function GroupedBarChart({
  title,
  rows,
  series,
  emptyMessage,
}: {
  title?: string
  rows: Array<{ label: string } & Record<string, string | number>>
  series: BarSeries[]
  emptyMessage?: string
}) {
  const { t } = useT()
  const [hover, setHover] = useState<string | null>(null)

  if (!rows.length || !series.length) {
    return (
      <div className="chart-box">
        {title && <h4 className="chart-title">{title}</h4>}
        <EmptyState message={emptyMessage || t('empty')} />
      </div>
    )
  }

  const maxVal = Math.max(
    1,
    ...rows.flatMap(r => series.map(s => Number(r[s.key] ?? 0) || 0)),
  )

  return (
    <div className="chart-box">
      {title && <h4 className="chart-title">{title}</h4>}
      <div className="bar-legend-row">
        {series.map(s => (
          <span key={s.key} className="inline-legend">
            <span className="legend-dot" style={{ background: s.color }} />
            <span>{s.label}</span>
          </span>
        ))}
      </div>
      <div className="hbar-list" role="img" aria-label={title || 'Comparison bar chart'}>
        {rows.map((row, ri) => (
          <div className="hbar-group" key={`${row.label}-${ri}`}>
            <div className="hbar-group-head">
              <b>{row.label}</b>
              <span className="hbar-vals tabular">
                {series.map(s => `${s.label}: ${Number(row[s.key] ?? 0)}`).join(' · ')}
              </span>
            </div>
            <div className="hbar-tracks">
              {series.map(s => {
                const v = Math.max(0, Number(row[s.key] ?? 0) || 0)
                const pct = Math.round((v / maxVal) * 100)
                const id = `${ri}-${s.key}`
                return (
                  <div
                    key={s.key}
                    className={`hbar-track ${hover === id ? 'on' : ''}`}
                    title={`${row.label} · ${s.label}: ${v}`}
                    onMouseEnter={() => setHover(id)}
                    onMouseLeave={() => setHover(null)}
                  >
                    <i style={{ width: `${v > 0 ? Math.max(3, pct) : 0}%`, background: s.color }} />
                  </div>
                )
              })}
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

export type LineSeries = {
  key: string
  label: string
  color: string
}

export function MultiLineChart({
  title,
  rows,
  series,
  emptyMessage,
}: {
  title?: string
  rows: Array<{ label: string } & Record<string, string | number>>
  series: LineSeries[]
  emptyMessage?: string
}) {
  const { t } = useT()
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)

  if (!rows.length || !series.length) {
    return (
      <div className="chart-box">
        {title && <h4 className="chart-title">{title}</h4>}
        <EmptyState message={emptyMessage || t('empty')} />
      </div>
    )
  }

  const w = 640
  const h = 210
  const padL = 38
  const padR = 18
  const padT = 16
  const padB = 34
  const plotW = w - padL - padR
  const plotH = h - padT - padB
  const maxVal = Math.max(
    1,
    ...rows.flatMap(r => series.map(s => Number(r[s.key] ?? 0) || 0)),
  )
  const yTicks = [0, Math.round(maxVal / 2), maxVal]
  const xFor = (idx: number) => rows.length === 1 ? padL + plotW / 2 : padL + (idx / (rows.length - 1)) * plotW
  const yFor = (val: number) => padT + plotH - (val / maxVal) * plotH
  const activeRow = hoverIdx !== null ? rows[hoverIdx] : null

  return (
    <div className="chart-box">
      <div className="row between" style={{ gap: 8, marginBottom: 6 }}>
        {title && <h4 className="chart-title" style={{ marginBottom: 0 }}>{title}</h4>}
        {activeRow && (
          <small className="chart-tooltip-pill tabular">
            <b>{activeRow.label}</b>{' '}
            {series.map(s => `${s.label}: ${Number(activeRow[s.key] ?? 0)}`).join(' · ')}
          </small>
        )}
      </div>
      <div className="bar-legend-row">
        {series.map(s => (
          <span key={s.key} className="inline-legend">
            <span className="legend-dot" style={{ background: s.color }} />
            <span>{s.label}</span>
          </span>
        ))}
      </div>
      <div className="line-svg-wrap">
        <svg viewBox={`0 0 ${w} ${h}`} className="line-svg" role="img" aria-label={title || 'Trend line chart'}>
          {yTicks.map((tick, i) => {
            const y = yFor(tick)
            return (
              <g key={`${tick}-${i}`}>
                <line x1={padL} y1={y} x2={w - padR} y2={y} stroke="var(--line)" strokeDasharray="3 3" />
                <text x={padL - 8} y={y + 4} textAnchor="end" className="chart-axis-text">{tick}</text>
              </g>
            )
          })}
          {series.map(s => {
            const pts = rows.map((r, i) => `${xFor(i)},${yFor(Number(r[s.key] ?? 0) || 0)}`).join(' ')
            return (
              <g key={s.key}>
                {rows.length > 1 && (
                  <polyline
                    fill="none"
                    stroke={s.color}
                    strokeWidth="2.5"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    points={pts}
                  />
                )}
                {rows.map((r, i) => {
                  const val = Number(r[s.key] ?? 0) || 0
                  return (
                    <circle
                      key={`${s.key}-${i}`}
                      cx={xFor(i)}
                      cy={yFor(val)}
                      r={hoverIdx === i ? 5 : 3.5}
                      fill={s.color}
                      stroke="var(--surface)"
                      strokeWidth="1.5"
                      onMouseEnter={() => setHoverIdx(i)}
                      onMouseLeave={() => setHoverIdx(null)}
                    >
                      <title>{`${r.label} · ${s.label}: ${val}`}</title>
                    </circle>
                  )
                })}
              </g>
            )
          })}
          {rows.map((r, i) => (
            <text
              key={`${r.label}-${i}`}
              x={xFor(i)}
              y={h - 10}
              textAnchor="middle"
              className="chart-axis-text"
            >
              {r.label}
            </text>
          ))}
        </svg>
      </div>
    </div>
  )
}

export function StatusFlow({ status }: { status: string }) {
  const { t } = useT()
  const stages = ['Submitted', 'Pending Verification', 'Verified', 'Assigned', 'In Progress', 'Resolution Under Verification', 'Pending Admin Approval', 'Resolved']
  const mappedIdx = status === 'Reopened' ? 3 : status === 'Disputed' ? 1 : status === 'Resolution Submitted' ? 5 : stages.indexOf(status)
  return (
    <div className="status-flow" role="list" aria-label={t('status')}>
      {stages.map((st, idx) => {
        const done = mappedIdx >= 0 && idx < mappedIdx
        const active = idx === mappedIdx
        return (
          <div key={st} role="listitem" className={`flow-node ${done ? 'done' : active ? 'active' : ''}`}>
            <span className="flow-dot">{idx + 1}</span>
            <small>{t(`s.${st}`)}</small>
          </div>
        )
      })}
    </div>
  )
}
