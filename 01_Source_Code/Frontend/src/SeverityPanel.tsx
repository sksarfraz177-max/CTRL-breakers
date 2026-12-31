/* eslint-disable @typescript-eslint/no-explicit-any */
import { useState } from 'react'
import { AlertTriangle, History, RefreshCw, ShieldAlert } from 'lucide-react'
import { api } from './api'
import { useT } from './i18n'
import { Err, Field, Skeleton, useAction, useLoad } from './ui'

const TONE: Record<string, string> = {
  critical: 'bad',
  high: 'bad',
  medium: 'wait',
  low: 'good',
}

export function SeverityPanel({
  complaintRef,
  user,
  onUpdated,
}: {
  complaintRef: string
  user: any
  onUpdated?: () => void
}) {
  const { t, when } = useT()
  const { data, error, reload } = useLoad<any>(`/severity/complaints/${complaintRef}`)
  const [nextLevel, setNextLevel] = useState('high')
  const [reason, setReason] = useState('')
  const act = useAction()

  if (!data) return error ? <Err code={error} /> : <Skeleton />

  const isAdmin = user.role === 'admin' && data.can_override
  const factors = data.factors || {}
  const fSafety = factors.public_safety
  const fServ = factors.essential_services
  const fImp = factors.public_impact
  const fDur = factors.duration
  const fCv = factors.community_voice
  const fSla = factors.sla

  const submitOverride = () => {
    const clean = reason.trim()
    if (clean.length < 5) return
    void act.run(async () => {
      await api('POST', `/severity/complaints/${complaintRef}/override`, {
        priority_level: nextLevel,
        reason: clean,
      })
      setReason('')
      reload()
      onUpdated?.()
    })
  }

  const recalc = () => {
    void act.run(async () => {
      await api('POST', `/severity/complaints/${complaintRef}/recalculate`)
      reload()
      onUpdated?.()
    })
  }

  return (
    <section className="card">
      <div className="row between" style={{ flexWrap: 'wrap', gap: 8, marginBottom: 8 }}>
        <div className="card-title" style={{ marginBottom: 0 }}>
          <ShieldAlert size={17} style={{ color: data.priority_level === 'critical' ? 'var(--danger-ink, #b91c1c)' : 'var(--accent)' }} />
          <h3>{t('csi.title')}</h3>
        </div>
        <span className={`badge ${TONE[data.priority_level] || 'wait'}`}>
          {t(`csi.level.${data.priority_level}`)}
        </span>
      </div>

      {data.redacted ? (
        <p className="note warn" style={{ margin: 0 }}>{t('csi.redacted')}</p>
      ) : (
        <>
          <dl>
            <dt>{t('csi.score')}</dt>
            <dd className="tabular">{data.severity_score} / 100 · <small className="muted">{t(`csi.source.${data.source}`)}</small></dd>
            {fSafety && <><dt>{t('csi.f.safety')}</dt><dd className="tabular">{fSafety.score} {fSafety.critical_hazard_rule ? `(${t('csi.criticalRule')})` : ''}</dd></>}
            {fServ && <><dt>{t('csi.f.services')}</dt><dd className="tabular">{fServ.score} {fServ.critical_facility ? `(${t('csi.facilityHit')})` : ''}</dd></>}
            {fImp && <><dt>{t('csi.f.impact')}</dt><dd className="tabular">{fImp.score} {fImp.indicators === 'unknown' ? `· ${t('csi.unknown')}` : ''}</dd></>}
            {fDur && <><dt>{t('csi.f.duration')}</dt><dd className="tabular">{fDur.score} · {fDur.reported_duration === 'unknown' ? t('csi.unknown') : fDur.reported_duration}</dd></>}
            {fCv && (
              <>
                <dt>{t('csi.f.community')}</dt>
                <dd className="tabular">
                  {fCv.score} ({t('csi.confirmedDistinct')}: {fCv.confirmed_distinct_citizens}, {t('csi.suggestedExcluded')}: {fCv.suggested_reports_excluded})
                </dd>
              </>
            )}
            {fSla && (
              <>
                <dt>{t('csi.f.sla')}</dt>
                <dd className="tabular">
                  {fSla.score} · {t(`csi.sla.${fSla.status}`)}
                  {fSla.active_escalations > 0 && ` (${t('csi.escalations')}: ${fSla.active_escalations})`}
                </dd>
              </>
            )}
          </dl>

          {Array.isArray(data.reasons) && data.reasons.length > 0 && (
            <div className="row" style={{ gap: 4, flexWrap: 'wrap', marginTop: 8 }}>
              {data.reasons.map((r: string) => <span className="detail-chip" key={r}>{t(`csi.r.${r}`)}</span>)}
            </div>
          )}

          {Array.isArray(data.unknown_fields) && data.unknown_fields.length > 0 && (
            <p className="note warn" style={{ marginTop: 8, marginBottom: 0 }}>
              <AlertTriangle size={13} style={{ verticalAlign: '-2px', marginRight: 6 }} />
              {t('csi.unknownNote')}: {data.unknown_fields.map((u: string) => t(`csi.u.${u}`)).join(', ')}
            </p>
          )}

          {data.override_reason && (
            <p className="note" style={{ marginTop: 8, marginBottom: 0 }}>
              <b>{t('csi.overrideActive')}:</b> {data.override_reason}
            </p>
          )}

          {isAdmin && (
            <div className="card subcard" style={{ marginTop: 12, marginBottom: 0 }}>
              <div className="grid two">
                <Field label={t('csi.overrideLevel')}>
                  <select value={nextLevel} onChange={e => setNextLevel(e.target.value)}>
                    <option value="critical">{t('csi.level.critical')}</option>
                    <option value="high">{t('csi.level.high')}</option>
                    <option value="medium">{t('csi.level.medium')}</option>
                    <option value="low">{t('csi.level.low')}</option>
                  </select>
                </Field>
                <Field label={t('csi.overrideReason')}>
                  <input value={reason} onChange={e => setReason(e.target.value)} placeholder={t('csi.overridePlaceholder')} />
                </Field>
              </div>
              <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                <button type="button" className="btn sm primary" disabled={act.busy || reason.trim().length < 5} onClick={submitOverride}>
                  {t('csi.applyOverride')}
                </button>
                <button type="button" className="btn sm" disabled={act.busy} onClick={recalc}>
                  <RefreshCw size={13} /> {t('csi.recalculate')}
                </button>
              </div>
              <Err code={act.error} />
            </div>
          )}

          {isAdmin && Array.isArray(data.history) && data.history.length > 0 && (
            <div style={{ marginTop: 12 }}>
              <small className="muted row" style={{ justifyContent: 'flex-start', gap: 5, fontWeight: 600, marginBottom: 6 }}>
                <History size={13} /> {t('csi.historyTitle')}
              </small>
              <ol className="timeline">
                {data.history.map((h: any) => (
                  <li key={h.id}>
                    <span className={`badge ${TONE[h.priority_level] || 'wait'} nodot`}>{t(`csi.level.${h.priority_level}`)}</span>{' '}
                    <small>
                      {h.previous_priority ? `${h.previous_priority} → ` : ''}{h.trigger} · {h.actor} · {when(h.created_at)}
                      {h.override_reason ? ` — ${h.override_reason}` : ''}
                    </small>
                  </li>
                ))}
              </ol>
            </div>
          )}
        </>
      )}
    </section>
  )
}
