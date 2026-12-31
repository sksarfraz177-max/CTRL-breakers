/* eslint-disable @typescript-eslint/no-explicit-any */
import { MapPin, RefreshCw, Table } from 'lucide-react'
import { useState } from 'react'
import { api } from './api'
import { useT } from './i18n'
import { EmptyState, Err, Skeleton, useAction, useLoad } from './ui'

interface HotspotZone {
  zone: string
  total: number
  open: number
  resolved: number
  breached: number
  intensity: 'high' | 'medium' | 'low'
  categories: Record<string, number>
  center_lat?: number
  center_lng?: number
  refs?: string[]
  first_seen?: string | null
  last_seen?: string | null
}

const DAY_OPTIONS = [
  { value: '30', key: 'hotspot.days30' },
  { value: '90', key: 'hotspot.days90' },
  { value: '365', key: 'hotspot.days365' },
  { value: '0', key: 'hotspot.daysAll' },
]

/**
 * Lightweight, offline-compatible SVG/CSS ward hotspot heatmap + accessible table alternative.
 * Zero paid map APIs, zero external tiles, zero precise citizen home coordinates.
 */
export function HotspotPanel({
  endpoint,
  rootCauseEndpoint,
  openRef,
  canDecide = false,
}: {
  endpoint: string
  rootCauseEndpoint?: string
  openRef?: (ref: string) => void
  canDecide?: boolean
}) {
  const i18nCtx = useT()
  const t = i18nCtx?.t ?? ((k: string) => k.replace(/^\w+\./, ''))
  const [view, setView] = useState<'heatmap' | 'spatial' | 'table'>('heatmap')
  const [days, setDays] = useState('90')
  const [category, setCategory] = useState('')
  const [patternFilter, setPatternFilter] = useState<'all' | 'single_incident_multiple_reports' | 'recurring_incidents_over_time'>('all')
  const [noteByKey, setNoteByKey] = useState<Record<string, string>>({})
  const act = useAction()

  const { data: meta } = useLoad('/meta')
  const qs = new URLSearchParams()
  qs.set('days', days)
  if (category) qs.set('category', category)
  const sep = endpoint.includes('?') ? '&' : '?'
  const hotspots = useLoad<{ zones: HotspotZone[]; coordinates_exposed: boolean }>(`${endpoint}${sep}${qs.toString()}`)
  const rcSep = rootCauseEndpoint && rootCauseEndpoint.includes('?') ? '&' : '?'
  const rc = useLoad<{ hypotheses: any[] }>(rootCauseEndpoint ? `${rootCauseEndpoint}${rcSep}${qs.toString()}` : '')

  const zones = hotspots.data?.zones || []
  const maxTotal = Math.max(1, ...zones.map(z => z.total))
  const cols = Math.min(4, Math.max(2, Math.ceil(Math.sqrt(zones.length || 1))))
  const spatialZones = zones.filter(z => typeof z.center_lat === 'number' && typeof z.center_lng === 'number')
  const latMin = spatialZones.length ? Math.min(...spatialZones.map(z => z.center_lat!)) : 0
  const latMax = spatialZones.length ? Math.max(...spatialZones.map(z => z.center_lat!)) : 1
  const lngMin = spatialZones.length ? Math.min(...spatialZones.map(z => z.center_lng!)) : 0
  const lngMax = spatialZones.length ? Math.max(...spatialZones.map(z => z.center_lng!)) : 1
  const latSpan = Math.max(0.005, latMax - latMin)
  const lngSpan = Math.max(0.005, lngMax - lngMin)

  const allHyps = rc.data?.hypotheses || []
  const visibleHyps = patternFilter === 'all' ? allHyps : allHyps.filter(h => h.pattern_kind === patternFilter)

  const fillFor = (intensity: string) => {
    if (intensity === 'high') return 'var(--bad-dot, #c92a2a)'
    if (intensity === 'medium') return 'var(--wait-dot, #d97706)'
    return 'var(--accent, #0f766e)'
  }

  const submitDecision = (h: any, decision: 'approved' | 'dismissed') => {
    const note = (noteByKey[h.pattern_key] || '').trim()
    act.run(async () => {
      await api('POST', '/admin/memory/root-causes/decision', {
        pattern_key: h.pattern_key,
        locality_label: h.locality_label,
        category: h.category,
        subcategory: h.subcategory,
        possible_cause_key: h.possible_cause_key,
        preventive_action_key: h.preventive_action_key,
        decision,
        note,
        evidence_refs: (h.citations || []).map((ct: any) => ct.ref),
        report_count: h.report_count,
      })
      setNoteByKey(prev => ({ ...prev, [h.pattern_key]: '' }))
      rc.reload()
    })
  }

  return (
    <div className="stack">
      <section className="card">
        <div className="row between" style={{ marginBottom: 10, flexWrap: 'wrap', gap: 8 }}>
          <div className="card-title" style={{ marginBottom: 0 }}>
            <MapPin size={18} style={{ color: 'var(--primary)' }} />
            <h3>{t('hotspot.title')}</h3>
          </div>
          <div className="row" style={{ gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
            <select aria-label={t('period')} value={days} onChange={e => setDays(e.target.value)} style={{ width: 'auto', minHeight: 34, fontSize: 13 }}>
              {DAY_OPTIONS.map(o => <option key={o.value} value={o.value}>{t(o.key)}</option>)}
            </select>
            <select aria-label={t('category')} value={category} onChange={e => setCategory(e.target.value)} style={{ width: 'auto', minHeight: 34, fontSize: 13 }}>
              <option value="">{t('category')}: {t('all')}</option>
              {Object.keys(meta?.categories ?? {}).map(k => <option key={k} value={k}>{t(`c.${k}`)}</option>)}
            </select>
            <button type="button" className={`btn sm ${view === 'heatmap' ? 'primary' : ''}`} onClick={() => setView('heatmap')}>
              {t('hotspot.viewGrid')}
            </button>
            {spatialZones.length > 0 && (
              <button type="button" className={`btn sm ${view === 'spatial' ? 'primary' : ''}`} onClick={() => setView('spatial')}>
                {t('hotspot.viewSpatial')}
              </button>
            )}
            <button type="button" className={`btn sm ${view === 'table' ? 'primary' : ''}`} onClick={() => setView('table')}>
              <Table size={14} /> {t('hotspot.viewTable')}
            </button>
          </div>
        </div>
        <p className="note teal" style={{ marginTop: 0 }}>{t('hotspot.privacyNote')}</p>
        <Err code={hotspots.error} />
        {!hotspots.data ? (
          <Skeleton />
        ) : zones.length === 0 ? (
          <EmptyState message={t('empty')} />
        ) : view === 'spatial' && spatialZones.length > 0 ? (
          <div>
            <svg
              role="img"
              aria-label={t('hotspot.viewSpatial')}
              viewBox="0 0 640 300"
              style={{ width: '100%', maxHeight: 340, display: 'block', background: 'var(--bg-soft, #f8fafc)', borderRadius: 10, border: '1px solid var(--border, #e2e8f0)' }}
            >
              {[1, 2, 3].map(i => (
                <g key={i} stroke="var(--border, #e2e8f0)" strokeWidth={1} strokeDasharray="4 4">
                  <line x1={0} y1={i * 75} x2={640} y2={i * 75} />
                  <line x1={i * 160} y1={0} x2={i * 160} y2={300} />
                </g>
              ))}
              {spatialZones.map(z => {
                const cx = 60 + ((z.center_lng! - lngMin) / lngSpan) * 520
                const cy = 250 - ((z.center_lat! - latMin) / latSpan) * 200
                const r = 14 + Math.round((z.total / maxTotal) * 24)
                return (
                  <g key={z.zone}>
                    <circle cx={cx} cy={cy} r={r} fill={fillFor(z.intensity)} fillOpacity={0.35} stroke={fillFor(z.intensity)} strokeWidth={2} />
                    <text x={cx} y={cy + 4} textAnchor="middle" fontSize={12} fontWeight={700} fill="var(--text, #0f172a)">{z.total}</text>
                    <text x={cx} y={cy + r + 14} textAnchor="middle" fontSize={11} fill="var(--text, #334155)">{z.zone.slice(0, 18)}</text>
                  </g>
                )
              })}
            </svg>
            <small className="muted" style={{ display: 'block', marginTop: 6 }}>{t('hotspot.spatialNote')}</small>
          </div>
        ) : view === 'heatmap' ? (
          <svg
            role="img"
            aria-label={t('hotspot.title')}
            viewBox={`0 0 ${cols * 190} ${Math.ceil(zones.length / cols) * 105}`}
            style={{ width: '100%', maxHeight: 380, display: 'block' }}
          >
            {zones.map((z, idx) => {
              const col = idx % cols
              const row = Math.floor(idx / cols)
              const x = col * 190 + 6
              const y = row * 105 + 6
              const opacity = Math.max(0.22, Math.min(0.92, z.total / maxTotal))
              const topCat = Object.keys(z.categories || {})[0] || 'other'
              return (
                <g key={z.zone}>
                  <rect x={x} y={y} width={178} height={92} rx={10} fill={fillFor(z.intensity)} fillOpacity={opacity} stroke="var(--border, #cbd5e1)" strokeWidth={1} />
                  <text x={x + 12} y={y + 24} fontSize={13} fontWeight={700} fill="var(--text, #0f172a)">
                    {z.zone.slice(0, 20)}
                  </text>
                  <text x={x + 12} y={y + 46} fontSize={12} fill="var(--text, #0f172a)">
                    {t('total')}: {z.total} · {t('hotspot.open')}: {z.open}
                  </text>
                  <text x={x + 12} y={y + 66} fontSize={11} fill="var(--text, #0f172a)">
                    {t(`c.${topCat}`)} · {t('breached')}: {z.breached}
                  </text>
                </g>
              )
            })}
          </svg>
        ) : (
          <div className="table compact">
            <table>
              <thead>
                <tr>
                  <th>{t('area')}</th>
                  <th>{t('total')}</th>
                  <th>{t('hotspot.open')}</th>
                  <th>{t('resolved')}</th>
                  <th>{t('breached')}</th>
                  <th>{t('hotspot.intensity')}</th>
                </tr>
              </thead>
              <tbody>
                {zones.map(z => (
                  <tr key={z.zone}>
                    <td><b>{z.zone}</b></td>
                    <td className="tabular">{z.total}</td>
                    <td className="tabular">{z.open}</td>
                    <td className="tabular">{z.resolved}</td>
                    <td className="tabular">{z.breached}</td>
                    <td><span className={`badge ${z.intensity === 'high' ? 'bad' : z.intensity === 'medium' ? 'wait' : 'good'}`}>{z.intensity}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {rootCauseEndpoint && (
        <section className="card">
          <div className="row between" style={{ marginBottom: 10, flexWrap: 'wrap', gap: 8 }}>
            <div className="card-title" style={{ marginBottom: 0 }}>
              <RefreshCw size={18} style={{ color: 'var(--accent)' }} />
              <h3>{t('rootCause.title')}</h3>
            </div>
            <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
              {([
                ['all', 'all'],
                ['single_incident_multiple_reports', 'rootCause.filterSingle'],
                ['recurring_incidents_over_time', 'rootCause.filterRecurring'],
              ] as const).map(([val, labelKey]) => (
                <button
                  key={val}
                  type="button"
                  className={`btn sm ${patternFilter === val ? 'primary' : ''}`}
                  onClick={() => setPatternFilter(val)}
                >
                  {t(labelKey)}
                </button>
              ))}
            </div>
          </div>
          <p className="note warn" style={{ marginTop: 0 }}>{t('rootCause.disclaimer')}</p>
          <Err code={rc.error || act.error} />
          {!rc.data ? (
            <Skeleton />
          ) : visibleHyps.length === 0 ? (
            <EmptyState message={t('empty')} />
          ) : (
            <div className="stack">
              {visibleHyps.map((h: any, idx: number) => {
                const draftNote = noteByKey[h.pattern_key] || ''
                const pd = h.preventive_decision
                return (
                  <div className="card subcard" style={{ marginBottom: 0 }} key={`${h.pattern_key || h.locality_key}-${idx}`}>
                    <div className="row between" style={{ flexWrap: 'wrap', gap: 6 }}>
                      <b>{h.locality_label} · {t(`c.${h.category}`)} / {t(`sc.${h.subcategory}`)}</b>
                      <span className={`badge ${h.pattern_kind === 'recurring_incidents_over_time' ? 'bad' : 'wait'}`}>
                        {t(`rootCause.pattern.${h.pattern_kind}`)}
                      </span>
                    </div>
                    <p style={{ margin: '6px 0 4px' }}>
                      <small><b>{t('rootCause.possibleLabel')}:</b> {t(`rootCause.cause.${h.possible_cause_key}`)}</small>
                    </p>
                    <p style={{ margin: '0 0 6px' }}>
                      <small><b>{t('rootCause.actionLabel')}:</b> {t(`rootCause.action.${h.preventive_action_key}`)}</small>
                    </p>
                    <div className="row" style={{ gap: 6, flexWrap: 'wrap', marginBottom: 6 }}>
                      <span className="badge neutral">{t('rootCause.heuristicBadge')}</span>
                      <span className="badge neutral">{t('total')}: {h.report_count}</span>
                      {(h.failed_repair_count || 0) > 0 && (
                        <span className="badge bad">{t('rootCause.failedRepairBadge')}: {h.failed_repair_count}</span>
                      )}
                      {(h.truth_contradiction_count || 0) > 0 && (
                        <span className="badge wait">{t('rootCause.truthContradictions')}: {h.truth_contradiction_count}</span>
                      )}
                      {h.citations?.slice(0, 6).map((ct: any) =>
                        openRef ? (
                          <button type="button" className="link mono" key={ct.ref} onClick={() => openRef(ct.ref)}>
                            {ct.ref}{ct.sla_breached ? '!' : ''}
                          </button>
                        ) : (
                          <span className="mono" key={ct.ref}>{ct.ref}{ct.sla_breached ? '!' : ''}</span>
                        )
                      )}
                    </div>
                    {h.cross_category_refs?.length > 0 && (
                      <small className="muted" style={{ display: 'block', marginBottom: 6 }}>
                        {t('rootCause.crossRefs')}: {h.cross_category_refs.join(', ')}
                      </small>
                    )}
                    {pd && (
                      <p className={`note ${pd.decision === 'approved' ? 'teal' : 'warn'}`} style={{ margin: '4px 0 6px' }}>
                        <b>{t(`rootCause.dec.${pd.decision}`)}</b>
                        {pd.decided_by ? ` · ${pd.decided_by}` : ''}
                        {pd.note ? ` — ${pd.note}` : ''}
                        {pd.stale_after_new_reports ? ` (${t('rootCause.staleDecision')})` : ''}
                      </p>
                    )}
                    {canDecide && h.pattern_key && (
                      <div className="row" style={{ gap: 6, flexWrap: 'wrap', marginTop: 6 }}>
                        <input
                          style={{ flex: 1, minWidth: 180, minHeight: 34, fontSize: 13 }}
                          placeholder={t('rootCause.decisionNote')}
                          aria-label={t('rootCause.decisionNote')}
                          value={draftNote}
                          onChange={e => setNoteByKey(prev => ({ ...prev, [h.pattern_key]: e.target.value }))}
                        />
                        <button type="button" className="btn sm accent" disabled={act.busy || draftNote.trim().length < 5} onClick={() => submitDecision(h, 'approved')}>
                          {t('rootCause.approveAction')}
                        </button>
                        <button type="button" className="btn sm" disabled={act.busy || draftNote.trim().length < 5} onClick={() => submitDecision(h, 'dismissed')}>
                          {t('rootCause.dismissAction')}
                        </button>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </section>
      )}
    </div>
  )
}
