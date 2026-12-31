/* eslint-disable @typescript-eslint/no-explicit-any */
import { useEffect, useState } from 'react'
import { Camera, CheckCircle2, ChevronDown, ChevronUp, ClipboardList, Layers, MapPin, Play, RotateCcw, ShieldCheck, Users, XCircle } from 'lucide-react'
import { api, authorizedPhotoUrl } from './api'
import { useT } from './i18n'
import { Badge, EmptyState, Err, Field, Skeleton, useAction, useLoad } from './ui'

const MAX_STAFF_GPS_ACCURACY_M = 100

type StaffGpsState = 'not_captured' | 'requesting' | 'captured' | 'denied' | 'timeout' | 'unavailable' | 'low_accuracy'

type StaffGpsEntry = {
  state: StaffGpsState
  latitude: number | null
  longitude: number | null
  accuracy: number | null
  measuredAccuracy: number | null
  capturedAt: string | null
}

const EMPTY_STAFF_GPS: StaffGpsEntry = {
  state: 'not_captured',
  latitude: null,
  longitude: null,
  accuracy: null,
  measuredAccuracy: null,
  capturedAt: null,
}

function isValidCoord(lat: unknown, lng: unknown): boolean {
  return (
    typeof lat === 'number' && Number.isFinite(lat) && lat >= -90 && lat <= 90 &&
    typeof lng === 'number' && Number.isFinite(lng) && lng >= -180 && lng <= 180
  )
}

function WorkItemGpsBox({
  entry,
  onDetect,
}: {
  entry: StaffGpsEntry
  onDetect: () => void
}) {
  const { t, when } = useT()
  const { state } = entry
  const badgeTone = state === 'captured' ? 'good' : state === 'requesting' ? 'wait' : state === 'not_captured' ? 'neutral' : 'bad'
  const statusLabel = state === 'low_accuracy' ? t('cg.accuracyInsufficient') : t(`gps.state.${state}`)
  const hasRetried = state !== 'not_captured' && state !== 'requesting'

  return (
    <div className={`card subcard gps-card gps-card-${state}`} role="region" aria-label={t('cg.gpsTitle')} style={{ marginBottom: 10 }}>
      <div className="row between" style={{ gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
        <b className="row" style={{ gap: 6, justifyContent: 'flex-start' }}>
          <MapPin size={15} className="ico-accent" />
          <span>{t('cg.gpsTitle')}</span>
        </b>
        <span className={`badge ${badgeTone}`} role="status" aria-live="polite">{statusLabel}</span>
      </div>

      {state === 'not_captured' && <small className="muted" style={{ display: 'block', marginBottom: 6 }}>{t('cg.gpsUploadFallbackNote')}</small>}
      {state === 'requesting' && <p className="note teal" style={{ margin: '0 0 6px' }}>{t('gps.requestingHint')}</p>}
      {state === 'denied' && <p className="error" role="alert" style={{ margin: '0 0 6px' }}>{t('gps.deniedReason')}</p>}
      {state === 'timeout' && <p className="error" role="alert" style={{ margin: '0 0 6px' }}>{t('gps.timeoutReason')}</p>}
      {state === 'unavailable' && <p className="error" role="alert" style={{ margin: '0 0 6px' }}>{t('cg.gpsUnavailable')}</p>}
      {state === 'low_accuracy' && (
        <p className="error" role="alert" style={{ margin: '0 0 6px' }}>
          {t('cg.accuracyInsufficientDetail')
            .replace('{acc}', String(entry.measuredAccuracy ?? '—'))
            .replace('{max}', String(MAX_STAFF_GPS_ACCURACY_M))}
        </p>
      )}
      {state === 'captured' && entry.latitude !== null && entry.longitude !== null && entry.accuracy !== null && (
        <div className="gps-details" style={{ marginBottom: 6 }}>
          <dl>
            <dt>{t('gps.latitude')}</dt><dd className="mono">{entry.latitude.toFixed(6)}</dd>
            <dt>{t('gps.longitude')}</dt><dd className="mono">{entry.longitude.toFixed(6)}</dd>
            <dt>{t('gps.accuracy')}</dt><dd className="tabular">±{Math.round(entry.accuracy)} m</dd>
            {entry.capturedAt && <><dt>{t('gps.capturedAt')}</dt><dd>{when(entry.capturedAt)}</dd></>}
          </dl>
          <small className="muted" style={{ display: 'block', marginTop: 4 }}>{t('cg.gpsDeviceReported')}</small>
        </div>
      )}

      <button
        type="button"
        className={`btn sm ${state === 'captured' ? 'accent' : 'primary'}`}
        disabled={state === 'requesting'}
        onClick={onDetect}
      >
        {hasRetried
          ? <><RotateCcw size={14} /> {t('cg.retryLocation')}</>
          : <><MapPin size={14} /> {state === 'requesting' ? t('gps.state.requesting') : t('cg.detectLocation')}</>}
      </button>
    </div>
  )
}

function WorkItemPhoto({ id, caption }: { id: number; caption: string }) {
  const { t } = useT()
  const [src, setSrc] = useState('')
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let active = true
    let url = ''
    authorizedPhotoUrl(`/community/work-items/evidence/${id}/photo`)
      .then(u => {
        if (!active) { URL.revokeObjectURL(u); return }
        url = u
        setSrc(u)
      })
      .catch(() => { if (active) setFailed(true) })
    return () => { active = false; if (url) URL.revokeObjectURL(url) }
  }, [id])

  if (failed || !src) {
    return (
      <div className="photo-fallback" role="img" aria-label={t('photoUnavailable')}>
        <Camera size={18} aria-hidden="true" />
        <span>{t('photoUnavailable')}</span>
      </div>
    )
  }
  return (
    <figure>
      <a href={src} target="_blank" rel="noreferrer"><img src={src} alt={caption} /></a>
      <figcaption>{caption}</figcaption>
    </figure>
  )
}

function StatusChip({ status }: { status: string }) {
  const { t } = useT()
  if (status === 'Pending Assignment') return <span className="badge wait">{t('cg.status.pending_assignment')}</span>
  if (status === 'Cancelled') return <span className="badge bad">{t('cg.status.cancelled')}</span>
  return <Badge status={status} />
}

export function ConsolidatedWorkItemsPanel({ user, open }: { user: any; open: (ref: string) => void }) {
  const { t, when } = useT()
  const [statusFilter, setStatusFilter] = useState('')
  const query = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : ''
  const { data, error, reload } = useLoad<any[]>(`/community/work-items${query}`)
  const users = useLoad<any[]>(user.role === 'admin' ? '/admin/users' : '/staff/notifications')
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})
  const [noteByCode, setNoteByCode] = useState<Record<string, string>>({})
  const [officerByCode, setOfficerByCode] = useState<Record<string, string>>({})
  const [qualityByCode, setQualityByCode] = useState<Record<string, number>>({})
  const [evKindByCode, setEvKindByCode] = useState<Record<string, 'before' | 'after'>>({})
  const [excludedByCode, setExcludedByCode] = useState<Record<string, string[]>>({})
  const [exclReason, setExclReason] = useState<Record<string, string>>({})
  const [gpsByCode, setGpsByCode] = useState<Record<string, StaffGpsEntry>>({})
  const [gpsWarningByCode, setGpsWarningByCode] = useState<Record<string, boolean>>({})
  const act = useAction()

  const officers = user.role === 'admin' && Array.isArray(users.data)
    ? users.data.filter((u: any) => u.role === 'officer' && u.active)
    : []

  const toggleExpand = (code: string) => setExpanded(prev => ({ ...prev, [code]: !prev[code] }))

  const toggleExcludeCheck = (code: string, compRef: string) => {
    setExcludedByCode(prev => {
      const cur = prev[code] || []
      const next = cur.includes(compRef) ? cur.filter(x => x !== compRef) : [...cur, compRef]
      return { ...prev, [code]: next }
    })
  }

  const detectWorkItemLocation = (code: string) => {
    if (typeof navigator === 'undefined' || !navigator.geolocation || typeof navigator.geolocation.getCurrentPosition !== 'function') {
      setGpsByCode(prev => ({ ...prev, [code]: { ...EMPTY_STAFF_GPS, state: 'unavailable' } }))
      setGpsWarningByCode(prev => ({ ...prev, [code]: true }))
      return
    }
    setGpsByCode(prev => ({ ...prev, [code]: { ...EMPTY_STAFF_GPS, state: 'requesting' } }))
    navigator.geolocation.getCurrentPosition(
      pos => {
        const coords = pos?.coords
        const lat = coords?.latitude
        const lng = coords?.longitude
        const acc = coords?.accuracy
        if (!isValidCoord(lat, lng) || typeof acc !== 'number' || !Number.isFinite(acc) || acc <= 0) {
          setGpsByCode(prev => ({ ...prev, [code]: { ...EMPTY_STAFF_GPS, state: 'unavailable' } }))
          setGpsWarningByCode(prev => ({ ...prev, [code]: true }))
          return
        }
        if (acc > MAX_STAFF_GPS_ACCURACY_M) {
          setGpsByCode(prev => ({
            ...prev,
            [code]: { ...EMPTY_STAFF_GPS, state: 'low_accuracy', measuredAccuracy: Math.round(acc) },
          }))
          setGpsWarningByCode(prev => ({ ...prev, [code]: true }))
          return
        }
        const tsMs = typeof pos?.timestamp === 'number' && Number.isFinite(pos.timestamp) && pos.timestamp > 0
          ? pos.timestamp
          : Date.now()
        setGpsByCode(prev => ({
          ...prev,
          [code]: {
            state: 'captured',
            latitude: lat,
            longitude: lng,
            accuracy: Number(acc.toFixed(2)),
            measuredAccuracy: Number(acc.toFixed(2)),
            capturedAt: new Date(tsMs).toISOString(),
          },
        }))
        setGpsWarningByCode(prev => ({ ...prev, [code]: false }))
      },
      err => {
        const errCode = Number((err as { code?: number } | null)?.code)
        const nextState: StaffGpsState = errCode === 1 ? 'denied' : errCode === 3 ? 'timeout' : 'unavailable'
        setGpsByCode(prev => ({ ...prev, [code]: { ...EMPTY_STAFF_GPS, state: nextState } }))
        setGpsWarningByCode(prev => ({ ...prev, [code]: true }))
      },
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 },
    )
  }

  const uploadEvidence = (code: string, file: File, kind: 'before' | 'after' | 'inspection') => {
    void act.run(async () => {
      const entry = gpsByCode[code] || EMPTY_STAFF_GPS
      // Only send coordinates when explicitly captured with acceptable accuracy (<= 100 m).
      // Never substitute default/demo coordinates and never send low-accuracy coords as GPS evidence.
      const hasValidGps = (
        entry.state === 'captured' &&
        entry.latitude !== null &&
        entry.longitude !== null &&
        entry.accuracy !== null &&
        entry.accuracy <= MAX_STAFF_GPS_ACCURACY_M
      )
      setGpsWarningByCode(prev => ({ ...prev, [code]: !hasValidGps }))
      const fd = new FormData()
      if (kind !== 'inspection') fd.append('kind', kind)
      fd.append('gps_available', hasValidGps ? 'true' : 'false')
      if (hasValidGps) {
        fd.append('latitude', String(entry.latitude))
        fd.append('longitude', String(entry.longitude))
        fd.append('accuracy', String(entry.accuracy))
      }
      fd.append('captured_at', hasValidGps && entry.capturedAt ? entry.capturedAt : new Date().toISOString())
      fd.append('photo', file)
      const path = kind === 'inspection'
        ? `/community/work-items/${code}/inspect-photo`
        : `/community/work-items/${code}/evidence`
      await api('POST', path, fd)
      reload()
    })
  }

  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <h3>{t('cg.title')}</h3>
          <small className="muted">{t('cg.subtitle')}</small>
        </div>
        <select aria-label={t('status')} value={statusFilter} onChange={e => setStatusFilter(e.target.value)}>
          <option value="">{t('status')}: {t('all')}</option>
          {['Pending Assignment', 'Assigned', 'In Progress', 'Resolution Under Verification', 'Pending Admin Approval', 'Resolved'].map(s => (
            <option key={s} value={s}>{s === 'Pending Assignment' ? t('cg.status.pending_assignment') : t(`s.${s}`)}</option>
          ))}
        </select>
      </div>
      <Err code={error || act.error} />
      {!data ? <Skeleton /> : data.length === 0 ? <EmptyState message={t('cg.empty')} icon={<ClipboardList size={22} />} /> : (
        <div className="stack">
          {data.map(wi => {
            const code = wi.work_item_code
            const note = noteByCode[code] || ''
            const canSubmitNote = note.trim().length >= 5 && !act.busy
            const isOpen = Boolean(expanded[code])
            const priTone = ['critical', 'high'].includes(wi.priority_level) ? 'bad' : wi.priority_level === 'low' ? 'good' : 'wait'
            const evKind = evKindByCode[code] || 'after'
            const checkedExcl = excludedByCode[code] || []
            const activeMembers = (wi.members || []).filter((m: any) => m.member_status === 'active')

            return (
              <section className="card" key={code}>
                <div className="row between" style={{ flexWrap: 'wrap', gap: 8, marginBottom: 8 }}>
                  <div>
                    <div className="row" style={{ gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                      <small className="mono pub-card-ref">{code}</small>
                      {wi.group_code && <span className="detail-chip mono">{wi.group_code}</span>}
                      <span className={`badge ${priTone} nodot`}>{t('cg.priorityAi')}: {t(`csi.level.${wi.priority_level || 'medium'}`)}</span>
                    </div>
                    <h3 style={{ margin: '4px 0 2px' }}>{wi.title}</h3>
                    <small className="muted">
                      {wi.location_label || '—'} · {t(`c.${wi.category}`)} / {t(`sc.${wi.subcategory || 'general'}`)}
                    </small>
                  </div>
                  <StatusChip status={wi.status} />
                </div>

                <dl>
                  <dt>{t('cg.affectedCitizens')}</dt><dd className="tabular">{wi.affected_citizen_count}</dd>
                  <dt>{t('cg.linkedComplaints')}</dt>
                  <dd className="tabular">
                    {wi.linked_complaint_count}
                    {wi.excluded_complaint_count > 0 && <> · <small className="muted">{t('cg.excludedCount')}: {wi.excluded_complaint_count}</small></>}
                  </dd>
                  <dt>{t('department')}</dt><dd>{wi.department ? t(`d.${wi.department}`) : '—'}</dd>
                  <dt>{t('officer')}</dt><dd>{wi.assigned_officer_name ? `${wi.assigned_officer_name} (${wi.assigned_officer_login})` : t('cg.unassigned')}</dd>
                  {wi.verifier_login && <><dt>{t('role_verifier')}</dt><dd>{wi.verifier_login}{wi.quality ? ` · ${wi.quality}/5` : ''}</dd></>}
                  {wi.ai_verification_status && (
                    <>
                      <dt>{t('aiv.title')}</dt>
                      <dd>
                        <span className={`badge nodot ${wi.ai_verification_status === 'ai_recommended_approve' ? 'good' : wi.ai_verification_status === 'ai_rejected_rework' ? 'bad' : 'wait'}`}>
                          {t(`aiv.verdict.${wi.ai_verification_status}`)}
                        </span>
                      </dd>
                    </>
                  )}
                  {wi.resolution_summary && <><dt>{t('cg.resolutionSummary')}</dt><dd>{wi.resolution_summary}</dd></>}
                </dl>

                {wi.ai_verification && (
                  <div className={`note ${wi.ai_verification.verdict === 'ai_recommended_approve' ? 'teal' : wi.ai_verification.verdict === 'ai_rejected_rework' ? 'bad' : 'warn'}`} style={{ marginTop: 8 }}>
                    <b>{t('aiv.title')}:</b> {wi.ai_verification.summary}
                    <br /><small className="muted">{t('aiv.metadataCaveat')}</small>
                  </div>
                )}

                {wi.escalation && (
                  <div className={`note ${wi.escalation.pending ? 'warn' : 'info'}`} style={{ marginTop: 8 }}>
                    <b>{t('aiv.escalationInfo')} ({wi.escalation.by}):</b> {wi.escalation.reason}
                  </div>
                )}

                <button type="button" className="btn sm" style={{ marginTop: 8 }} onClick={() => toggleExpand(code)}>
                  {isOpen ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                  {isOpen ? t('cg.hideLinked') : t('cg.showLinked')} ({(wi.members || []).length})
                </button>

                {isOpen && (
                  <div className="table compact" style={{ marginTop: 10 }}>
                    <table>
                      <thead>
                        <tr>
                          <th>{t('complaintId')}</th>
                          <th>{t('status')}</th>
                          <th>{t('cg.memberState')}</th>
                          <th>{t('area')}</th>
                          <th />
                        </tr>
                      </thead>
                      <tbody>
                        {(wi.members || []).map((m: any) => (
                          <tr key={m.complaint_ref}>
                            <td><button type="button" className="link mono" onClick={() => open(m.complaint_ref)}>{m.complaint_ref}</button></td>
                            <td><Badge status={m.status} /></td>
                            <td><span className={`badge ${m.member_status === 'resolved_with_group' ? 'good' : m.member_status === 'excluded' ? 'bad' : 'info'} nodot`}>{t(`cg.mem.${m.member_status}`)}</span></td>
                            <td>{[m.ward, m.area, m.landmark].filter(Boolean).join(', ') || '—'}</td>
                            <td>
                              {user.role === 'admin' && m.member_status === 'active' && wi.status !== 'Resolved' && (
                                <div className="row" style={{ gap: 4 }}>
                                  <input
                                    style={{ width: 150, fontSize: 12 }}
                                    placeholder={t('cg.excludeReason')}
                                    value={exclReason[`${code}:${m.complaint_ref}`] || ''}
                                    onChange={e => setExclReason(prev => ({ ...prev, [`${code}:${m.complaint_ref}`]: e.target.value }))}
                                  />
                                  <button
                                    type="button"
                                    className="btn sm danger"
                                    disabled={act.busy || (exclReason[`${code}:${m.complaint_ref}`] || '').trim().length < 5}
                                    onClick={() => void act.run(async () => {
                                      await api('POST', `/community/work-items/${code}/members/${m.complaint_ref}/exclude`, {
                                        reason: (exclReason[`${code}:${m.complaint_ref}`] || '').trim(),
                                      })
                                      reload()
                                    })}
                                  >
                                    {t('cg.separate')}
                                  </button>
                                </div>
                              )}
                              {m.exclusion_reason && <small className="muted">{m.exclusion_reason}</small>}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                {Array.isArray(wi.evidence) && wi.evidence.length > 0 && (
                  <div className="photos" style={{ marginTop: 12 }}>
                    {wi.evidence.map((e: any) => (
                      <div className="evidence-item" key={e.id}>
                        <WorkItemPhoto id={e.id} caption={`${t(e.kind)} · ${e.by}`} />
                        <small className="mono">SHA-256 {String(e.sha256).slice(0, 12)}…</small>
                        {e.gps_available === false || e.latitude == null ? (
                          <div><span className="badge wait nodot">{t('cg.gpsUnavailable')}</span></div>
                        ) : (
                          <small className="muted">{t('cg.gpsDeviceReported')}: {Number(e.latitude).toFixed(5)}, {Number(e.longitude).toFixed(5)}</small>
                        )}
                      </div>
                    ))}
                  </div>
                )}
                {gpsWarningByCode[code] && (
                  <p className="note warn" role="status" style={{ marginTop: 8 }}>{t('cg.gpsUnavailable')}</p>
                )}

                {/* ── ADMIN ACTIONS ── */}
                {user.role === 'admin' && wi.status !== 'Resolved' && wi.status !== 'Cancelled' && (
                  <div className="card subcard" style={{ marginTop: 12, marginBottom: 0 }}>
                    <div className="row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'flex-end' }}>
                      <Field label={t('cg.assignOfficer')}>
                        <select
                          value={officerByCode[code] || String(wi.assigned_officer_id || '')}
                          onChange={e => setOfficerByCode(prev => ({ ...prev, [code]: e.target.value }))}
                        >
                          <option value="">{t('choose')}</option>
                          {officers.map((o: any) => (
                            <option key={o.id} value={String(o.id)}>{o.name} ({o.login_id}) · {o.department ? t(`d.${o.department}`) : '—'}</option>
                          ))}
                        </select>
                      </Field>
                      <button
                        type="button"
                        className="btn sm primary"
                        disabled={act.busy || !(officerByCode[code] || wi.assigned_officer_id)}
                        onClick={() => void act.run(async () => {
                          await api('POST', `/community/work-items/${code}/assign`, {
                            officer_id: Number(officerByCode[code] || wi.assigned_officer_id),
                            note: note.trim(),
                          })
                          reload()
                        })}
                      >
                        {t('assign')}
                      </button>
                    </div>

                    {['Pending Admin Approval', 'Resolution Under Verification'].includes(wi.status) && (
                      <div style={{ marginTop: 10 }}>
                        {wi.status === 'Pending Admin Approval' && activeMembers.length > 0 && (
                          <div style={{ marginBottom: 8 }}>
                            <small className="muted">{t('cg.excludeUnresolvedHint')}</small>
                            <div className="row" style={{ gap: 8, flexWrap: 'wrap', marginTop: 4 }}>
                              {activeMembers.map((m: any) => (
                                <label className="check" key={m.complaint_ref} style={{ margin: 0 }}>
                                  <input
                                    type="checkbox"
                                    checked={checkedExcl.includes(m.complaint_ref)}
                                    onChange={() => toggleExcludeCheck(code, m.complaint_ref)}
                                  />
                                  <span className="mono">{m.complaint_ref}</span>
                                </label>
                              ))}
                            </div>
                          </div>
                        )}
                        <Field label={t('cg.actionNote')}>
                          <input
                            value={note}
                            onChange={e => setNoteByCode(prev => ({ ...prev, [code]: e.target.value }))}
                            placeholder={t('cg.actionNotePlaceholder')}
                          />
                        </Field>
                        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                          {wi.status === 'Pending Admin Approval' && (
                            <button
                              type="button"
                              className="btn sm accent"
                              disabled={!canSubmitNote || Boolean(wi.escalated_to_verifier)}
                              onClick={() => void act.run(async () => {
                                await api('POST', `/community/work-items/${code}/final-decide`, {
                                  action: 'final_approve',
                                  note: note.trim(),
                                  excluded_refs: checkedExcl,
                                })
                                setNoteByCode(prev => ({ ...prev, [code]: '' }))
                                setExcludedByCode(prev => ({ ...prev, [code]: [] }))
                                reload()
                              })}
                            >
                              <ShieldCheck size={14} /> {t('cg.finalApprove')}
                            </button>
                          )}
                          {!wi.escalated_to_verifier && ['Pending Admin Approval', 'In Progress', 'Resolution Under Verification'].includes(wi.status) && (
                            <button
                              type="button"
                              className="btn sm warn"
                              disabled={!canSubmitNote}
                              onClick={() => void act.run(async () => {
                                await api('POST', `/community/work-items/${code}/escalate`, {
                                  text: note.trim(),
                                })
                                setNoteByCode(prev => ({ ...prev, [code]: '' }))
                                reload()
                              })}
                            >
                              <ShieldCheck size={14} /> {t('aiv.escalateBtn')}
                            </button>
                          )}
                          <button
                            type="button"
                            className="btn sm danger"
                            disabled={!canSubmitNote}
                            onClick={() => void act.run(async () => {
                              await api('POST', `/community/work-items/${code}/final-decide`, {
                                action: 'return_rework',
                                note: note.trim(),
                                excluded_refs: [],
                              })
                              setNoteByCode(prev => ({ ...prev, [code]: '' }))
                              reload()
                            })}
                          >
                            <XCircle size={14} /> {t('cg.returnRework')}
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {/* ── OFFICER ACTIONS ── */}
                {user.role === 'officer' && wi.status !== 'Resolved' && wi.status !== 'Cancelled' && (
                  <div className="card subcard" style={{ marginTop: 12, marginBottom: 0 }}>
                    {wi.status === 'Assigned' && (
                      <button
                        type="button"
                        className="btn sm primary"
                        disabled={act.busy}
                        onClick={() => void act.run(async () => {
                          await api('POST', `/community/work-items/${code}/start`)
                          reload()
                        })}
                      >
                        <Play size={14} /> {t('cg.acceptStart')}
                      </button>
                    )}
                    {wi.status === 'In Progress' && (
                      <div className="stack" style={{ gap: 8 }}>
                        <WorkItemGpsBox
                          entry={gpsByCode[code] || EMPTY_STAFF_GPS}
                          onDetect={() => detectWorkItemLocation(code)}
                        />
                        <div className="row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'flex-end' }}>
                          <Field label={t('evidence')}>
                            <select value={evKind} onChange={e => setEvKindByCode(prev => ({ ...prev, [code]: e.target.value as 'before' | 'after' }))}>
                              <option value="before">{t('before')}</option>
                              <option value="after">{t('after')}</option>
                            </select>
                          </Field>
                          <label className="btn sm" style={{ cursor: 'pointer' }}>
                            <Camera size={14} /> {t('cg.uploadProof')}
                            <input
                              type="file"
                              accept="image/*"
                              style={{ display: 'none' }}
                              onChange={e => {
                                const f = e.target.files?.[0]
                                if (f) uploadEvidence(code, f, evKind)
                                e.target.value = ''
                              }}
                            />
                          </label>
                        </div>
                        <Field label={t('cg.actionNote')}>
                          <input
                            value={note}
                            onChange={e => setNoteByCode(prev => ({ ...prev, [code]: e.target.value }))}
                            placeholder={t('cg.officerNotePlaceholder')}
                          />
                        </Field>
                        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                          <button
                            type="button"
                            className="btn sm"
                            disabled={!canSubmitNote}
                            onClick={() => void act.run(async () => {
                              await api('POST', `/community/work-items/${code}/progress`, { text: note.trim() })
                              setNoteByCode(prev => ({ ...prev, [code]: '' }))
                              reload()
                            })}
                          >
                            {t('cg.addProgress')}
                          </button>
                          <button
                            type="button"
                            className="btn sm accent"
                            disabled={!canSubmitNote}
                            onClick={() => void act.run(async () => {
                              await api('POST', `/community/work-items/${code}/submit`, { text: note.trim() })
                              setNoteByCode(prev => ({ ...prev, [code]: '' }))
                              reload()
                            })}
                          >
                            <CheckCircle2 size={14} /> {t('cg.submitResolution')}
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {/* ── VERIFIER ACTIONS ── */}
                {user.role === 'verifier' && wi.status === 'Resolution Under Verification' && (
                  <div className="card subcard" style={{ marginTop: 12, marginBottom: 0 }}>
                    <WorkItemGpsBox
                      entry={gpsByCode[code] || EMPTY_STAFF_GPS}
                      onDetect={() => detectWorkItemLocation(code)}
                    />
                    <div className="row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center', marginBottom: 8 }}>
                      <label className="btn sm" style={{ cursor: 'pointer' }}>
                        <Camera size={14} /> {t('cg.uploadInspection')}
                        <input
                          type="file"
                          accept="image/*"
                          style={{ display: 'none' }}
                          onChange={e => {
                            const f = e.target.files?.[0]
                            if (f) uploadEvidence(code, f, 'inspection')
                            e.target.value = ''
                          }}
                        />
                      </label>
                      <Field label={t('quality')}>
                        <select value={qualityByCode[code] || 3} onChange={e => setQualityByCode(prev => ({ ...prev, [code]: Number(e.target.value) }))}>
                          {[1, 2, 3, 4, 5].map(q => <option key={q} value={q}>{q}/5</option>)}
                        </select>
                      </Field>
                    </div>
                    <Field label={t('cg.actionNote')}>
                      <input
                        value={note}
                        onChange={e => setNoteByCode(prev => ({ ...prev, [code]: e.target.value }))}
                        placeholder={t('cg.verifierNotePlaceholder')}
                      />
                    </Field>
                    <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                      <button
                        type="button"
                        className="btn sm accent"
                        disabled={!canSubmitNote}
                        onClick={() => void act.run(async () => {
                          await api('POST', `/community/work-items/${code}/review`, {
                            approve: true,
                            quality: qualityByCode[code] || 3,
                            text: note.trim(),
                          })
                          setNoteByCode(prev => ({ ...prev, [code]: '' }))
                          reload()
                        })}
                      >
                        <CheckCircle2 size={14} /> {t('cg.verifyApprove')}
                      </button>
                      <button
                        type="button"
                        className="btn sm danger"
                        disabled={!canSubmitNote}
                        onClick={() => void act.run(async () => {
                          await api('POST', `/community/work-items/${code}/review`, {
                            approve: false,
                            quality: 1,
                            text: note.trim(),
                          })
                          setNoteByCode(prev => ({ ...prev, [code]: '' }))
                          reload()
                        })}
                      >
                        <XCircle size={14} /> {t('cg.verifyReject')}
                      </button>
                    </div>
                  </div>
                )}

                {Array.isArray(wi.history) && wi.history.length > 0 && (
                  <details style={{ marginTop: 10 }}>
                    <summary style={{ cursor: 'pointer', fontSize: 13 }}>{t('history')} ({wi.history.length})</summary>
                    <ol className="timeline" style={{ marginTop: 8 }}>
                      {wi.history.map((h: any, idx: number) => (
                        <li key={idx}>
                          <b>{h.action}</b> · <small>{h.actor} ({h.actor_role}) · {when(h.at)}</small>
                          {h.note && <p style={{ margin: '2px 0 0' }}>{h.note}</p>}
                        </li>
                      ))}
                    </ol>
                  </details>
                )}
              </section>
            )
          })}
        </div>
      )}
    </div>
  )
}

export function CommunityGroupsPanel({ open, user }: { open: (ref: string) => void; user?: any }) {
  const { t, when } = useT()
  const [statusFilter, setStatusFilter] = useState('')
  const query = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : ''
  const { data, error, reload } = useLoad<any[]>(`/community/groups${query}`)
  const [noteByGroup, setNoteByGroup] = useState<Record<string, string>>({})
  const [wiVersion, setWiVersion] = useState(0)
  const act = useAction()

  const decideGroup = (groupCode: string, decision: 'confirm' | 'reject') => {
    const note = (noteByGroup[groupCode] || '').trim()
    if (note.length < 5) return
    void act.run(async () => {
      await api('POST', `/community/groups/${groupCode}/decision`, { decision, note })
      setNoteByGroup(prev => ({ ...prev, [groupCode]: '' }))
      reload()
      setWiVersion(v => v + 1)
    })
  }

  const decideMember = (groupCode: string, compRef: string, decision: 'confirm' | 'reject') => {
    const note = (noteByGroup[groupCode] || '').trim()
    if (note.length < 5) return
    void act.run(async () => {
      await api('POST', `/community/groups/${groupCode}/members/${compRef}/decision`, { decision, note })
      setNoteByGroup(prev => ({ ...prev, [groupCode]: '' }))
      reload()
      setWiVersion(v => v + 1)
    })
  }

  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <h2>{t('cv.title')}</h2>
          <small className="muted">{t('cv.subtitle')}</small>
        </div>
        <select aria-label={t('status')} value={statusFilter} onChange={e => setStatusFilter(e.target.value)}>
          <option value="">{t('status')}: {t('all')}</option>
          <option value="pending_review">{t('cv.status.pending_review')}</option>
          <option value="confirmed">{t('cv.status.confirmed')}</option>
          <option value="rejected">{t('cv.status.rejected')}</option>
        </select>
      </div>
      <p className="note teal">{t('cv.safetyNote')}</p>
      <Err code={error || act.error} />
      {!data ? <Skeleton /> : data.length === 0 ? <EmptyState message={t('cv.empty')} icon={<Users size={22} />} /> : (
        <div className="stack">
          {data.map(g => {
            const note = noteByGroup[g.group_code] || ''
            const canDecide = note.trim().length >= 5 && !act.busy
            const tone = g.status === 'confirmed' ? 'good' : g.status === 'rejected' ? 'bad' : 'wait'
            const confTone = g.confidence_level === 'high' ? 'good' : g.confidence_level === 'medium' ? 'wait' : 'neutral'
            return (
              <section className="card" key={g.group_code}>
                <div className="row between" style={{ flexWrap: 'wrap', gap: 8, marginBottom: 8 }}>
                  <div>
                    <small className="mono pub-card-ref">{g.group_code}</small>
                    <h3 style={{ margin: '2px 0' }}>{t(`c.${g.category}`)} / {t(`sc.${g.subcategory || 'general'}`)}</h3>
                    <small className="muted">
                      {[g.area_label, g.landmark_label].filter(Boolean).join(', ') || '—'}
                      {g.first_reported_at && <> · {when(g.first_reported_at)} → {when(g.latest_reported_at || g.first_reported_at)}</>}
                    </small>
                  </div>
                  <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
                    {g.work_item?.work_item_code && <span className="badge info nodot mono">{g.work_item.work_item_code}</span>}
                    <span className={`badge ${tone}`}>{t(`cv.status.${g.status}`)}</span>
                    <span className={`badge ${confTone} nodot`}>{t(`cv.conf.${g.confidence_level}`)} ({Math.round((g.confidence_score || 0) * 100)}%)</span>
                  </div>
                </div>

                <dl>
                  <dt>{t('cv.primaryRef')}</dt>
                  <dd>{g.primary_complaint_ref ? <button type="button" className="link mono" onClick={() => open(g.primary_complaint_ref)}>{g.primary_complaint_ref}</button> : '—'}</dd>
                  <dt>{t('cv.confirmedReports')}</dt><dd className="tabular">{g.confirmed_report_count} ({t('cv.distinctCitizens')}: {g.distinct_citizen_count})</dd>
                  <dt>{t('cv.suggestedReports')}</dt><dd className="tabular">{g.suggested_report_count}</dd>
                  <dt>{t('cv.priorityFactor')}</dt>
                  <dd className="tabular">
                    {Math.round((g.priority_signal?.report_count_factor || 0) * 100)}% <small className="muted">({t('cv.advisoryOnly')})</small>
                  </dd>
                </dl>

                {Array.isArray(g.explanation) && g.explanation.length > 0 && (
                  <div className="row" style={{ gap: 4, flexWrap: 'wrap', marginTop: 8 }}>
                    {g.explanation.map((r: string) => <span className="detail-chip" key={r}>{t(`cv.reason.${r}`)}</span>)}
                  </div>
                )}

                {Array.isArray(g.members) && g.members.length > 0 && (
                  <div className="table compact" style={{ marginTop: 12 }}>
                    <table>
                      <thead>
                        <tr>
                          <th>{t('complaintId')}</th>
                          <th>{t('status')}</th>
                          <th>{t('cv.matchStatus')}</th>
                          <th>{t('cv.distance')}</th>
                          <th>{t('cv.timeGap')}</th>
                          <th />
                        </tr>
                      </thead>
                      <tbody>
                        {g.members.map((m: any) => (
                          <tr key={m.complaint_ref}>
                            <td><button type="button" className="link mono" onClick={() => open(m.complaint_ref)}>{m.complaint_ref}</button></td>
                            <td><Badge status={m.status} /></td>
                            <td><span className={`badge ${m.match_status === 'confirmed' || m.match_status === 'primary' ? 'good' : m.match_status === 'rejected' ? 'bad' : 'wait'} nodot`}>{t(`cv.mem.${m.match_status}`)}</span></td>
                            <td className="tabular">{m.distance_m != null ? `${Math.round(m.distance_m)} m` : '—'}</td>
                            <td className="tabular">{m.hours_apart != null ? `${m.hours_apart} h` : '—'}</td>
                            <td>
                              {m.match_status === 'suggested' && (
                                <div className="row" style={{ gap: 4 }}>
                                  <button type="button" className="btn sm accent" disabled={!canDecide} onClick={() => decideMember(g.group_code, m.complaint_ref, 'confirm')}>
                                    <CheckCircle2 size={13} /> {t('cv.confirm')}
                                  </button>
                                  <button type="button" className="btn sm danger" disabled={!canDecide} onClick={() => decideMember(g.group_code, m.complaint_ref, 'reject')}>
                                    <XCircle size={13} /> {t('cv.reject')}
                                  </button>
                                </div>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                {g.status === 'pending_review' && (
                  <div className="card subcard" style={{ marginTop: 12, marginBottom: 0 }}>
                    <Field label={t('cv.decisionNote')}>
                      <input
                        value={note}
                        onChange={e => setNoteByGroup(prev => ({ ...prev, [g.group_code]: e.target.value }))}
                        placeholder={t('cv.decisionNotePlaceholder')}
                      />
                    </Field>
                    <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                      <button type="button" className="btn sm accent" disabled={!canDecide} onClick={() => decideGroup(g.group_code, 'confirm')}>
                        <CheckCircle2 size={14} /> {t('cv.confirmGroup')}
                      </button>
                      <button type="button" className="btn sm danger" disabled={!canDecide} onClick={() => decideGroup(g.group_code, 'reject')}>
                        <XCircle size={14} /> {t('cv.rejectGroup')}
                      </button>
                    </div>
                  </div>
                )}
              </section>
            )
          })}
        </div>
      )}
      {user && (
        <div style={{ marginTop: 16 }}>
          <ConsolidatedWorkItemsPanel key={wiVersion} user={user} open={open} />
        </div>
      )}
    </div>
  )
}

export function ComplaintCommunityCard({ complaintRef, role }: { complaintRef: string; role: string }) {
  const { t } = useT()
  const { data } = useLoad<{ group: any; member_status?: string }>(`/community/complaints/${complaintRef}`)
  const g = data?.group
  if (!g) return null
  return (
    <div className="note teal" style={{ marginTop: 10 }}>
      <b className="row" style={{ justifyContent: 'flex-start', gap: 6, marginBottom: 4 }}>
        <Layers size={15} /> {t('cv.linkedTitle')}: <span className="mono">{g.group_code}</span>
        {g.work_item?.work_item_code && <span className="badge info nodot mono">{g.work_item.work_item_code}</span>}
      </b>
      <p style={{ margin: 0 }}>
        {t('cv.status.' + g.status)} · {t('cv.confirmedReports')}: <b className="tabular">{g.confirmed_report_count}</b>
        {g.suggested_report_count > 0 && <> · {t('cv.suggestedReports')}: <b className="tabular">{g.suggested_report_count}</b></>}
        {g.work_item?.status && <> · {t('cg.title')}: <b>{g.work_item.status}</b></>}
      </p>
      <small className="muted" style={{ display: 'block', marginTop: 4 }}>
        {role === 'verifier' ? t('cv.verifierIndependentNote') : t('cv.notVerifiedNote')}
      </small>
    </div>
  )
}
