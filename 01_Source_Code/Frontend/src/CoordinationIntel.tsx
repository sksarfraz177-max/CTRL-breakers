/* eslint-disable @typescript-eslint/no-explicit-any */
import { useState } from 'react'
import { AlertTriangle, Clock, GitBranch, RefreshCw, ShieldAlert } from 'lucide-react'
import { api } from './api'
import { useT } from './i18n'
import { EmptyState, Err, Skeleton, Stat, useAction, useLoad } from './ui'

export function CoordinationIntel({ open }: { open: (ref: string) => void }) {
  const { t, when } = useT()
  const { data, error, loading, reload } = useLoad<any>('/admin/coordination/intelligence')
  const act = useAction()
  const [reasons, setReasons] = useState<Record<string, string>>({})
  const [localErr, setLocalErr] = useState('')
  const [msg, setMsg] = useState('')

  if (!data && loading) return <Skeleton />
  if (!data && error) return <Err code={error} />

  const sum = data?.summary ?? {}
  const loops: any[] = data?.loops ?? []
  const overdue: any[] = data?.overdue_tasks ?? []
  const atRisk: any[] = data?.at_risk_tasks ?? []
  const blocked: any[] = data?.blocked_tasks ?? []
  const bottlenecks: any[] = data?.bottlenecks ?? []
  const recs: any[] = data?.recommendations ?? []
  const decisions: any[] = data?.recent_decisions ?? []

  const decide = (rec: any, decision: 'approve' | 'escalate' | 'dismiss') => {
    const reason = (reasons[rec.dedup_key] || '').trim()
    setLocalErr('')
    setMsg('')
    if (reason.length < 5) {
      setLocalErr(t('coord.intel.reasonMinLen'))
      return
    }
    act.run(async () => {
      await api('POST', '/admin/coordination/intelligence/decision', {
        dedup_key: rec.dedup_key,
        complaint_ref: rec.ref,
        recommendation_type: rec.type,
        decision,
        reason,
      })
      setReasons(prev => ({ ...prev, [rec.dedup_key]: '' }))
      setMsg(t('coord.intel.recorded'))
      reload()
    })
  }

  return (
    <>
      <p className="note teal">
        <ShieldAlert size={15} style={{ verticalAlign: '-3px', marginRight: 6 }} />
        {t('coord.intel.noAutoNotice')}
      </p>

      <div className="grid stats six">
        <Stat label={t('coord.intel.activeLoops')} value={sum.active_loops ?? 0} icon={<RefreshCw size={18} />} tone="red" />
        <Stat label={t('coord.intel.overdueTasks')} value={sum.overdue_tasks ?? 0} icon={<Clock size={18} />} tone="red" />
        <Stat label={t('coord.intel.atRiskTasks')} value={sum.at_risk_tasks ?? 0} icon={<AlertTriangle size={18} />} tone="amber" />
        <Stat label={t('coord.intel.blockedTasks')} value={sum.blocked_tasks ?? 0} icon={<GitBranch size={18} />} tone="amber" />
        <Stat label={t('coord.intel.stalledComplaints')} value={sum.stalled_complaints ?? 0} icon={<Clock size={18} />} tone="navy" />
        <Stat label={t('coord.intel.bottlenecks')} value={sum.bottlenecks ?? 0} icon={<ShieldAlert size={18} />} tone="teal" />
      </div>

      {msg && <p className="ok" role="status">{msg}</p>}
      {localErr && <p className="error" role="alert">{localErr}</p>}
      <Err code={act.error} />

      <section className="card">
        <div className="card-title"><RefreshCw size={17} style={{ color: 'var(--danger-ink)' }} /><h3>{t('coord.intel.activeLoops')}</h3></div>
        {loops.length === 0 ? <EmptyState message={t('coord.intel.none')} /> : (
          <div className="coord-task-list">
            {loops.map(lp => (
              <div key={lp.dedup_key} className="coord-task-item">
                <div className="row between" style={{ flexWrap: 'wrap', gap: 6, marginBottom: 4 }}>
                  <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
                    <button type="button" className="link mono" onClick={() => open(lp.ref)}>{lp.ref}</button>
                    <span className={`badge ${lp.severity === 'high' ? 'bad' : 'wait'}`}>{t(lp.severity)}</span>
                    <span className="badge teal nodot">{t('coord.intel.noAutoBadge')}</span>
                  </div>
                  <small className="muted">{t('coord.intel.handoffCount')}: {lp.handoff_history?.length ?? 0}</small>
                </div>
                <p style={{ marginBottom: 4 }}><b>{t(lp.reason_key)}</b></p>
                <p className="muted" style={{ fontSize: 13 }}>
                  {t('coord.intel.departments')}: {lp.departments_involved.map((d: string) => t(`d.${d}`)).join(', ')}
                </p>
                <p style={{ fontSize: 13, marginTop: 4 }}>{t(lp.recommended_action_key)}</p>
              </div>
            ))}
          </div>
        )}
      </section>

      {(overdue.length > 0 || atRisk.length > 0) && (
        <section className="card">
          <div className="card-title"><Clock size={17} style={{ color: 'var(--wait-dot)' }} /><h3>{t('coord.intel.overdueTasks')} / {t('coord.intel.atRiskTasks')}</h3></div>
          <div className="table compact">
            <table>
              <thead>
                <tr>
                  <th>{t('complaintId')}</th>
                  <th>{t('department')}</th>
                  <th>{t('status')}</th>
                  <th>{t('coord.slaDue')}</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {[...overdue.map(x => ({ ...x, risk: 'overdue' })), ...atRisk.map(x => ({ ...x, risk: 'at_risk' }))].map(item => (
                  <tr key={item.dedup_key}>
                    <td className="mono">{item.ref}</td>
                    <td>{t(`d.${item.department}`)}</td>
                    <td><span className={`badge ${item.risk === 'overdue' ? 'bad' : 'wait'}`}>{item.risk === 'overdue' ? t('coord.intel.overdueTasks') : t('coord.intel.atRiskTasks')}</span></td>
                    <td>{when(item.sla_due)}</td>
                    <td><button type="button" className="btn sm" onClick={() => open(item.ref)}>{t('coord.intel.openComplaint')}</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {blocked.length > 0 && (
        <section className="card">
          <div className="card-title"><GitBranch size={17} style={{ color: 'var(--wait-dot)' }} /><h3>{t('coord.intel.blockedTasks')}</h3></div>
          <div className="table compact">
            <table>
              <thead>
                <tr>
                  <th>{t('complaintId')}</th>
                  <th>{t('department')}</th>
                  <th>{t('coord.dependencies')}</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {blocked.map(item => (
                  <tr key={item.dedup_key}>
                    <td className="mono">{item.ref}</td>
                    <td>{t(`d.${item.department}`)}</td>
                    <td className="mono">{(item.depends_on_task_ids ?? []).map((id: number) => `#${id}`).join(', ') || '—'}</td>
                    <td><button type="button" className="btn sm" onClick={() => open(item.ref)}>{t('coord.intel.openComplaint')}</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {bottlenecks.length > 0 && (
        <section className="card">
          <div className="card-title"><ShieldAlert size={17} style={{ color: 'var(--primary)' }} /><h3>{t('coord.intel.bottlenecks')}</h3></div>
          <div className="table compact">
            <table>
              <thead><tr><th>{t('department')}</th><th>{t('coord.intel.pressureCount')}</th></tr></thead>
              <tbody>
                {bottlenecks.map(b => (
                  <tr key={b.department}>
                    <td><b>{t(`d.${b.department}`)}</b></td>
                    <td className="tabular">{b.pressure_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section className="card">
        <div className="card-title"><AlertTriangle size={17} style={{ color: 'var(--accent)' }} /><h3>{t('coord.intel.recommendations')}</h3></div>
        {recs.length === 0 ? <EmptyState message={t('coord.intel.none')} /> : (
          <div className="coord-task-list">
            {recs.map(rec => (
              <div key={rec.dedup_key} className="coord-task-item">
                <div className="row between" style={{ flexWrap: 'wrap', gap: 6, marginBottom: 4 }}>
                  <div className="row" style={{ gap: 6 }}>
                    <button type="button" className="link mono" onClick={() => open(rec.ref)}>{rec.ref}</button>
                    <span className={`badge ${rec.severity === 'high' ? 'bad' : 'wait'}`}>{t(rec.severity)}</span>
                    <span className="badge info nodot">{rec.departments_involved.map((d: string) => t(`d.${d}`)).join(', ')}</span>
                  </div>
                </div>
                <p style={{ marginBottom: 4 }}>{t(rec.reason_key)}</p>
                <p className="muted" style={{ fontSize: 13 }}>{t(rec.recommended_action_key)}</p>
                <div className="coord-controls">
                  <input
                    placeholder={t('coord.intel.decisionReason')}
                    aria-label={t('coord.intel.decisionReason')}
                    value={reasons[rec.dedup_key] ?? ''}
                    onChange={e => setReasons(prev => ({ ...prev, [rec.dedup_key]: e.target.value }))}
                  />
                  <button type="button" className="btn primary sm" disabled={act.busy} onClick={() => decide(rec, 'approve')}>{t('coord.intel.approve')}</button>
                  <button type="button" className="btn sm" disabled={act.busy} onClick={() => decide(rec, 'escalate')}>{t('coord.intel.escalate')}</button>
                  <button type="button" className="btn sm" disabled={act.busy} onClick={() => decide(rec, 'dismiss')}>{t('coord.intel.dismiss')}</button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {decisions.length > 0 && (
        <section className="card">
          <div className="card-title"><GitBranch size={17} style={{ color: 'var(--primary)' }} /><h3>{t('coord.intel.recentDecisions')}</h3></div>
          <div className="table compact">
            <table>
              <thead><tr><th>{t('complaintId')}</th><th>{t('policy.actions')}</th><th>{t('policy.createdBy')}</th><th>{t('policy.createdAt')}</th></tr></thead>
              <tbody>
                {decisions.map(d => (
                  <tr key={d.id}>
                    <td className="mono">{d.target}</td>
                    <td>{d.detail?.decision} · {d.detail?.reason}</td>
                    <td className="mono">{d.actor}</td>
                    <td>{when(d.at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </>
  )
}
