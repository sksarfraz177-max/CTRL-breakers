/* eslint-disable @typescript-eslint/no-explicit-any */
import { useState } from 'react'
import { AlertTriangle, CheckCircle2, GitBranch, Layers, Plus, Trash2 } from 'lucide-react'
import { api } from './api'
import { useT } from './i18n'
import { EmptyState, Err, Field, Skeleton, useAction, useLoad } from './ui'

function statusTone(status: string): string {
  if (status === 'completed') return 'good'
  if (status === 'blocked' || status === 'cancelled') return 'bad'
  if (status === 'in_progress') return 'info'
  return 'wait'
}

export function CoordinationPanel({ user, complaintRef }: { user: any; complaintRef: string }) {
  const { t, when } = useT()
  const isAdmin = user.role === 'admin'
  const isVerifier = user.role === 'verifier'
  const isOfficer = user.role === 'officer'
  const path = isAdmin ? `/admin/complaints/${complaintRef}/tasks` : `/staff/complaints/${complaintRef}/tasks`
  const dataLoad = useLoad<any>(path)
  const deptsLoad = useLoad<any[]>(isAdmin ? '/admin/coordination/departments' : null)
  const usersLoad = useLoad<any[]>(isAdmin ? '/admin/users' : null)
  const act = useAction()

  const [newDept, setNewDept] = useState('')
  const [newRole, setNewRole] = useState<'lead' | 'supporting'>('supporting')
  const [newOfficer, setNewOfficer] = useState('')
  const [newNote, setNewNote] = useState('')
  const [depPick, setDepPick] = useState<Record<number, string>>({})
  const [officerPick, setOfficerPick] = useState<Record<number, string>>({})
  const [statusPick, setStatusPick] = useState<Record<number, string>>({})
  const [noteDraft, setNoteDraft] = useState<Record<number, string>>({})
  const [reasonDraft, setReasonDraft] = useState<Record<number, string>>({})
  const [msg, setMsg] = useState('')

  if (!dataLoad.data && dataLoad.loading) return <Skeleton />
  if (!dataLoad.data && dataLoad.error) return <Err code={dataLoad.error} />
  const data = dataLoad.data
  const tasks: any[] = data?.tasks ?? []
  const prog = data?.progress ?? { has_tasks: false, total: 0, completed: 0, percent: 0, all_non_cancelled_completed: true }
  const suggestions: any[] = data?.suggestions ?? []
  const history: any[] = data?.history ?? []
  const officers: any[] = (usersLoad.data ?? []).filter(u => u.role === 'officer' && u.active)

  const addTask = (department: string, role: 'lead' | 'supporting', officerId?: number | null, notes?: string) => {
    setMsg('')
    act.run(async () => {
      await api('POST', `/admin/complaints/${complaintRef}/tasks`, {
        department,
        role,
        assigned_officer_id: officerId || null,
        notes: notes?.trim() || null,
      })
      setNewDept('')
      setNewOfficer('')
      setNewNote('')
      setMsg(t('coord.saved'))
      dataLoad.reload()
    })
  }

  const updateAdminTask = (taskId: number, payload: Record<string, any>) => {
    setMsg('')
    act.run(async () => {
      await api('PATCH', `/admin/complaints/${complaintRef}/tasks/${taskId}`, payload)
      setMsg(t('coord.saved'))
      dataLoad.reload()
    })
  }

  const updateOfficerTask = (taskId: number, payload: Record<string, any>) => {
    setMsg('')
    act.run(async () => {
      await api('PATCH', `/officer/tasks/${taskId}`, payload)
      setMsg(t('coord.saved'))
      dataLoad.reload()
    })
  }

  const addDep = (taskId: number) => {
    const depId = Number(depPick[taskId])
    if (!depId) return
    setMsg('')
    act.run(async () => {
      await api('POST', `/admin/complaints/${complaintRef}/tasks/${taskId}/dependencies`, { depends_on_task_id: depId })
      setDepPick(prev => ({ ...prev, [taskId]: '' }))
      dataLoad.reload()
    })
  }

  const removeDep = (taskId: number, depId: number) => {
    setMsg('')
    act.run(async () => {
      await api('DELETE', `/admin/complaints/${complaintRef}/tasks/${taskId}/dependencies/${depId}`)
      dataLoad.reload()
    })
  }

  return (
    <section className="card">
      <div className="row between" style={{ flexWrap: 'wrap', gap: 8, marginBottom: 10 }}>
        <div className="card-title" style={{ margin: 0 }}>
          <Layers size={17} style={{ color: 'var(--accent)' }} />
          <h3>{t('coord.title')}</h3>
        </div>
        {prog.has_tasks && (
          <span className={`badge ${prog.all_non_cancelled_completed ? 'good' : 'wait'}`}>
            {prog.completed}/{prog.active} {t('coord.tasksCompleted')} ({prog.percent}%)
          </span>
        )}
      </div>

      {prog.has_tasks && (
        <div className="progress-wrap" style={{ marginBottom: 12 }}>
          <div className="progress-head">
            <span>{t('coord.progress')}</span>
            <b className="tabular">{prog.percent}%</b>
          </div>
          <progress max={100} value={prog.percent} aria-label={t('coord.progress')} />
        </div>
      )}

      {isVerifier && prog.has_tasks && (
        <p className={`note ${prog.all_non_cancelled_completed ? 'teal' : 'warn'}`}>
          {prog.all_non_cancelled_completed ? t('coord.readyForReview') : t('coord.verifierHold')}
        </p>
      )}

      {msg && <p className="ok" role="status">{msg}</p>}
      <Err code={act.error} />

      {isAdmin && suggestions.length > 0 && (
        <div className="card subcard" style={{ marginBottom: 12 }}>
          <small style={{ fontWeight: 700, display: 'block', marginBottom: 4 }}>{t('coord.suggestions')}</small>
          <p className="muted" style={{ fontSize: 12.5, marginBottom: 8 }}>{t('coord.advisoryNote')}</p>
          <div className="row" style={{ flexWrap: 'wrap', gap: 8 }}>
            {suggestions.map(s => (
              <div key={s.department} className="coord-suggestion-pill">
                <span>{t(`d.${s.department}`)} · <small>{t(`coord.role.${s.role}`)}</small></span>
                {s.already_added ? (
                  <span className="badge good nodot">{t('coord.added')}</span>
                ) : (
                  <button
                    type="button"
                    className="btn sm"
                    disabled={act.busy}
                    onClick={() => addTask(s.department, s.role)}
                  >
                    <Plus size={13} /> {t('coord.addSuggested')}
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {isAdmin && (
        <div className="card subcard" style={{ marginBottom: 12 }}>
          <small style={{ fontWeight: 700, display: 'block', marginBottom: 8 }}>{t('coord.addTask')}</small>
          <div className="grid three">
            <Field label={t('coord.department')}>
              <select value={newDept} onChange={e => setNewDept(e.target.value)}>
                <option value="">{t('coord.department')}</option>
                {(deptsLoad.data ?? []).map(d => (
                  <option key={d.department} value={d.department}>{t(`d.${d.department}`)}</option>
                ))}
              </select>
            </Field>
            <Field label={t('coord.role')}>
              <select value={newRole} onChange={e => setNewRole(e.target.value as 'lead' | 'supporting')}>
                <option value="lead">{t('coord.role.lead')}</option>
                <option value="supporting">{t('coord.role.supporting')}</option>
              </select>
            </Field>
            <Field label={t('coord.officer')}>
              <select value={newOfficer} onChange={e => setNewOfficer(e.target.value)}>
                <option value="">{t('coord.unassigned')}</option>
                {officers.map(u => (
                  <option key={u.id} value={u.id}>{u.login_id} · {u.name}</option>
                ))}
              </select>
            </Field>
          </div>
          <div className="row" style={{ marginTop: 8, gap: 8, flexWrap: 'wrap' }}>
            <input
              style={{ flex: 1, minWidth: 180 }}
              placeholder={t('coord.notes')}
              value={newNote}
              onChange={e => setNewNote(e.target.value)}
            />
            <button
              type="button"
              className="btn primary sm"
              disabled={act.busy || !newDept}
              onClick={() => addTask(newDept, newRole, newOfficer ? Number(newOfficer) : null, newNote)}
            >
              <Plus size={14} /> {t('coord.addTask')}
            </button>
          </div>
        </div>
      )}

      {tasks.length === 0 ? (
        <EmptyState message={t('coord.noTasks')} icon={<Layers size={20} />} />
      ) : (
        <div className="coord-task-list">
          {tasks.map(task => {
            const deps: number[] = task.depends_on_task_ids ?? []
            const availableDeps = tasks.filter(other => other.id !== task.id && !deps.includes(other.id))
            return (
              <div key={task.id} className="coord-task-item">
                <div className="row between" style={{ flexWrap: 'wrap', gap: 6, marginBottom: 6 }}>
                  <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
                    <b>{t(`d.${task.department}`)}</b>
                    <span className="badge teal nodot">{t(`coord.role.${task.role}`)}</span>
                    <span className={`badge ${statusTone(task.status)}`}>{t(`coord.status.${task.status}`)}</span>
                    {task.escalation_eligible && (
                      <span className="badge bad"><AlertTriangle size={12} /> {t('coord.escalated')}</span>
                    )}
                  </div>
                  <small className="muted mono">#{task.id}</small>
                </div>

                <div className="coord-meta-row">
                  <span><b>{t('coord.officer')}:</b> {task.assigned_officer_login ? `${task.assigned_officer_login} · ${task.assigned_officer_name}` : t('coord.unassigned')}</span>
                  {task.sla_due && <span><b>{t('coord.slaDue')}:</b> {when(task.sla_due)}</span>}
                  {task.completed_at && <span><CheckCircle2 size={12} style={{ verticalAlign: '-2px' }} /> {when(task.completed_at)}</span>}
                </div>

                <div className="coord-meta-row" style={{ marginTop: 4 }}>
                  <GitBranch size={13} style={{ verticalAlign: '-2px' }} />
                  <b>{t('coord.dependencies')}:</b>{' '}
                  {deps.length === 0 ? (
                    <span className="muted">{t('coord.noDependencies')}</span>
                  ) : (
                    deps.map(did => {
                      const target = tasks.find(x => x.id === did)
                      return (
                        <span key={did} className="badge info nodot" style={{ marginRight: 4 }}>
                          #{did} {target ? t(`d.${target.department}`) : ''}
                          {isAdmin && (
                            <button
                              type="button"
                              className="coord-dep-x"
                              aria-label={t('coord.removeDependency')}
                              onClick={() => removeDep(task.id, did)}
                            >
                              <Trash2 size={11} />
                            </button>
                          )}
                        </span>
                      )
                    })
                  )}
                </div>

                {task.notes && <p className="muted" style={{ fontSize: 13, marginTop: 6 }}>{task.notes}</p>}

                {isAdmin && (
                  <div className="coord-controls">
                    <select
                      aria-label={t('coord.assignOfficer')}
                      value={officerPick[task.id] ?? ''}
                      onChange={e => setOfficerPick(prev => ({ ...prev, [task.id]: e.target.value }))}
                    >
                      <option value="">{t('coord.assignOfficer')}</option>
                      {officers.map(u => <option key={u.id} value={u.id}>{u.login_id} · {u.name}</option>)}
                    </select>
                    <input
                      placeholder={t('coord.reassignReason')}
                      value={reasonDraft[task.id] ?? ''}
                      onChange={e => setReasonDraft(prev => ({ ...prev, [task.id]: e.target.value }))}
                    />
                    <button
                      type="button"
                      className="btn sm"
                      disabled={act.busy || !officerPick[task.id]}
                      onClick={() => updateAdminTask(task.id, {
                        assigned_officer_id: Number(officerPick[task.id]),
                        reason: reasonDraft[task.id] || null,
                      })}
                    >
                      {t('coord.assignOfficer')}
                    </button>

                    <select
                      aria-label={t('coord.updateStatus')}
                      value={statusPick[task.id] ?? task.status}
                      onChange={e => setStatusPick(prev => ({ ...prev, [task.id]: e.target.value }))}
                    >
                      {['pending', 'assigned', 'in_progress', 'blocked', 'completed', 'cancelled'].map(st => (
                        <option key={st} value={st}>{t(`coord.status.${st}`)}</option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className="btn sm"
                      disabled={act.busy || (statusPick[task.id] ?? task.status) === task.status}
                      onClick={() => updateAdminTask(task.id, {
                        status: statusPick[task.id],
                        reason: reasonDraft[task.id] || null,
                      })}
                    >
                      {t('coord.updateStatus')}
                    </button>

                    {availableDeps.length > 0 && (
                      <>
                        <select
                          aria-label={t('coord.addDependency')}
                          value={depPick[task.id] ?? ''}
                          onChange={e => setDepPick(prev => ({ ...prev, [task.id]: e.target.value }))}
                        >
                          <option value="">{t('coord.addDependency')}</option>
                          {availableDeps.map(o => <option key={o.id} value={o.id}>#{o.id} · {t(`d.${o.department}`)}</option>)}
                        </select>
                        <button type="button" className="btn sm" disabled={act.busy || !depPick[task.id]} onClick={() => addDep(task.id)}>
                          <Plus size={13} />
                        </button>
                      </>
                    )}
                  </div>
                )}

                {isOfficer && task.assigned_officer_id === user.id && !['completed', 'cancelled'].includes(task.status) && (
                  <div className="coord-controls">
                    <input
                      placeholder={t('coord.notes')}
                      value={noteDraft[task.id] ?? task.notes ?? ''}
                      onChange={e => setNoteDraft(prev => ({ ...prev, [task.id]: e.target.value }))}
                    />
                    <button
                      type="button"
                      className="btn sm"
                      disabled={act.busy}
                      onClick={() => updateOfficerTask(task.id, { notes: noteDraft[task.id] ?? task.notes ?? '' })}
                    >
                      {t('coord.saveNote')}
                    </button>
                    {['pending', 'assigned', 'blocked'].includes(task.status) && (
                      <button type="button" className="btn primary sm" disabled={act.busy} onClick={() => updateOfficerTask(task.id, { status: 'in_progress' })}>
                        {t('coord.startTask')}
                      </button>
                    )}
                    {task.status === 'in_progress' && (
                      <>
                        <button type="button" className="btn sm" disabled={act.busy} onClick={() => updateOfficerTask(task.id, { status: 'blocked' })}>
                          {t('coord.blockTask')}
                        </button>
                        <button type="button" className="btn accent sm" disabled={act.busy} onClick={() => updateOfficerTask(task.id, { status: 'completed', notes: noteDraft[task.id] ?? task.notes ?? '' })}>
                          {t('coord.completeTask')}
                        </button>
                      </>
                    )}
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}

      {isAdmin && history.length > 0 && (
        <details style={{ marginTop: 12 }}>
          <summary style={{ cursor: 'pointer', fontWeight: 600, fontSize: 13.5 }}>{t('coord.taskHistory')} ({history.length})</summary>
          <div className="table compact" style={{ marginTop: 8 }}>
            <table>
              <thead>
                <tr>
                  <th>#</th>
                  <th>{t('policy.actions')}</th>
                  <th>{t('status')}</th>
                  <th>{t('policy.createdBy')}</th>
                  <th>{t('policy.createdAt')}</th>
                </tr>
              </thead>
              <tbody>
                {history.map(h => (
                  <tr key={h.id}>
                    <td className="mono">#{h.task_id}</td>
                    <td>{h.action}{h.reason ? ` · ${h.reason}` : ''}</td>
                    <td>{h.previous_status || '—'} → {h.new_status || '—'}</td>
                    <td className="mono">{h.actor}</td>
                    <td>{when(h.at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </section>
  )
}

export function OfficerTasksView() {
  const { t, when } = useT()
  const { data, error, loading, reload } = useLoad<any[]>('/officer/tasks')
  const act = useAction()
  const [notes, setNotes] = useState<Record<number, string>>({})
  const [msg, setMsg] = useState('')

  if (!data && loading) return <Skeleton />
  if (!data && error) return <Err code={error} />

  const update = (id: number, payload: Record<string, any>) => {
    setMsg('')
    act.run(async () => {
      await api('PATCH', `/officer/tasks/${id}`, payload)
      setMsg(t('coord.saved'))
      reload()
    })
  }

  return (
    <section className="card">
      <div className="card-title"><Layers size={18} style={{ color: 'var(--accent)' }} /><h3>{t('tasks')}</h3></div>
      {msg && <p className="ok" role="status">{msg}</p>}
      <Err code={act.error} />
      {!data?.length ? (
        <EmptyState message={t('coord.noOfficerTasks')} icon={<Layers size={22} />} />
      ) : (
        <div className="coord-task-list">
          {data.map(task => (
            <div key={task.id} className="coord-task-item">
              <div className="row between" style={{ flexWrap: 'wrap', gap: 6, marginBottom: 4 }}>
                <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
                  <span className="mono muted">{task.ref}</span>
                  <b>{t(`d.${task.department}`)}</b>
                  <span className="badge teal nodot">{t(`coord.role.${task.role}`)}</span>
                  <span className={`badge ${statusTone(task.status)}`}>{t(`coord.status.${task.status}`)}</span>
                </div>
                {task.sla_due && <small className="muted">{when(task.sla_due)}</small>}
              </div>
              <p style={{ marginBottom: 6 }}><b>{task.complaint_title}</b> · <span className="muted">{task.complaint_area}</span></p>
              {!['completed', 'cancelled'].includes(task.status) && (
                <div className="coord-controls">
                  <input
                    placeholder={t('coord.notes')}
                    value={notes[task.id] ?? task.notes ?? ''}
                    onChange={e => setNotes(prev => ({ ...prev, [task.id]: e.target.value }))}
                  />
                  {['pending', 'assigned', 'blocked'].includes(task.status) && (
                    <button type="button" className="btn primary sm" disabled={act.busy} onClick={() => update(task.id, { status: 'in_progress' })}>
                      {t('coord.startTask')}
                    </button>
                  )}
                  {task.status === 'in_progress' && (
                    <>
                      <button type="button" className="btn sm" disabled={act.busy} onClick={() => update(task.id, { status: 'blocked' })}>
                        {t('coord.blockTask')}
                      </button>
                      <button type="button" className="btn accent sm" disabled={act.busy} onClick={() => update(task.id, { status: 'completed', notes: notes[task.id] ?? task.notes ?? '' })}>
                        {t('coord.completeTask')}
                      </button>
                    </>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  )
}
