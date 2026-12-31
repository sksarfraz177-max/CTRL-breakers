/* eslint-disable @typescript-eslint/no-explicit-any */
import { lazy, Suspense, useEffect, useState, type ReactNode } from 'react'
import {
  AlertTriangle,
  ArrowLeft,
  Award,
  BarChart3,
  Bell,
  Bot,
  BrainCircuit,
  Camera,
  Check,
  CheckCircle2,
  ClipboardList,
  Clock,
  Eye,
  FileCheck2,
  History,
  Inbox,
  KeyRound,
  LogOut,
  MapPin,
  Menu,
  RefreshCw,
  ScrollText,
  Settings as SettingsIcon,
  ShieldCheck,
  SlidersHorizontal,
  TrendingUp,
  UserPlus,
  Users as UsersIcon,
  X,
} from 'lucide-react'
import { api, setToken } from './api'
import { DonutChart, GroupedBarChart, MultiLineChart, StatusFlow } from './Charts'
import { useT, type Lang } from './i18n'
import { Badge, CameraCapture, Chat, EmptyState, Err, Field, JanSetuMark, Photo, shotForm, Skeleton, Stat, useAction, useLoad } from './ui'

const PolicyManager = lazy(() => import('./PolicyManager').then(m => ({ default: m.PolicyManager })))
const CoordinationPanel = lazy(() => import('./Coordination').then(m => ({ default: m.CoordinationPanel })))
const OfficerTasksView = lazy(() => import('./Coordination').then(m => ({ default: m.OfficerTasksView })))
const CoordinationIntel = lazy(() => import('./CoordinationIntel').then(m => ({ default: m.CoordinationIntel })))
const AdminFollowUpsPanel = lazy(() => import('./FollowUps').then(m => ({ default: m.AdminFollowUpsPanel })))
const OfficerFollowUpsPanel = lazy(() => import('./FollowUps').then(m => ({ default: m.OfficerFollowUpsPanel })))
const HotspotPanel = lazy(() => import('./HotspotMap').then(m => ({ default: m.HotspotPanel })))
const CommunityGroupsPanel = lazy(() => import('./CommunityGroups').then(m => ({ default: m.CommunityGroupsPanel })))
const ConsolidatedWorkItemsPanel = lazy(() => import('./CommunityGroups').then(m => ({ default: m.ConsolidatedWorkItemsPanel })))
const ComplaintCommunityCard = lazy(() => import('./CommunityGroups').then(m => ({ default: m.ComplaintCommunityCard })))
const SeverityPanel = lazy(() => import('./SeverityPanel').then(m => ({ default: m.SeverityPanel })))

const TAB_ICONS: Record<string, ReactNode> = {
  complaints: <Inbox size={17} />,
  consolidated: <ClipboardList size={17} />,
  tasks: <ClipboardList size={17} />,
  followups: <Bell size={17} />,
  coordination: <RefreshCw size={17} />,
  community: <UsersIcon size={17} />,
  analytics: <BarChart3 size={17} />,
  memory: <BrainCircuit size={17} />,
  performance: <Award size={17} />,
  users: <UsersIcon size={17} />,
  policies: <FileCheck2 size={17} />,
  settings: <SettingsIcon size={17} />,
  audit: <ScrollText size={17} />,
  assistant: <Bot size={17} />,
  account: <KeyRound size={17} />,
}

function initials(name?: string) {
  return (name || '?').trim().split(/\s+/).slice(0, 2).map(w => w[0]?.toUpperCase() ?? '').join('') || '?'
}

export function Staff() {
  const { t, lang, setLang } = useT()
  const [user, setUser] = useState<any>(null)
  const [id, setId] = useState('')
  const [pw, setPw] = useState('')
  const [forgot, setForgot] = useState(false)
  const { run, error, busy } = useAction()
  const logout = () => {
    const req = api('POST', '/auth/logout')
    setToken('')
    setUser(null)
    setId('')
    setPw('')
    setForgot(false)
    void req.catch(() => {})
  }
  if (user) return <Portal user={user} onExit={logout} />
  return (
    <main className="login-shell">
      <div className="login-head">
        <span className="brand-mark"><JanSetuMark size={26} /></span>
        <h2>{t('staffLogin')}</h2>
        <p className="muted" style={{ fontSize: 13.5 }}>{t('staffPortalHint')}</p>
      </div>
      <form className="card" onSubmit={e => {
        e.preventDefault()
        run(async () => {
          const r = await api('POST', '/auth/login', { login_id: id, password: pw })
          setToken(r.token); setUser(r.user); setPw('')
          if (r.user.language !== 'en') setLang(r.user.language as Lang)
          else await api('PUT', `/auth/language/${lang}`)
        })
      }}>
        <Field label={t('staffId')}><input value={id} onChange={e => setId(e.target.value)} autoComplete="username" /></Field>
        <Field label={t('password')}><input type="password" value={pw} onChange={e => setPw(e.target.value)} autoComplete="current-password" /></Field>
        <div className="row" style={{ marginTop: 14 }}>
          <button className="btn primary" style={{ flex: 1 }} disabled={busy}>{t('login')}</button>
          <button type="button" className="btn" disabled={!id} onClick={() => run(async () => { await api('POST', '/auth/forgot', { login_id: id }); setForgot(true) })}>{t('forgot')}</button>
        </div>
        {forgot && <p className="note teal" style={{ marginTop: 12 }}>{t('forgotDone')}</p>}
        <Err code={error} />
      </form>
    </main>
  )
}

function Portal({ user, onExit }: { user: any; onExit: () => void }) {
  const { t } = useT()
  const [tab, setTab] = useState('complaints')
  const [sel, setSel] = useState('')
  const [side, setSide] = useState(() => (typeof window === 'undefined' ? true : window.innerWidth > 860))
  const [bell, setBell] = useState(false)
  const notes = useLoad<any[]>('/staff/notifications')
  const tabs = user.role === 'admin' ? ['complaints', 'community', 'coordination', 'followups', 'analytics', 'memory', 'performance', 'users', 'policies', 'settings', 'audit', 'assistant', 'account']
    : (user.role === 'supervisor' || user.role === 'senior_officer') ? ['complaints', 'escalations', 'memory', 'performance', 'assistant', 'account']
    : user.role === 'officer' ? ['complaints', 'consolidated', 'tasks', 'followups', 'memory', 'performance', 'assistant', 'account'] : ['complaints', 'consolidated', 'assistant', 'account']
  const unread = notes.data?.filter(n => !n.read).length ?? 0

  // Reset scroll position whenever switching tabs or opening/closing complaint detail.
  useEffect(() => {
    window.scrollTo({ top: 0, left: 0, behavior: 'auto' })
  }, [tab, sel])

  const closeMobileSide = () => {
    if (typeof window !== 'undefined' && window.innerWidth <= 860) setSide(false)
  }

  return (
    <div className={`portal ${side ? '' : 'collapsed'}`}>
      <aside>
        <div className="aside-top">
          {side && <span className="badge teal nodot portal-role-badge">{t(`role_${user.role}`)}</span>}
          <button className="icon-btn" onClick={() => setSide(!side)} aria-label={t('collapseSidebar')} title={t('collapseSidebar')}>
            <Menu size={16} />
          </button>
        </div>
        {side && (
          <div className="user-chip">
            <span className="avatar">{initials(user.name)}</span>
            <div style={{ minWidth: 0 }}>
              <b>{user.name}</b>
              <small>{user.department ? t(`d.${user.department}`) : t(`role_${user.role}`)}</small>
            </div>
          </div>
        )}
        <nav className="aside-nav" aria-label={t('menu')}>
          {tabs.map(x => (
            <button
              key={x}
              className={`tab ${tab === x ? 'on' : ''}`}
              onClick={() => { setTab(x); setSel(''); closeMobileSide() }}
              title={t(x)}
              aria-label={t(x)}
            >
              {TAB_ICONS[x]}
              <span className="tab-label">{t(x)}</span>
            </button>
          ))}
        </nav>
        <button className="tab logout-tab" onClick={onExit} title={t('logout')} aria-label={t('logout')}>
          <LogOut size={17} />
          <span className="tab-label">{t('logout')}</span>
        </button>
      </aside>

      <main className="page">
        <div className="page-head">
          <h2>{t(tab)}</h2>
          <button className="btn notif-btn" onClick={() => {
            setBell(!bell)
            if (!bell) notes.reload()
            else api('POST', '/staff/notifications/read').then(notes.reload)
          }} aria-label={t('notifications')}>
            <Bell size={16} />
            {unread > 0 && <span className="notif-dot">{unread}</span>}
          </button>
        </div>

        {bell && (
          <section className="card">
            <div className="row between" style={{ marginBottom: 10 }}>
              <h3 style={{ margin: 0 }}>{t('notifications')}</h3>
              <button className="icon-btn" onClick={() => setBell(false)} aria-label="close"><X size={15} /></button>
            </div>
            {notes.data?.length ? (
              <div className="notif-list">
                {notes.data.map((n, i) => (
                  <div key={i} className={`notif-item ${n.read ? '' : 'unread'}`}>
                    <span>{t(`n.${n.key}`)}</span>
                    <button className="link" onClick={() => { setTab('complaints'); setSel(n.ref); setBell(false) }}>{n.ref}</button>
                  </div>
                ))}
              </div>
            ) : <EmptyState message={t('empty')} />}
          </section>
        )}

        {tab === 'complaints' && (sel ? <Detail key={sel} user={user} id={sel} back={() => setSel('')} open={setSel} /> : <Queue user={user} open={setSel} goTab={next => { setTab(next); setSel('') }} />)}
        {tab === 'consolidated' && (user.role === 'officer' || user.role === 'verifier') && (
          <Suspense fallback={<Skeleton />}>
            <ConsolidatedWorkItemsPanel user={user} open={ref => { setTab('complaints'); setSel(ref) }} />
          </Suspense>
        )}
        {tab === 'escalations' && (user.role === 'supervisor' || user.role === 'senior_officer') && (
          <EscalationOversight open={ref => { setTab('complaints'); setSel(ref) }} />
        )}
        {tab === 'tasks' && user.role === 'officer' && (
          <Suspense fallback={<Skeleton />}>
            <OfficerTasksView />
          </Suspense>
        )}
        {tab === 'coordination' && user.role === 'admin' && (
          <Suspense fallback={<Skeleton />}>
            <CoordinationIntel open={ref => { setTab('complaints'); setSel(ref) }} />
          </Suspense>
        )}
        {tab === 'community' && user.role === 'admin' && (
          <Suspense fallback={<Skeleton />}>
            <CommunityGroupsPanel user={user} open={ref => { setTab('complaints'); setSel(ref) }} />
          </Suspense>
        )}
        {tab === 'followups' && user.role === 'admin' && (
          <Suspense fallback={<Skeleton />}>
            <AdminFollowUpsPanel open={ref => { setTab('complaints'); setSel(ref) }} />
          </Suspense>
        )}
        {tab === 'followups' && user.role === 'officer' && (
          <Suspense fallback={<Skeleton />}>
            <OfficerFollowUpsPanel />
          </Suspense>
        )}
        {tab === 'memory' && <CivicMemory user={user} open={ref => { setTab('complaints'); setSel(ref) }} />}
        {tab === 'performance' && <Performance user={user} />}
        {tab === 'analytics' && <Analytics open={ref => { setTab('complaints'); setSel(ref) }} goTab={next => { setTab(next); setSel('') }} />}
        {tab === 'users' && <Users />}
        {tab === 'policies' && user.role === 'admin' && (
          <Suspense fallback={<Skeleton />}>
            <PolicyManager />
          </Suspense>
        )}
        {tab === 'settings' && <Settings />}
        {tab === 'audit' && <AuditLog />}
        {tab === 'assistant' && <Chat path="/ai/staff" />}
        {tab === 'account' && <Account user={user} />}
      </main>
    </div>
  )
}

function Queue({ user, open, goTab }: { user: any; open: (ref: string) => void; goTab?: (tab: string) => void }) {
  const { t } = useT()
  const { data, error, reload } = useLoad<any[]>('/staff/complaints')
  const [q, setQ] = useState('')
  const [status, setStatus] = useState(user.role === 'verifier' ? 'todo' : '')
  const [showGrouped, setShowGrouped] = useState(false)
  const [picked, setPicked] = useState<number[]>([])
  const [note, setNote] = useState('')
  const [photos, setPhotos] = useState(false)
  const act = useAction()
  if (!data) return <><Err code={error} /><Skeleton /></>
  const todo = ['Pending Verification', 'Resolution Under Verification']
  const isOfficer = user.role === 'officer'
  const groupedCodes = new Map<string, number>()
  for (const c of data) {
    if (c.consolidated_work_item_code && c.consolidated_member_status === 'active') {
      groupedCodes.set(c.consolidated_work_item_code, (groupedCodes.get(c.consolidated_work_item_code) || 0) + 1)
    }
  }
  const rows = data.filter(c => {
    if (isOfficer && !showGrouped && c.consolidated_work_item_code && c.consolidated_member_status === 'active') {
      return false
    }
    return (status === 'todo' ? todo.includes(c.status) : !status || c.status === status)
      && `${c.ref} ${c.title} ${c.area}`.toLowerCase().includes(q.toLowerCase())
  })
  const admin = user.role === 'admin'
  const setVisible = (visible: boolean) => act.run(async () => {
    await api('POST', '/admin/visibility', { ids: picked, visible, public_photos: photos, public_note: note || null })
    setPicked([]); setNote(''); reload()
  })
  return (
    <>
      <div className="grid stats">
        <Stat label={t('total')} value={data.length} icon={<ClipboardList size={18} />} tone="navy" />
        <Stat label={t('pending')} value={data.filter(c => user.role === 'verifier' ? todo.includes(c.status) : c.status !== 'Resolved').length} icon={<Clock size={18} />} tone="amber" />
        <Stat label={t('resolved')} value={data.filter(c => c.status === 'Resolved').length} icon={<CheckCircle2 size={18} />} tone="teal" />
        <Stat label={t('breached')} value={data.filter(c => c.breach_risk === 'breached' && c.status !== 'Resolved').length} icon={<AlertTriangle size={18} />} tone="red" />
      </div>

      {data.length > 0 && (
        <div className="chart-grid">
          <DonutChart
            title={user.role === 'admin' ? t('chart.deptDist') : t('chart.statusDist')}
            data={
              user.role === 'admin'
                ? Object.entries(data.reduce<Record<string, number>>((acc, c) => {
                  const k = c.department || '—'
                  acc[k] = (acc[k] ?? 0) + 1
                  return acc
                }, {})).map(([k, v]) => ({ label: k === '—' ? '—' : t(`d.${k}`), value: v }))
                : Object.entries(data.reduce<Record<string, number>>((acc, c) => {
                  acc[c.status] = (acc[c.status] ?? 0) + 1
                  return acc
                }, {})).map(([k, v]) => ({
                  label: t(`s.${k}`),
                  value: v,
                  color: k === 'Resolved' ? '#0d9488' : k === 'In Progress' ? '#2563eb' : ['Disputed', 'Reopened'].includes(k) ? '#dc2626' : '#d97706',
                }))
            }
          />
          <DonutChart
            title={user.role === 'verifier' ? t('chart.categoryDist') : t('chart.slaRiskDist')}
            data={
              user.role === 'verifier'
                ? Object.entries(data.reduce<Record<string, number>>((acc, c) => {
                  if (c.category) acc[c.category] = (acc[c.category] ?? 0) + 1
                  return acc
                }, {})).map(([k, v]) => ({ label: t(`c.${k}`), value: v }))
                : [
                  { label: t('chart.onTrack'), value: data.filter(c => c.breach_risk === 'low').length, color: '#0d9488' },
                  { label: t('high'), value: data.filter(c => c.breach_risk === 'high').length, color: '#d97706' },
                  { label: t('breached'), value: data.filter(c => c.breach_risk === 'breached').length, color: '#dc2626' },
                ]
            }
          />
        </div>
      )}

      <div className="filters">
        <input placeholder={t('search')} aria-label={t('search')} value={q} onChange={e => setQ(e.target.value)} />
        <select aria-label={t('status')} value={status} onChange={e => setStatus(e.target.value)}>
          <option value="">{t('all')}</option>
          {user.role === 'verifier' && <option value="todo">{t('pending')}</option>}
          {['Pending Verification', 'Verified', 'Assigned', 'In Progress', 'Resolution Under Verification', 'Pending Admin Approval', 'Resolved', 'Reopened', 'Disputed'].map(s => <option key={s} value={s}>{t(`s.${s}`)}</option>)}
        </select>
      </div>

      {user.role === 'verifier' && (
        <div className="note info" role="status" style={{ marginBottom: 12 }}>
          <b>{t('aiv.verifierScopeTitle')}:</b> {t('aiv.verifierScopeBanner')}
        </div>
      )}

      {isOfficer && groupedCodes.size > 0 && (
        <div className="note teal row between" style={{ flexWrap: 'wrap', gap: 8, marginBottom: 12 }}>
          <span>
            <b>{t('cg.collapsedBanner')}:</b>{' '}
            {Array.from(groupedCodes.entries()).map(([code, cnt]) => `${code} (${cnt})`).join(', ')}
          </span>
          <div className="row" style={{ gap: 6 }}>
            <button type="button" className="btn sm" onClick={() => setShowGrouped(s => !s)}>
              {showGrouped ? t('cg.hideIndividual') : t('cg.showIndividual')}
            </button>
            {goTab && (
              <button type="button" className="btn sm primary" onClick={() => goTab('consolidated')}>
                {t('cg.openConsolidated')}
              </button>
            )}
          </div>
        </div>
      )}

      {admin && picked.length > 0 && (
        <section className="card bulk-bar">
          <div className="row between" style={{ marginBottom: 8 }}>
            <b className="row"><Eye size={16} /> {t('visibility')} ({picked.length})</b>
            <button className="btn sm" onClick={() => setPicked([])}><X size={14} /></button>
          </div>
          <Field label={t('publicNote')}><input value={note} onChange={e => setNote(e.target.value)} /></Field>
          <label className="check"><input type="checkbox" checked={photos} onChange={e => setPhotos(e.target.checked)} /> <span>{t('withPhotos')}</span></label>
          <div className="row">
            <button className="btn accent" disabled={act.busy} onClick={() => setVisible(true)}>{t('publish')}</button>
            <button className="btn" disabled={act.busy} onClick={() => setVisible(false)}>{t('hide')}</button>
          </div>
          <Err code={act.error} />
        </section>
      )}

      {rows.length > 0 ? (
        <div className="table queue-table">
          <table>
            <thead>
              <tr>
                {admin && <th />}
                <th>{t('complaintId')}</th>
                <th>{t('title')}</th>
                <th>{t('status')}</th>
                <th>{t('slaLeft')}</th>
                <th>{t('risk')}</th>
                {admin && <th>{t('visibility')}</th>}
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map(c => (
                <tr key={c.id}>
                  {admin && <td data-label=""><input type="checkbox" aria-label={c.ref} checked={picked.includes(c.id)} onChange={e => setPicked(e.target.checked ? [...picked, c.id] : picked.filter(x => x !== c.id))} /></td>}
                  <td data-label={t('complaintId')} className="mono pub-card-ref" style={{ whiteSpace: 'nowrap' }}>{c.ref}</td>
                  <td data-label={t('title')} className="queue-title-cell">
                    <b>{c.title}</b>
                    <span className="queue-sub">{t(`c.${c.category}`)}{c.area ? ` · ${c.area}` : ''}</span>
                    {(Boolean(c.sensitive && !c.human_reviewed) || Boolean(c.escalated_to_verifier) || Boolean(c.ai_verification_status) || (c.reopen_count ?? 0) > 0 || Boolean(c.recurrence_of) || Boolean(c.duplicate_of) || (c.active_cycle_number ?? 1) > 1) && (
                      <div className="row" style={{ gap: 4, marginTop: 4, flexWrap: 'wrap' }}>
                        {c.sensitive && !c.human_reviewed && <span className="badge bad nodot">{t('qFlag.needsReview')}</span>}
                        {c.escalated_to_verifier && <span className="badge wait nodot">{t('aiv.escalatedBadge')}</span>}
                        {c.ai_verification_status && (
                          <span className={`badge nodot ${c.ai_verification_status === 'ai_recommended_approve' ? 'good' : c.ai_verification_status === 'ai_rejected_rework' ? 'bad' : 'wait'}`}>
                            {t(`aiv.verdict.${c.ai_verification_status}`)}
                          </span>
                        )}
                        {(c.reopen_count ?? 0) > 0 && <span className="badge wait nodot">{t('qFlag.reopened')} ({c.reopen_count})</span>}
                        {c.recurrence_of && <span className="badge teal nodot">{t('qFlag.recurrence')}</span>}
                        {c.duplicate_of && <span className="badge neutral nodot">{t('qFlag.duplicate')}</span>}
                        {(c.active_cycle_number ?? 1) > 1 && <span className="badge info nodot">{t('qFlag.cycle')} #{c.active_cycle_number}</span>}
                      </div>
                    )}
                  </td>
                  <td data-label={t('status')}><Badge status={c.status} /></td>
                  <td data-label={t('slaLeft')} className="tabular">
                    {c.sla_hours_left}
                    <div className={`sla-meter ${c.breach_risk}`} aria-hidden="true">
                      <i style={{ width: c.breach_risk === 'breached' ? '100%' : c.breach_risk === 'high' ? '78%' : '36%' }} />
                    </div>
                  </td>
                  <td data-label={t('risk')}><span className={`badge ${c.breach_risk === 'low' ? 'good' : c.breach_risk === 'high' ? 'wait' : 'bad'}`}>{t(c.breach_risk)}</span></td>
                  {admin && <td data-label={t('visibility')}><span className={`badge nodot ${c.visible ? 'teal' : 'neutral'}`}>{t(c.visible ? 'isPublic' : 'isHidden')}</span></td>}
                  <td data-label=""><button className="btn sm" onClick={() => open(c.ref)}>{t('open')}</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <EmptyState message={t('empty')} />}
    </>
  )
}

function Detail({ user, id, back, open }: { user: any; id: string; back: () => void; open?: (ref: string) => void }) {
  const { t, when } = useT()
  const { data: c, error, reload } = useLoad(`/staff/complaints/${id}`)
  const mem = useLoad<any>(`/staff/complaints/${id}/memory`)
  const users = useLoad<any[]>(user.role === 'admin' ? '/admin/users' : '/staff/notifications')
  const [text, setText] = useState('')
  const [kind, setKind] = useState('after')
  const [quality, setQuality] = useState(3)
  const [officerId, setOfficer] = useState('')
  const [truthData, setTruthData] = useState<any>(null)
  const act = useAction()
  if (!c) return <><button className="btn sm" onClick={back} style={{ marginBottom: 14 }}><ArrowLeft size={15} /> {t('back')}</button><Err code={error} /><Skeleton /></>
  const post = (path: string, body?: unknown) => act.run(async () => { await api('POST', path, body); setText(''); reload() })
  const noteBox = <Field label={t('note')}><textarea rows={3} value={text} onChange={e => setText(e.target.value)} /></Field>
  const need = text.trim().length < 5 || act.busy
  const uStep = (c.ai_trace ?? []).find((x: any) => x?.agent === 'understanding')?.out
  const injectionFlagged = Boolean((c.ai_trace ?? []).some((x: any) => x?.out?.prompt_injection_suspected))
  const truthDisp = truthData?.evidence_completeness?.disposition_summary
  const truthHasDispAlert = Boolean(truthDisp?.has_escalated_suspicious || truthDisp?.has_needs_reinspection)
  const truthNeedsAttention = Boolean(
    truthData
    && truthData.assessment_status !== 'blocked_human_review'
    && (
      ['contradictory_needs_review', 'partially_supported', 'insufficient_evidence'].includes(truthData.assessment_status)
      || truthHasDispAlert
    ),
  )

  return (
    <>
      <button className="btn sm" onClick={back} style={{ marginBottom: 14 }}><ArrowLeft size={15} /> {t('back')}</button>

      <div className="detail-grid">
        {/* Left main column */}
        <div>
          <section className="card">
            <div className="row between" style={{ marginBottom: 10 }}>
              <div>
                <small className="mono muted">{c.ref}</small>
                <h3 style={{ margin: 0 }}>{c.title}</h3>
              </div>
              <Badge status={c.status} />
            </div>
            <p>{c.description}</p>
            <StatusFlow status={c.status} />

            {c.sensitive && <p className="note danger"><AlertTriangle size={14} style={{ verticalAlign: '-2px', marginRight: 6 }} />{t('sensitive')}</p>}
            {injectionFlagged && (
              <div className="note warn">
                <b>{t('injection.staffBadge')}</b>
                <p style={{ marginTop: 4, marginBottom: 0 }}>{t('injection.staffNote')}</p>
              </div>
            )}
            {c.duplicate_of && !(mem.data?.duplicates?.length > 0) && <p className="note warn">{t('duplicate')}: <span className="mono">GRV-{1000 + c.duplicate_of}</span></p>}
            <Suspense fallback={null}>
              <ComplaintCommunityCard complaintRef={id} role={user.role} />
            </Suspense>
            {mem.error && <Err code={mem.error} />}
            {mem.data && (mem.data.relation_type === 'reopened' || mem.data.reopen_count > 0 || mem.data.duplicates?.length > 0 || mem.data.recurrences?.length > 0) && (
              <div className="note teal">
                <b className="row" style={{ marginBottom: 4 }}><BrainCircuit size={15} /> {t('memory')}</b>
                {mem.data.reopen_count > 0 && <p>{t('reopenedOriginal')} ({mem.data.reopen_count})</p>}
                {mem.data.duplicates?.length > 0 && <p>{t('activeDuplicates')}: {mem.data.duplicates.map((d: any) => <span key={d.ref}> {open ? <button className="link" onClick={() => open(d.ref)}>{d.ref}</button> : d.ref} ({d.match_score})</span>)}</p>}
                {mem.data.recurrences?.length > 0 && <p>{t('postResRecurrence')}: {mem.data.recurrences.map((d: any) => <span key={d.ref}> {open ? <button className="link" onClick={() => open(d.ref)}>{d.ref}</button> : d.ref} ({d.match_score})</span>)}</p>}
              </div>
            )}
          </section>

          {c.ai_verification && (
            <section className="card">
              <div className="card-title" style={{ justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
                <span className="row" style={{ gap: 6 }}>
                  <ShieldCheck size={17} style={{ color: c.ai_verification.verdict === 'ai_recommended_approve' ? 'var(--accent)' : c.ai_verification.verdict === 'ai_rejected_rework' ? 'var(--bad-dot)' : 'var(--wait-dot)' }} />
                  <h3>{t('aiv.title')}</h3>
                </span>
                <span className={`badge nodot ${c.ai_verification.verdict === 'ai_recommended_approve' ? 'good' : c.ai_verification.verdict === 'ai_rejected_rework' ? 'bad' : 'wait'}`}>
                  {t(`aiv.verdict.${c.ai_verification.verdict}`)}
                </span>
              </div>
              <p style={{ marginTop: 4 }}>{c.ai_verification.summary}</p>
              <div className="row" style={{ gap: 6, flexWrap: 'wrap', marginBottom: 8 }}>
                <span className="badge neutral nodot">{t('aiv.basis')}: {t(`truth.basis.${c.ai_verification.basis_level}`)}</span>
                <span className="badge neutral nodot">{t('aiv.gpsUnverifiedBadge')}</span>
                <span className="badge neutral nodot">{t('aiv.noAutoResolve')}</span>
              </div>
              {Array.isArray(c.ai_verification.checks) && c.ai_verification.checks.length > 0 && (
                <div className="row" style={{ gap: 4, flexWrap: 'wrap', marginBottom: 8 }}>
                  {c.ai_verification.checks.map((ck: any) => (
                    <span key={ck.key} className={`badge nodot ${ck.status === 'pass' ? 'good' : ck.status === 'fail' ? 'bad' : ck.status === 'warn' ? 'wait' : 'info'}`}>
                      {t(`aiv.chk.${ck.key}`)}: {t(`aiv.chkState.${ck.status}`)}
                    </span>
                  ))}
                </div>
              )}
              {c.ai_verification.hard_failures?.length > 0 && (
                <p className="note bad" style={{ margin: '6px 0' }}>
                  <b>{t('aiv.hardFailures')}:</b> {c.ai_verification.hard_failures.join(', ')}
                </p>
              )}
              {c.ai_verification.soft_warnings?.length > 0 && (
                <p className="note warn" style={{ margin: '6px 0' }}>
                  <b>{t('aiv.softWarnings')}:</b> {c.ai_verification.soft_warnings.join(', ')}
                </p>
              )}
              <small className="muted">{t('aiv.metadataCaveat')}</small>
            </section>
          )}

          {c.escalation && (
            <div className={`note ${c.escalation.pending ? 'warn' : 'info'}`} role="status" style={{ marginBottom: 12 }}>
              <b>{t('aiv.escalationInfo')} ({c.escalation.by}):</b> {c.escalation.reason}
              <br /><small className="muted">{when(c.escalation.at)} · {c.escalation.pending ? t('aiv.escalationPending') : t('aiv.escalationReviewed')}</small>
            </div>
          )}

          {user.role !== 'verifier' && <TruthPanel user={user} id={id} onLoaded={setTruthData} />}

          <Suspense fallback={<Skeleton />}>
            <CoordinationPanel user={user} complaintRef={id} />
          </Suspense>

          <ComplaintEscalationsCard complaintRef={id} />

          <section className="card">
            <div className="card-title"><Camera size={17} style={{ color: 'var(--accent)' }} /><h3>{t('evidence')}</h3></div>
            {c.evidence_comparison && (
              <div className={`note ${c.evidence_comparison.status === 'suspicious' ? 'warn' : c.evidence_comparison.status === 'matched' ? 'teal' : 'info'}`} role="status" style={{ marginBottom: 10 }}>
                <b>{t('evCompare.title')}:</b>{' '}
                <span className={`badge ${c.evidence_comparison.status === 'matched' ? 'good' : c.evidence_comparison.status === 'suspicious' ? 'bad' : 'wait'}`}>
                  {t(`evCompare.${c.evidence_comparison.status}`)}
                </span>
                {typeof c.evidence_comparison.dhash_distance === 'number' && <small className="muted"> · dHash Δ: {c.evidence_comparison.dhash_distance}</small>}
                {typeof c.evidence_comparison.luminance_delta === 'number' && <small className="muted"> · Visual Δ: {Math.round(c.evidence_comparison.luminance_delta * 100)}%</small>}
                <br /><small className="muted">{t('evCompare.advisoryNote')}</small>
              </div>
            )}
            {c.evidence.length > 0 ? (
              <div className="photos">
                {c.evidence.map((e: any) => (
                  <div className="evidence-item" key={e.id}>
                    <Photo id={e.id} caption={`${t(e.kind)} · ${e.by}`} />
                    <small>
                      <b>{t('serverReceived')}:</b> {when(e.received_at)}
                      {e.captured_at && <><br /><b>{t('deviceCaptured')}:</b> {when(e.captured_at)}</>}
                      {e.latitude != null && <><br /><b>{t('deviceGps')}:</b> {e.latitude.toFixed(5)}, {e.longitude.toFixed(5)}</>}
                      {e.location && !(e.latitude != null && /^-?\d+(\.\d+)?\s*,\s*-?\d+(\.\d+)?$/.test(String(e.location).trim())) && <><br />{e.location}</>}
                      <br /><span className="mono">SHA-256 {e.sha256.slice(0, 12)}…</span>
                    </small>
                    {e.flags.length > 0 && <div className="row" style={{ gap: 4, flexWrap: 'wrap' }}>{e.flags.map((f: string) => <span className="badge bad" key={f}>{t(`f.${f}`)}</span>)}</div>}
                    {(e.exif_meta?.advisory_flags || []).includes('exif_missing') && <div><span className="badge neutral">{t('f.exif_missing')}</span></div>}
                    {Array.isArray(e.near_duplicate_matches) && e.near_duplicate_matches.length > 0 && (
                      <small className="muted" style={{ display: 'block', marginTop: 4 }}>
                        {t('nearDupMatch')}: {e.near_duplicate_matches.map((m: any) => `${m.ref || m.kind} (d=${m.distance})`).join(', ')}
                      </small>
                    )}
                    {(e.flags.length > 0 || (e.exif_meta?.advisory_flags || []).length > 0) && (
                      <small className="muted" style={{ display: 'block', marginTop: 4 }}>{t('evidenceAdvisoryNote')}</small>
                    )}
                    {Array.isArray(e.dispositions) && e.dispositions.length > 0 && (
                      <div className="stack" style={{ gap: 4, marginTop: 6 }}>
                        {e.dispositions.map((d: any) => (
                          <small key={d.id} className="muted">
                            <span className={`badge ${d.disposition === 'cleared_as_benign' ? 'good' : d.disposition === 'escalated_suspicious' ? 'bad' : 'wait'}`}>
                              {t(`evDisp.${d.disposition}`)}
                            </span>{' '}
                            <b>{d.actor}</b> ({when(d.at)}): {d.reason}
                          </small>
                        ))}
                      </div>
                    )}
                    {(user.role === 'admin' || user.role === 'verifier') && e.by !== user.login_id && !(c.sensitive && !c.human_reviewed) && (e.flags.length > 0 || (e.exif_meta?.advisory_flags || []).length > 0) && (
                      <EvidenceDispositionForm evidenceId={e.id} onSaved={reload} />
                    )}
                  </div>
                ))}
              </div>
            ) : <EmptyState message={t('empty')} />}
          </section>

          <section className="card">
            <div className="card-title"><History size={17} style={{ color: 'var(--primary)' }} /><h3>{t('history')}</h3></div>
            {c.history.length > 0 ? (
              <ol className="timeline">
                {c.history.map((h: any, i: number) => (
                  <li key={i}>
                    <div className="row"><Badge status={h.new} /> <small>{h.actor} · {when(h.at)}</small></div>
                    {h.reason && <p>{h.reason}</p>}
                  </li>
                ))}
              </ol>
            ) : (c.reports.length === 0 && !c.feedback && <EmptyState message={t('empty')} />)}
            {c.reports.length > 0 && (
              <div className="stack" style={{ marginTop: 14 }}>
                {c.reports.map((r: any, i: number) => (
                  <div className="card subcard" style={{ marginBottom: 0 }} key={i}>
                    <b>{r.by}</b> <small>· {when(r.at)}</small>
                    <p style={{ marginTop: 4 }}>{r.text}</p>
                  </div>
                ))}
              </div>
            )}
            {c.feedback && <p className="ok" style={{ marginTop: 12 }}>{t('feedback')}: {c.feedback.rating}/5 {c.feedback.comment}</p>}
          </section>
        </div>

        {/* Right metadata + workflow column */}
        <div>
          <section className="card">
            <div className="card-title"><FileCheck2 size={17} style={{ color: 'var(--primary)' }} /><h3>{t('caseDetails')}</h3></div>
            <dl>
              <dt>{t('category')}</dt><dd>{t(`c.${c.category}`)} / {t(`sc.${c.subcategory}`)}</dd>
              <dt>{t('department')}</dt><dd>{t(`d.${c.department}`)}</dd>
              <dt>{t('urgency')}</dt><dd><span className={`badge ${['critical', 'high'].includes(c.urgency) ? 'bad' : c.urgency === 'low' ? 'good' : 'wait'}`}>{t(`csi.level.${c.urgency || 'medium'}`)}</span></dd>
              <dt>{t('area')}</dt><dd>{[c.area, c.street, c.landmark, c.ward, c.address].filter(Boolean).join(', ') || '—'}</dd>
              {uStep?.clarification_answer && <><dt>{t('citizenClarification')}</dt><dd>{uStep.clarification_answer}</dd></>}
              <dt>{t('mobile')}</dt><dd className="mono">{c.phone || '—'}</dd>
              <dt>{t('slaLeft')}</dt><dd className="tabular">{c.sla_hours_left} · <span className={`badge ${c.breach_risk === 'low' ? 'good' : 'bad'}`}>{t(c.breach_risk)}</span></dd>
              {(c.active_cycle_number || 1) > 1 && <><dt>{t('slaCycle')}</dt><dd className="tabular">#{c.active_cycle_number}</dd></>}
              {c.cycle_sla_due && c.original_sla_due && <><dt>{t('originalSlaDue')}</dt><dd className="tabular">{when(c.original_sla_due)}</dd></>}
            </dl>
            {c.latitude != null && (
              <div className="stack" style={{ gap: 6, marginTop: 8 }}>
                <small className="muted">
                  <b>{t('deviceGps')}:</b> <span className="mono">{c.latitude.toFixed(5)}, {c.longitude.toFixed(5)}</span>
                  {c.gps_accuracy != null && <> · ±{Math.round(c.gps_accuracy)} m</>}
                  {c.gps_captured_at && <> · {when(c.gps_captured_at)}</>}
                </small>
                <a className="btn sm" href={`https://www.google.com/maps?q=${c.latitude},${c.longitude}`} target="_blank" rel="noreferrer">
                  <MapPin size={14} /> {t('map')}
                </a>
              </div>
            )}
          </section>

          <Suspense fallback={<Skeleton />}>
            <SeverityPanel complaintRef={id} user={user} onUpdated={reload} />
          </Suspense>

          {user.role === 'officer' && ['Assigned', 'Reopened', 'In Progress'].includes(c.status) && (
            <section className="card">
              <div className="card-title"><SlidersHorizontal size={17} style={{ color: 'var(--accent)' }} /><h3>{t('actions')}</h3></div>
              {['Assigned', 'Reopened'].includes(c.status) && <button className="btn primary" onClick={() => post(`/officer/${id}/start`)}>{t('start')}</button>}
              {c.status === 'In Progress' && (
                <>
                  <Field label={t('evidence')}><select value={kind} onChange={e => setKind(e.target.value)}><option value="before">{t('before')}</option><option value="after">{t('after')}</option></select></Field>
                  <CameraCapture onShot={async s => { await api('POST', `/officer/${id}/evidence`, shotForm(s, { kind })); reload() }} />
                  <Field label={t('workReport')}><textarea rows={3} value={text} onChange={e => setText(e.target.value)} /></Field>
                  <div className="row">
                    <button className="btn" disabled={need} onClick={() => post(`/officer/${id}/progress`, { text })}>{t('addProgress')}</button>
                    <button className="btn accent" disabled={need} onClick={() => post(`/officer/${id}/submit`, { text })}>{t('submitResolution')}</button>
                  </div>
                </>
              )}
              <Err code={act.error} />
            </section>
          )}

          {user.role === 'verifier' && <TruthPanel user={user} id={id} onLoaded={setTruthData} />}

          {user.role === 'verifier' && c.status === 'Pending Verification' && (
            c.sensitive && !c.human_reviewed ? (
              <section className="card">
                <div className="card-title"><ShieldCheck size={17} style={{ color: 'var(--wait-dot)' }} /><h3>{t('inspectionReport')}</h3></div>
                <p className="note warn" style={{ margin: 0 }}>{t('blockedHumanReview')}</p>
              </section>
            ) : (
              <section className="card">
                <div className="card-title"><ShieldCheck size={17} style={{ color: 'var(--accent)' }} /><h3>{t('inspectionReport')}</h3></div>
                <CameraCapture onShot={async s => { await api('POST', `/verifier/${id}/photo`, shotForm(s)); reload() }} />
                {noteBox}
                <div className="decision-tray">
                  <div className="row">{['genuine', 'not_found', 'false_report', 'disputed'].map(r =>
                    <button key={r} className={`btn ${r === 'genuine' ? 'accent' : r === 'false_report' ? 'danger' : ''}`} disabled={need} onClick={() => post(`/verifier/${id}/inspect`, { result: r, text })}>{t(r)}</button>)}</div>
                </div>
                <Err code={act.error} />
              </section>
            )
          )}

          {user.role === 'verifier' && c.status === 'Resolution Under Verification' && (
            c.sensitive && !c.human_reviewed ? (
              <section className="card">
                <div className="card-title"><ShieldCheck size={17} style={{ color: 'var(--wait-dot)' }} /><h3>{t('actions')}</h3></div>
                <p className="note warn" style={{ margin: 0 }}>{t('blockedHumanReview')}</p>
              </section>
            ) : (
              <section className="card">
                <div className="card-title"><ShieldCheck size={17} style={{ color: 'var(--accent)' }} /><h3>{t('actions')}</h3></div>
                <Field label={t('quality')}><input type="number" min={1} max={5} value={quality} onChange={e => setQuality(+e.target.value)} /></Field>
                {noteBox}
                <div className="decision-tray">
                  <div className="row">
                    <button className="btn accent" disabled={need} onClick={() => post(`/verifier/${id}/review`, { approve: true, quality, text })}>{t('approve')}</button>
                    <button className="btn danger" disabled={need} onClick={() => post(`/verifier/${id}/review`, { approve: false, text })}>{t('reject')}</button>
                  </div>
                </div>
                <Err code={act.error} />
              </section>
            )
          )}

          {user.role === 'admin' && (
            <>
              <section className="card">
                <div className="card-title"><SlidersHorizontal size={17} style={{ color: 'var(--primary)' }} /><h3>{t('actions')}</h3></div>
                {['Verified', 'Reopened', 'Assigned', 'In Progress'].includes(c.status) && (
                  <div className="row" style={{ marginBottom: 10 }}>
                    <select style={{ flex: 1 }} aria-label={t('assign')} value={officerId} onChange={e => setOfficer(e.target.value)}>
                      <option value="">{t('assign')}</option>
                      {users.data?.filter(u => u.role === 'officer' && u.active).map(u => <option key={u.id} value={u.id}>{u.login_id} · {u.name}</option>)}
                    </select>
                    <button className="btn primary" disabled={!officerId} onClick={() => post(`/admin/complaints/${id}/assign`, { officer_id: +officerId })}>{t('assign')}</button>
                  </div>
                )}
                {noteBox}
                {c.status === 'Pending Admin Approval' && c.human_verifier_required && (
                  <div className="note info" role="status" style={{ marginBottom: 10 }}>
                    <b>{t('aiv.humanGateNotice')}</b>
                  </div>
                )}
                {c.status === 'Pending Admin Approval' && truthNeedsAttention && (
                  <div className="note warn" role="status" style={{ marginBottom: 10 }}>
                    <b>{t('truth.adminApprovalAdvisory')}</b>
                    {truthHasDispAlert && (
                      <p style={{ margin: '4px 0 0' }}>{t('truth.adminApprovalDispAlert')}</p>
                    )}
                  </div>
                )}
                <div className="row" style={{ flexWrap: 'wrap', gap: 6 }}>
                  {c.sensitive && !c.human_reviewed && <button className="btn accent" disabled={need} onClick={() => post(`/admin/complaints/${id}/decide`, { action: 'review_ok', text })}>{t('reviewOk')}</button>}
                  {c.status === 'Pending Admin Approval' && (
                    <>
                      <button className="btn accent" disabled={need} onClick={() => post(`/admin/complaints/${id}/decide`, { action: 'final_approve', text })}>{t('finalApprove')}</button>
                      <button className="btn" disabled={need} onClick={() => post(`/admin/complaints/${id}/decide`, { action: 'return_rework', text })}>{t('returnRework')}</button>
                      <button className="btn" disabled={need} onClick={() => post(`/admin/complaints/${id}/decide`, { action: 'reinspect', text })}>{t('reinspect')}</button>
                    </>
                  )}
                  {!c.escalated_to_verifier && ['Pending Admin Approval', 'Resolution Under Verification', 'In Progress', 'Verified', 'Pending Verification'].includes(c.status) && (
                    <button className="btn warn" disabled={need} onClick={() => post(`/admin/complaints/${id}/decide`, { action: 'escalate_verification', text })}>
                      {t('aiv.escalateBtn')}
                    </button>
                  )}
                  {c.status === 'Resolution Under Verification' && (
                    <>
                      <button className="btn" disabled={need} onClick={() => post(`/admin/complaints/${id}/decide`, { action: 'return_rework', text })}>{t('returnRework')}</button>
                      <button className="btn" disabled={need} onClick={() => post(`/admin/complaints/${id}/decide`, { action: 'reinspect', text })}>{t('reinspect')}</button>
                    </>
                  )}
                  {['Disputed', 'Pending Verification'].includes(c.status) && (
                    <>
                      <button className="btn" disabled={need} onClick={() => post(`/admin/complaints/${id}/decide`, { action: 'accept', text })}>{t('accept')}</button>
                      <button className="btn" disabled={need} onClick={() => post(`/admin/complaints/${id}/decide`, { action: 'reinspect', text })}>{t('reinspect')}</button>
                    </>
                  )}
                  {c.status === 'Disputed' && <button className="btn danger" disabled={need} onClick={() => post(`/admin/complaints/${id}/decide`, { action: 'uphold_false', text })}>{t('upholdFalse')}</button>}
                </div>
                <Err code={act.error} />
              </section>
              <AdminVisibilityCard key={`${c.id}-${c.visible}-${c.public_photos}-${c.public_note ?? ''}`} c={c} reload={reload} />
            </>
          )}
        </div>
      </div>

      <Chat path="/ai/staff" extra={{ complaint_id: c.ref }} />
    </>
  )
}

function Performance({ user }: { user: any }) {
  const { t } = useT()
  const [period, setPeriod] = useState('month')
  const { data, error } = useLoad<any>(`/staff/leaderboard?period=${period}`)
  const rewards = useLoad<any[]>(user.role === 'admin' ? '/admin/rewards' : '/staff/notifications')
  const act = useAction()
  const month = new Date().toISOString().slice(0, 7)
  const isArray = Array.isArray(data)
  const rows: any[] = isArray ? data : []
  const mine = isArray ? rows.find(r => r.officer_id === user.id) : data?.mine
  const depts: any[] = isArray ? [] : (data?.departments ?? [])
  return (
    <>
      <div className="filters">
        <Field label={t('period')}>
          <select value={period} onChange={e => setPeriod(e.target.value)}>{['month', 'quarter', 'year'].map(p => <option key={p} value={p}>{t(p)}</option>)}</select>
        </Field>
      </div>
      <Err code={error || act.error} />
      {mine && (
        <>
          <div className="grid stats">
            {([['assigned', mine.assigned], ['pending', mine.pending], ['inProgress', mine.in_progress], ['resolved', mine.completed], ['verified', mine.verified], ['reopened', mine.reopened],
              ['avgHours', mine.avg_hours], ['sla', `${mine.sla}%`], ['feedback', mine.feedback], ['currentMilestone', mine.current_milestone], ['milestone', mine.next_milestone ?? '—'], ['earned', mine.milestone_rewards + mine.monthly_rewards]] as const)
              .map(([k, v]) => <Stat key={k} label={t(k)} value={v} tone={k === 'verified' || k === 'earned' ? 'teal' : k === 'reopened' ? 'red' : 'navy'} />)}
          </div>
          {mine.next_milestone && (
            <div className="progress-wrap">
              <div className="progress-head">
                <span>{t('milestoneProgress')}</span>
                <b className="tabular">{mine.lifetime_verified} / {mine.next_milestone}</b>
              </div>
              <progress max={mine.next_milestone} value={mine.lifetime_verified} aria-label={t('milestoneProgress')} />
            </div>
          )}
          {user.role === 'officer' && (
            <section className="card">
              <div className="row between" style={{ marginBottom: 8 }}>
                <h3 style={{ margin: 0 }}>{t('score')}: <span className="tabular">{mine.score}</span></h3>
                {mine.eligible ? <span className="badge good">{t('eligible')}</span> : <span className="badge neutral">{t('eligible')}: —</span>}
              </div>
              {mine.parts && (
                <div className="breakdown-grid">
                  {Object.entries(mine.parts).map(([k, v]) => (
                    <div className="breakdown-item" key={k}>
                      <span>{t(k === 'reopen' ? 'reopen_w' : k)}</span>
                      <b className="tabular">{String(v)}</b>
                    </div>
                  ))}
                </div>
              )}
              {mine.parts && (
                <div style={{ marginTop: 14 }}>
                  <GroupedBarChart
                    title={t('chart.myScoreParts')}
                    rows={Object.entries(mine.parts).map(([k, v]) => ({
                      label: t(k === 'reopen' ? 'reopen_w' : k),
                      val: Math.max(0, Number(v) || 0),
                    }))}
                    series={[{ key: 'val', label: t('chart.score'), color: '#0d9488' }]}
                  />
                </div>
              )}
            </section>
          )}
        </>
      )}
      {user.role === 'officer' && depts.length > 0 && (
        <div style={{ marginBottom: 16 }}>
          <GroupedBarChart
            title={t('chart.deptPerf')}
            rows={depts.map(d => ({ label: t(`d.${d.department}`), score: Number(d.avg_score) || 0, sla: Number(d.avg_sla) || 0 }))}
            series={[
              { key: 'score', label: t('avgScore'), color: '#0f2d59' },
              { key: 'sla', label: `${t('avgSla')} %`, color: '#0d9488' },
            ]}
          />
        </div>
      )}
      {user.role === 'officer' && depts.length > 0 && (
        <section className="card">
          <div className="card-title"><BarChart3 size={17} style={{ color: 'var(--primary)' }} /><h3>{t('deptSummary')}</h3></div>
          <div className="table compact">
            <table>
              <thead>
                <tr>
                  <th>{t('department')}</th>
                  <th>{t('officersCount')}</th>
                  <th>{t('verified')}</th>
                  <th>{t('quality')}</th>
                  <th>{t('avgSla')}</th>
                  <th>{t('avgHours')}</th>
                  <th>{t('avgScore')}</th>
                </tr>
              </thead>
              <tbody>
                {depts.map(d => (
                  <tr key={d.department}>
                    <td><b>{t(`d.${d.department}`)}</b></td>
                    <td className="tabular">{d.officer_count}</td>
                    <td className="tabular">{d.verified}</td>
                    <td className="tabular">{d.avg_quality}</td>
                    <td className="tabular">{d.avg_sla}%</td>
                    <td className="tabular">{d.avg_hours}</td>
                    <td className="tabular"><b>{d.avg_score}</b></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      {user.role === 'admin' && rows.length > 0 && (
        <div style={{ marginBottom: 16 }}>
          <GroupedBarChart
            title={t('chart.officerPerf')}
            rows={rows.map(r => ({ label: `${r.login_id} (${r.name})`, score: Number(r.score) || 0, verified: Number(r.verified) || 0 }))}
            series={[
              { key: 'score', label: t('score'), color: '#0f2d59' },
              { key: 'verified', label: t('verified'), color: '#0d9488' },
            ]}
          />
        </div>
      )}
      {user.role === 'admin' && (
        <div className="table compact perf-table">
          <table>
            <thead><tr>{['officer', 'department', 'verified', 'quality', 'sla', 'avgHours', 'milestone', 'score', 'eligible'].map(k => <th key={k}>{t(k)}</th>)}<th /></tr></thead>
            <tbody>
              {rows.map(r => (
                <tr key={r.officer_id}>
                  <td><b>{r.login_id}</b><br /><small>{r.name}</small></td>
                  <td>{r.department && t(`d.${r.department}`)}</td>
                  <td className="tabular">{r.verified}</td>
                  <td className="tabular">{r.quality}</td>
                  <td className="tabular">{r.sla}%</td>
                  <td className="tabular">{r.avg_hours}</td>
                  <td className="tabular">{r.lifetime_verified}/{r.next_milestone ?? '—'}</td>
                  <td className="tabular">
                    <b>{r.score}</b>
                    {r.parts && (
                      <details className="breakdown-details">
                        <summary>{t('breakdown')}</summary>
                        <div className="breakdown-list">
                          {Object.entries(r.parts).map(([k, v]) => (
                            <div key={k}><span>{t(k === 'reopen' ? 'reopen_w' : k)}</span><b className="tabular">{String(v)}</b></div>
                          ))}
                        </div>
                      </details>
                    )}
                  </td>
                  <td>{r.eligible ? <span className="badge good nodot" aria-label={t('eligible')}><Check size={12} /></span> : '—'}</td>
                  <td>{period === 'month' && r.eligible && <button className="btn sm accent" style={{ whiteSpace: 'nowrap' }} onClick={() => act.run(async () => { await api('POST', '/admin/rewards/approve', { month, officer_id: r.officer_id }); rewards.reload() })}>{t('approveWinner')}</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {user.role === 'admin' && rewards.data && rewards.data.length > 0 && (
        <div className="stack" style={{ marginTop: 14 }}>
          {rewards.data.map(r => <p key={r.month} className="ok row" style={{ justifyContent: 'flex-start', gap: 6 }}><Award size={15} className="ico-accent" /> <span>{r.month} · {r.name} · ₹{r.amount}</span></p>)}
        </div>
      )}
    </>
  )
}

function TruthPanel({ user, id, onLoaded }: { user: any; id: string; onLoaded?: (data: any) => void }) {
  const { t, when } = useT()
  const { data, error, loading, reload } = useLoad<any>(`/staff/complaints/${id}/truth`)
  const act = useAction()
  useEffect(() => {
    if (data && onLoaded) onLoaded(data)
  }, [data, onLoaded])
  if (loading && !data) return <section className="card"><Skeleton /></section>
  if (!data) return error ? <section className="card"><Err code={error} /></section> : null

  const stTone = (st: string) =>
    st === 'supported_verified' ? 'good'
      : st === 'contradictory_needs_review' ? 'bad'
        : st === 'blocked_human_review' || st === 'partially_supported' ? 'wait'
          : st === 'supported_pending_verification' ? 'teal'
            : 'neutral'
  const verTone = (st?: string) =>
    st === 'verified_independent' ? 'good'
      : st === 'self_verification_violation' ? 'bad'
        : st === 'verifier_approved_pending_admin' ? 'info'
          : 'neutral'
  const sevTone = (sev: string) => sev === 'high' ? 'bad' : sev === 'medium' ? 'wait' : 'neutral'
  const canAssess = (user.role === 'admin' || user.role === 'verifier') && data.assessment_status !== 'blocked_human_review'
  const ev = data.evidence_completeness
  const cmp = data.resolution_consistency
  const ver = data.verification_status
  const cit = data.citizen_feedback_status
  const ep = data.epistemic_breakdown
  const ba = ev?.before_after_comparison
  const disp = ev?.disposition_summary
  const cv = cit?.community_group_context
  const sevCtx = data.severity_context

  return (
    <section className={`card truth-card tone-${data.assessment_status}`}>
      <div className="row between" style={{ marginBottom: 8 }}>
        <div className="card-title" style={{ marginBottom: 0 }}>
          <ShieldCheck size={18} style={{ color: 'var(--accent)' }} />
          <h3>{t('truth.title')}</h3>
        </div>
        <span className={`badge ${stTone(data.assessment_status)}`}>{t(`truth.st.${data.assessment_status}`)}</span>
      </div>

      <p className="note teal" style={{ marginTop: 0 }}>{t('truth.advisory')}</p>

      <div className="row between" style={{ marginBottom: 10 }}>
        <div className="row">
          <span className="badge neutral nodot">{t('truth.cycle')} {data.cycle_number}</span>
          <span className="badge info nodot">{t('truth.basisLabel')}: {t(`truth.bl.${data.basis_level}`)}</span>
        </div>
        {canAssess && (
          <button
            className="btn sm"
            disabled={act.busy}
            onClick={() => act.run(async () => { await api('POST', `/staff/complaints/${id}/truth/assess`); reload() })}
          >
            <RefreshCw size={13} /> {t('truth.runAssess')}
          </button>
        )}
      </div>
      <Err code={error || act.error} />

      <div className="card subcard">
        <small className="muted" style={{ fontWeight: 700, display: 'block', marginBottom: 4 }}>{t('truth.nextStep')}</small>
        <b>{t(data.recommended_action_key)}</b>
      </div>

      {data.assessment_status !== 'blocked_human_review' && (
        <>
          <dl>
            <dt>{t('truth.evidence')}</dt>
            <dd>
              <span className={`badge ${ev?.status === 'complete' ? 'good' : ev?.status === 'partial' ? 'wait' : 'neutral'}`}>{t(`truth.ev.${ev?.status}`)}</span>
              <small style={{ display: 'block', marginTop: 2 }}>
                {t('truth.freshAfter')}: <b>{ev?.has_fresh_after_photo ? t('truth.yes') : t('truth.no')}</b> ·{' '}
                {t('truth.beforePhoto')}: <b>{ev?.has_before_photo ? t('truth.yes') : t('truth.no')}</b> ·{' '}
                {t('truth.inspectionPhoto')}: <b>{ev?.has_inspection_photo ? t('truth.yes') : t('truth.no')}</b>
              </small>
              {ev?.duplicate_reuse_detected && <span className="badge bad" style={{ marginTop: 4 }}>{t('truth.reuseFlag')}</span>}
              {ev?.active_flags?.length > 0 && <div style={{ marginTop: 4 }}>{ev.active_flags.map((fl: string) => <span className="badge wait" key={fl}>{t(`f.${fl}`) !== fl ? t(`f.${fl}`) : fl}</span>)}</div>}
              {ev?.advisory_flags?.length > 0 && (
                <small className="muted" style={{ display: 'block', marginTop: 4 }}>{t('truth.advisoryNotFraud')}</small>
              )}
              {ba?.near_identical_before_after && (
                <div style={{ marginTop: 4 }}>
                  <span className="badge wait">{t('truth.baNearIdentical')}</span>
                  <small className="muted" style={{ display: 'block', marginTop: 2 }}>{t('truth.lim.visual_similarity_does_not_prove_fraud_or_failed_repair')}</small>
                </div>
              )}
              {disp && (disp.has_escalated_suspicious || disp.has_needs_reinspection || disp.cleared_count > 0) && (
                <div style={{ marginTop: 4 }}>
                  <div className="row" style={{ gap: 4, flexWrap: 'wrap' }}>
                    {disp.has_escalated_suspicious && <span className="badge bad">{t('truth.dispEscalated')}</span>}
                    {disp.has_needs_reinspection && <span className="badge wait">{t('truth.dispReinspection')}</span>}
                    {disp.cleared_count > 0 && <span className="badge good">{t('truth.dispCleared')} ({disp.cleared_count})</span>}
                  </div>
                  {disp.cleared_count > 0 && disp.original_flags_preserved && (
                    <small className="muted" style={{ display: 'block', marginTop: 2 }}>{t('truth.dispHistoryPreserved')}</small>
                  )}
                </div>
              )}
            </dd>

            <dt>{t('truth.comparison')}</dt>
            <dd>
              <span className={`badge ${cmp?.status === 'consistent' ? 'good' : cmp?.status === 'mismatch' ? 'bad' : 'wait'}`}>{t(`truth.cmp.${cmp?.status}`)}</span>
            </dd>

            <dt>{t('truth.verification')}</dt>
            <dd>
              <span className={`badge ${verTone(ver?.status)}`}>{t(`truth.ver.${ver?.status}`)}</span>
              <small style={{ display: 'block', marginTop: 2 }}>
                {ver?.separation_of_duties_ok ? t('truth.independenceOk') : t('truth.independenceFail')}
              </small>
              {ver?.multiple_verifier_rejections && (
                <small style={{ display: 'block', marginTop: 2 }}>
                  <span className="badge wait">{t('truth.multiRejections')} ({ver.rejection_count_total})</span>
                </small>
              )}
              {ver?.verifier_approved_then_admin_returned && (
                <small style={{ display: 'block', marginTop: 2 }}>
                  <span className="badge wait">{t('truth.adminReturned')} ({ver.admin_return_count})</span>
                </small>
              )}
            </dd>

            <dt>{t('truth.citizen')}</dt>
            <dd>
              <span className={`badge ${cit?.feedback_status === 'positive' ? 'good' : cit?.feedback_status === 'negative' ? 'bad' : 'neutral'}`}>{t(`truth.fb.${cit?.feedback_status}`)}</span>
              {cit?.rating != null && <small> ({cit.rating}/5)</small>}
              <small style={{ display: 'block', marginTop: 2 }}>
                {t('truth.historicalReopen')}: <b>{cit?.historical_reopen_count ?? 0}</b> ·{' '}
                {t('truth.currentCycleReopen')}: <b>{cit?.current_cycle_reopened ? t('truth.yes') : t('truth.no')}</b>
              </small>
              {cv && (
                <small className="muted" style={{ display: 'block', marginTop: 4 }}>
                  <b>{t('truth.cvLabel')}:</b> {cv.group_code} · {t('truth.cvConfirmedMembers')}: {cv.confirmed_member_count} · {t('truth.cvPostApproval')}: {cv.post_approval_report_count} ({t('truth.cvNotVerified')})
                </small>
              )}
            </dd>

            {sevCtx && (
              <>
                <dt>{t('truth.csiContextLabel')}</dt>
                <dd>
                  <span className={`badge ${['critical', 'high'].includes(sevCtx.priority_level) ? 'bad' : sevCtx.priority_level === 'low' ? 'good' : 'wait'}`}>
                    {t(`csi.level.${sevCtx.priority_level}`)}
                  </span>
                  <small className="muted" style={{ display: 'block', marginTop: 2 }}>{t('truth.csiContextOnly')}</small>
                </dd>
              </>
            )}
          </dl>

          <h4 style={{ marginTop: 14 }}>{t('truth.contradictions')}</h4>
          {data.contradictions?.length > 0 ? (
            <div className="stack">
              {data.contradictions.map((x: any) => (
                <div className={`truth-contra sev-${x.severity}`} key={x.code}>
                  <span className={`badge nodot ${sevTone(x.severity)}`}>{t(`truth.severity_${x.severity}`)}</span>
                  <span>{t(x.message_key)}</span>
                </div>
              ))}
            </div>
          ) : <p className="ok">{t('truth.noContradictions')}</p>}

          {ep && (
            <div className="truth-epistemic">
              <div>
                <h4>{t('truth.verifiedFacts')}</h4>
                {ep.verified_facts?.length ? <ul className="truth-list">{ep.verified_facts.map((k: string) => <li key={k}>{t(`truth.ep.${k}`)}</li>)}</ul> : <small className="muted">—</small>}
              </div>
              <div>
                <h4>{t('truth.reportedClaims')}</h4>
                {ep.reported_claims?.length ? <ul className="truth-list">{ep.reported_claims.map((k: string) => <li key={k}>{t(`truth.ep.${k}`)}</li>)}</ul> : <small className="muted">—</small>}
              </div>
              <div>
                <h4>{t('truth.inferences')}</h4>
                {ep.inferences?.length ? <ul className="truth-list">{ep.inferences.map((k: string) => <li key={k}>{t(`truth.ep.${k}`)}</li>)}</ul> : <small className="muted">—</small>}
              </div>
              <div>
                <h4>{t('truth.missingEvidence')}</h4>
                {ep.missing_evidence?.length ? <ul className="truth-list">{ep.missing_evidence.map((k: string) => <li key={k}>{t(`truth.ep.${k}`)}</li>)}</ul> : <small className="muted">—</small>}
              </div>
            </div>
          )}

          <details style={{ marginTop: 12 }}>
            <summary style={{ cursor: 'pointer', fontSize: 13, fontWeight: 600, color: 'var(--muted)' }}>{t('truth.limitations')}</summary>
            <ul className="truth-list" style={{ marginTop: 6 }}>
              {(data.limitations ?? []).map((k: string) => <li key={k}>{t(`truth.lim.${k}`)}</li>)}
            </ul>
          </details>

          <details style={{ marginTop: 10 }}>
            <summary style={{ cursor: 'pointer', fontSize: 13, fontWeight: 600, color: 'var(--primary)' }}>
              {t('truth.snapshots')} ({data.snapshots?.length ?? 0})
            </summary>
            {data.snapshots?.length ? (
              <div className="truth-snap-list" style={{ marginTop: 8 }}>
                {data.snapshots.map((s: any) => (
                  <div className="truth-snap-item" key={s.id}>
                    <div className="row between">
                      <span className={`badge truth-wrap-badge ${stTone(s.assessment_status)}`}>{t(`truth.st.${s.assessment_status}`)}</span>
                      <span className="badge neutral nodot">{t('truth.cycle')} {s.cycle_number}</span>
                    </div>
                    <div className="truth-snap-meta">
                      <span className="mono">{when(s.created_at)}</span>
                      <span>· {t(`truth.tr.${s.trigger}`)}</span>
                      <span>· {t(`truth.bl.${s.basis_level}`)}</span>
                    </div>
                  </div>
                ))}
              </div>
            ) : <p className="muted" style={{ marginTop: 6 }}>{t('truth.noSnapshots')}</p>}
          </details>
        </>
      )}
    </section>
  )
}

function ComplaintEscalationsCard({ complaintRef }: { complaintRef: string }) {
  const { t, when } = useT()
  const { data, error } = useLoad<any>(`/staff/complaints/${complaintRef}/escalations`)
  if (error || !data) return null
  const cycles: any[] = data.cycles ?? []
  const events: any[] = data.events ?? []
  return (
    <section className="card">
      <div className="card-head-row">
        <div className="card-title" style={{ marginBottom: 0 }}>
          <Clock size={17} className="ico-warn" />
          <h3>{t('escPanel.title')}</h3>
        </div>
        <span className="badge info nodot">{t('escPanel.activeCycle')}: #{data.active_cycle_number ?? 1}</span>
      </div>
      <dl>
        <dt>{t('escPanel.originalDue')}</dt><dd className="tabular">{data.original_sla_due ? when(data.original_sla_due) : '—'}</dd>
        {data.cycle_sla_due && <><dt>{t('escPanel.cycleDue')}</dt><dd className="tabular">{when(data.cycle_sla_due)}</dd></>}
      </dl>
      {cycles.length > 0 ? (
        <ol className="timeline">
          {cycles.map((cy: any, idx: number) => (
            <li key={cy.id ?? idx}>
              <span className="badge neutral nodot">{t('qFlag.cycle')} #{cy.cycle_number}</span>{' '}
              <small>{when(cy.started_at)} → {when(cy.due_at)}</small>
              {cy.reopen_reason && <p>{cy.reopen_reason}</p>}
            </li>
          ))}
        </ol>
      ) : <small className="muted" style={{ display: 'block', marginBottom: 8 }}>{t('escPanel.noCycles')}</small>}
      {events.length > 0 ? (
        <div className="stack" style={{ marginTop: 8 }}>
          {events.map((ev: any) => (
            <div key={ev.id} className={`note ${ev.status === 'intervention_required' ? 'danger' : 'warn'}`} style={{ margin: 0 }}>
              <b>{ev.trigger_type}</b> · {ev.target_role} · <span className="mono">{ev.status}</span>
              {ev.reason && <small style={{ display: 'block', marginTop: 2 }}>{ev.reason}</small>}
            </div>
          ))}
        </div>
      ) : <small className="muted" style={{ display: 'block' }}>{t('escPanel.noEvents')}</small>}
    </section>
  )
}

function JudgeDemoHub({ goTab, open }: { goTab?: (tab: string) => void; open?: (ref: string) => void }) {
  const { t } = useT()
  const policies = useLoad<any[]>('/admin/policies')
  const audit = useLoad<any[]>('/admin/audit')
  const coord = useLoad<any>('/admin/coordination/intelligence')
  const truth = useLoad<any>('/admin/truth/summary')
  const followups = useLoad<any[]>('/admin/followups/recommendations')
  const mem = useLoad<any>('/staff/memory/summary?days=90')
  const esc = useLoad<any>('/admin/escalations')
  const complaints = useLoad<any[]>('/staff/complaints')

  const injectionCount = Array.isArray(audit.data)
    ? audit.data.filter(a => String(a.action || '').includes('prompt_injection')).length
    : null
  const loopCount = coord.data
    ? (coord.data.loops?.length ?? 0) + (coord.data.overdue_tasks?.length ?? 0)
    : null
  const flaggedCase = Array.isArray(complaints.data)
    ? complaints.data.find(c => c.sensitive && !c.human_reviewed) ?? complaints.data.find(c => c.reopen_count > 0) ?? null
    : null

  const items = [
    {
      key: 'ext1',
      title: t('extHub.ext1Title'),
      value: Array.isArray(policies.data) ? policies.data.length : '—',
      metric: t('extHub.ext1Metric'),
      layer: t('extHub.layerHuman'),
      tone: 'teal',
      onOpen: () => goTab?.('policies'),
    },
    {
      key: 'ext2',
      title: t('extHub.ext2Title'),
      value: injectionCount ?? '—',
      metric: t('extHub.ext2Metric'),
      layer: t('extHub.layerAI'),
      tone: 'wait',
      onOpen: () => goTab?.('audit'),
    },
    {
      key: 'ext3',
      title: t('extHub.ext3Title'),
      value: loopCount ?? '—',
      metric: t('extHub.ext3Metric'),
      layer: t('extHub.layerAdvisory'),
      tone: 'info',
      onOpen: () => goTab?.('coordination'),
    },
    {
      key: 'ext4',
      title: t('extHub.ext4Title'),
      value: truth.data ? (truth.data.counts?.contradictory_needs_review ?? 0) : '—',
      metric: t('extHub.ext4Metric'),
      layer: t('extHub.layerHuman'),
      tone: 'bad',
      onOpen: () => (flaggedCase && open ? open(flaggedCase.ref) : goTab?.('complaints')),
    },
    {
      key: 'ext5',
      title: t('extHub.ext5Title'),
      value: Array.isArray(followups.data) ? followups.data.length : '—',
      metric: t('extHub.ext5Metric'),
      layer: t('extHub.layerAdvisory'),
      tone: 'info',
      onOpen: () => goTab?.('followups'),
    },
    {
      key: 'ext6',
      title: t('extHub.ext6Title'),
      value: mem.data?.stats?.total_patterns ?? '—',
      metric: t('extHub.ext6Metric'),
      layer: t('extHub.layerAdvisory'),
      tone: 'teal',
      onOpen: () => goTab?.('memory'),
    },
    {
      key: 'ext7',
      title: t('extHub.ext7Title'),
      value: esc.data?.events ? esc.data.events.length : '—',
      metric: t('extHub.ext7Metric'),
      layer: t('extHub.layerHuman'),
      tone: 'wait',
      onOpen: () => goTab?.('analytics'),
    },
  ]

  return (
    <section className="card">
      <div className="section-eyebrow">HackFusion 4.0</div>
      <div className="card-title"><ShieldCheck size={18} className="ico-accent" /><h3>{t('extHub.title')}</h3></div>
      <small className="muted">{t('extHub.subtitle')}</small>
      <div className="ext-hub-grid">
        {items.map(item => (
          <div className="ext-hub-card" key={item.key}>
            <h4>{item.title}</h4>
            <div className="ext-hub-metric">{item.value}<small>{item.metric}</small></div>
            <div className="ext-hub-foot">
              <span className={`badge ${item.tone} nodot`}>{item.layer}</span>
              {goTab && <button type="button" className="btn sm" onClick={item.onOpen}>{t('extHub.open')}</button>}
            </div>
          </div>
        ))}
      </div>
    </section>
  )
}

function Analytics({ open, goTab }: { open?: (ref: string) => void; goTab?: (tab: string) => void }) {
  const { t } = useT()
  const { data, error } = useLoad('/admin/analytics')
  const truth = useLoad<any>('/admin/truth/summary')
  const esc = useLoad<any>('/admin/escalations')
  const complaints = useLoad<any[]>('/staff/complaints')
  const mem = useLoad<any>('/staff/memory/summary?days=365')
  const escAct = useAction()
  const [thresholdDraft, setThresholdDraft] = useState<string>('')
  const [confirmSaveCfg, setConfirmSaveCfg] = useState(false)
  const [cfgSaved, setCfgSaved] = useState(false)
  const [confirmAckId, setConfirmAckId] = useState<number | null>(null)
  if (!data) return <><Err code={error} /><Skeleton /></>
  const curThreshold = esc.data?.config?.repeat_reopen_threshold
  const effDraft = thresholdDraft || (curThreshold != null ? String(curThreshold) : '')
  const cList = Array.isArray(complaints.data) ? complaints.data : []
  const statusRows = Object.entries(cList.reduce<Record<string, number>>((acc, c) => {
    if (c.status) acc[c.status] = (acc[c.status] ?? 0) + 1
    return acc
  }, {})).map(([k, v]) => ({
    label: t(`s.${k}`),
    value: v,
    color: k === 'Resolved' ? '#0d9488' : k === 'In Progress' ? '#2563eb' : ['Disputed', 'Reopened'].includes(k) ? '#dc2626' : '#d97706',
  }))
  const categoryRows = Object.entries(cList.reduce<Record<string, number>>((acc, c) => {
    if (c.category) acc[c.category] = (acc[c.category] ?? 0) + 1
    return acc
  }, {})).map(([k, v]) => ({ label: t(`c.${k}`), value: v }))
  const trendRows = (mem.data?.trends ?? []).map((m: any) => ({
    label: m.month,
    total: Number(m.total) || 0,
    resolved: Number(m.resolved) || 0,
    breached: Number(m.sla_breached) || 0,
  }))
  const truthCounts = truth.data?.counts ?? {}
  const truthRows = [
    { label: t('truth.st.supported_verified'), value: Number(truthCounts.supported_verified ?? 0), color: '#0d9488' },
    { label: t('truth.st.supported_pending_verification'), value: Number(truthCounts.supported_pending_verification ?? 0), color: '#2563eb' },
    { label: t('truth.st.partially_supported'), value: Number(truthCounts.partially_supported ?? 0), color: '#d97706' },
    { label: t('truth.needsReview'), value: Number(truthCounts.contradictory_needs_review ?? 0), color: '#dc2626' },
  ]
  return (
    <>
      <JudgeDemoHub goTab={goTab} open={open} />
      <div className="admin-cmd-band">
        <Stat label={t('total')} value={data.departments.reduce((a: number, d: any) => a + (d.total || 0), 0)} icon={<ClipboardList size={18} />} tone="navy" />
        <Stat label={t('resolved')} value={data.departments.reduce((a: number, d: any) => a + (d.resolved || 0), 0)} icon={<CheckCircle2 size={18} />} tone="teal" />
        <Stat label={t('breached')} value={data.departments.reduce((a: number, d: any) => a + (d.breached || 0), 0)} icon={<AlertTriangle size={18} />} tone="red" />
        <Stat label={t('alerts')} value={data.alerts?.length ?? 0} icon={<Bell size={18} />} tone="amber" />
      </div>
      {truth.data && (
        <section className="card truth-card">
          <div className="card-title"><ShieldCheck size={18} style={{ color: 'var(--accent)' }} /><h3>{t('truth.adminTitle')}</h3></div>
          <p className="note teal" style={{ marginTop: 0 }}>{t('truth.advisory')}</p>
          <div className="grid stats five">
            <Stat label={t('truth.totalAssessed')} value={truth.data.total_assessed} icon={<FileCheck2 size={18} />} tone="navy" />
            <Stat label={t('truth.needsReview')} value={truth.data.counts?.contradictory_needs_review ?? 0} icon={<AlertTriangle size={18} />} tone="red" />
            <Stat label={t('truth.st.partially_supported')} value={truth.data.counts?.partially_supported ?? 0} icon={<Clock size={18} />} tone="amber" />
            <Stat label={t('truth.st.supported_pending_verification')} value={truth.data.counts?.supported_pending_verification ?? 0} icon={<ShieldCheck size={18} />} tone="teal" />
            <Stat label={t('truth.st.supported_verified')} value={truth.data.counts?.supported_verified ?? 0} icon={<CheckCircle2 size={18} />} tone="teal" />
            {truth.data.pending_admin_approval_flagged != null && (
              <Stat label={t('truth.pendingAdminFlagged')} value={truth.data.pending_admin_approval_flagged} icon={<AlertTriangle size={18} />} tone="amber" />
            )}
          </div>
          {truth.data.contradictory_refs?.length > 0 && (
            <div className="stack">
              {truth.data.contradictory_refs.map((x: any) => (
                <div className="truth-contra sev-high" key={x.ref}>
                  {open ? <button className="link mono" onClick={() => open(x.ref)}>{x.ref}</button> : <b className="mono">{x.ref}</b>}
                  <span>{t('truth.cycle')} {x.cycle_number} · {t(`truth.bl.${x.basis_level}`)}</span>
                </div>
              ))}
            </div>
          )}
          <Err code={truth.error} />
        </section>
      )}
      <div className="chart-grid three">
        <DonutChart title={t('chart.statusDist')} data={statusRows} />
        <DonutChart title={t('chart.categoryDist')} data={categoryRows} />
        <DonutChart title={t('chart.truthDist')} data={truthRows} />
      </div>

      <div className="chart-grid">
        <GroupedBarChart
          title={t('chart.deptDist')}
          rows={(data.departments ?? []).map((d: any) => ({
            label: t(`d.${d.department}`),
            total: Number(d.total) || 0,
            resolved: Number(d.resolved) || 0,
            breached: Number(d.breached) || 0,
          }))}
          series={[
            { key: 'total', label: t('total'), color: '#0f2d59' },
            { key: 'resolved', label: t('resolved'), color: '#0d9488' },
            { key: 'breached', label: t('breached'), color: '#dc2626' },
          ]}
        />
        <MultiLineChart
          title={t('chart.monthlyTrends')}
          rows={trendRows}
          series={[
            { key: 'total', label: t('total'), color: '#0f2d59' },
            { key: 'resolved', label: t('resolved'), color: '#0d9488' },
            { key: 'breached', label: t('breached'), color: '#dc2626' },
          ]}
        />
      </div>

      <div className="grid two">
        <section className="card">
          <div className="card-title"><AlertTriangle size={18} style={{ color: 'var(--wait-dot)' }} /><h3>{t('alerts')}</h3></div>
          {data.alerts.length > 0 ? (
            <div className="stack">
              {data.alerts.map((a: any, i: number) => (
                <div className="note warn" style={{ margin: 0 }} key={i}><b className="mono">{a.ref}</b>: {t(a.type === 'sensitive' ? 'sensitive' : a.type)}</div>
              ))}
            </div>
          ) : <EmptyState message={t('empty')} />}
        </section>

        <section className="card">
          <div className="card-title"><Clock size={18} style={{ color: 'var(--bad-dot)' }} /><h3>{t('atRisk')}</h3></div>
          {data.at_risk.length > 0 ? (
            <div className="row">{data.at_risk.map((r: string) => <span className="badge bad mono" key={r}>{r}</span>)}</div>
          ) : <EmptyState message={t('empty')} />}
        </section>
      </div>

      <div style={{ marginBottom: 16 }}>
        <GroupedBarChart
          title={t('chart.recurringHotspots')}
          rows={(data.recurrence ?? []).map((r: any) => ({
            label: `${r.area} · ${t(`c.${r.category}`)}`,
            count: Number(r.count) || 0,
          }))}
          series={[{ key: 'count', label: t('total'), color: '#0d9488' }]}
        />
      </div>

      <section className="card">
        <div className="row between" style={{ marginBottom: 10 }}>
          <div className="card-title" style={{ marginBottom: 0 }}><AlertTriangle size={18} style={{ color: 'var(--bad-dot)' }} /><h3>{t('escalationsTitle')}</h3></div>
          <button className="btn sm primary" disabled={escAct.busy} onClick={() => escAct.run(async () => { await api('POST', '/admin/escalations/run'); esc.reload() })}>{t('runEscalations')}</button>
        </div>
        {curThreshold != null && (
          <div className="card subcard" style={{ marginBottom: 12 }}>
            <div className="row" style={{ gap: 8, alignItems: 'flex-end', flexWrap: 'wrap' }}>
              <Field label={t('escPanel.configTitle')}>
                <input
                  type="number"
                  min={1}
                  max={20}
                  step={1}
                  style={{ width: 96 }}
                  value={effDraft}
                  onChange={e => { setThresholdDraft(e.target.value); setCfgSaved(false); setConfirmSaveCfg(false) }}
                />
              </Field>
              {!confirmSaveCfg ? (
                <button type="button" className="btn sm" disabled={escAct.busy || !effDraft} onClick={() => setConfirmSaveCfg(true)}>{t('escPanel.saveConfig')}</button>
              ) : (
                <div className="row" style={{ gap: 6 }}>
                  <button
                    type="button"
                    className="btn sm accent"
                    disabled={escAct.busy}
                    onClick={() => escAct.run(async () => {
                      const val = Number(effDraft)
                      await api('PUT', '/admin/escalations/config', { repeat_reopen_threshold: val })
                      setConfirmSaveCfg(false)
                      setThresholdDraft('')
                      setCfgSaved(true)
                      esc.reload()
                    })}
                  >
                    {t('escPanel.confirmSave')}
                  </button>
                  <button type="button" className="btn sm" onClick={() => setConfirmSaveCfg(false)}>{t('escPanel.cancel')}</button>
                </div>
              )}
            </div>
            {cfgSaved && <p className="ok" role="status" style={{ marginTop: 8 }}>{t('escPanel.configSaved')}</p>}
          </div>
        )}
        <Err code={escAct.error || esc.error} />
        {esc.data?.events?.length > 0 ? (
          <div className="stack">
            {esc.data.events.map((ev: any) => (
              <div className={`note ${ev.status === 'intervention_required' ? 'danger' : 'warn'}`} style={{ margin: 0 }} key={ev.id}>
                <div className="row between">
                  <span>
                    {open ? <button className="link mono" onClick={() => open(ev.ref)}>{ev.ref}</button> : <b className="mono">{ev.ref}</b>}
                    {' '}· {ev.trigger_type} · {ev.target_role}
                    {ev.status === 'intervention_required' && <> · <b>{t('interventionRequired')}</b></>}
                  </span>
                  {ev.status !== 'acknowledged' && (
                    confirmAckId === ev.id ? (
                      <span className="row" style={{ gap: 6 }}>
                        <button
                          className="btn sm accent"
                          disabled={escAct.busy}
                          onClick={() => escAct.run(async () => {
                            await api('POST', `/admin/escalations/${ev.id}/acknowledge`, { note: 'Reviewed' })
                            setConfirmAckId(null)
                            esc.reload()
                          })}
                        >
                          {t('escPanel.confirmAck')}
                        </button>
                        <button className="btn sm" onClick={() => setConfirmAckId(null)}>{t('escPanel.cancel')}</button>
                      </span>
                    ) : (
                      <button className="btn sm" onClick={() => setConfirmAckId(ev.id)}>{t('ackEscalation')}</button>
                    )
                  )}
                </div>
                {ev.reason && <small style={{ display: 'block', marginTop: 4 }}>{ev.reason}</small>}
              </div>
            ))}
          </div>
        ) : <EmptyState message={t('empty')} />}
      </section>
    </>
  )
}

function Users() {
  const { t } = useT()
  const { data, reload } = useLoad<any[]>('/admin/users')
  const [f, setF] = useState({ login_id: '', name: '', role: 'officer', department: 'Water Supply', password: '' })
  const [pw, setPw] = useState<Record<number, string>>({})
  const act = useAction()
  const patch = (id: number, body: unknown) => act.run(async () => { await api('PATCH', `/admin/users/${id}`, body); setPw({}); reload() })
  return (
    <>
      <form className="card" onSubmit={e => { e.preventDefault(); act.run(async () => { await api('POST', '/admin/users', f); setF({ ...f, login_id: '', name: '', password: '' }); reload() }) }}>
        <div className="card-title"><UserPlus size={18} style={{ color: 'var(--accent)' }} /><h3>{t('createUser')}</h3></div>
        <div className="grid three">
          {(['login_id', 'name', 'password'] as const).map(k => (
            <Field key={k} label={t(k === 'login_id' ? 'staffId' : k)}>
              <input type={k === 'password' ? 'password' : 'text'} value={f[k]} onChange={e => setF({ ...f, [k]: e.target.value })} />
            </Field>
          ))}
        </div>
        <div className="row" style={{ marginTop: 6 }}>
          <select aria-label={t('role_officer')} value={f.role} onChange={e => setF({ ...f, role: e.target.value })}>
            <option value="officer">{t('role_officer')}</option>
            <option value="verifier">{t('role_verifier')}</option>
            <option value="supervisor">{t('role_supervisor')}</option>
            <option value="senior_officer">{t('role_senior_officer')}</option>
          </select>
          <select aria-label={t('department')} value={f.department} onChange={e => setF({ ...f, department: e.target.value })}>{['Water Supply', 'Public Works', 'Sanitation', 'Electricity', 'Health', 'General Administration'].map(d => <option key={d} value={d}>{t(`d.${d}`)}</option>)}</select>
          <button className="btn primary">{t('createUser')}</button>
        </div>
      </form>
      <Err code={act.error} />
      <div className="stack">
        {data?.map(u => (
          <section className="card row between" style={{ marginBottom: 0 }} key={u.id}>
            <div className="row">
              <span className="avatar">{initials(u.name)}</span>
              <div>
                <b>{u.login_id}</b> · {u.name}
                <div className="row" style={{ gap: 4, marginTop: 2 }}>
                  <span className="badge info nodot">{t(`role_${u.role}`)}</span>
                  <span className={`badge ${u.active ? 'good' : 'bad'}`}>{t(u.active ? 'active' : 'disable')}</span>
                  {u.reset_requested && <span className="badge wait">{t('resetAsked')}</span>}
                </div>
              </div>
            </div>
            {u.role !== 'admin' && (
              <span className="row">
                <input type="password" placeholder={t('password')} aria-label={t('password')} value={pw[u.id] ?? ''} onChange={e => setPw({ ...pw, [u.id]: e.target.value })} />
                <button className="btn sm" disabled={(pw[u.id]?.length ?? 0) < 8} onClick={() => patch(u.id, { password: pw[u.id] })}>{t('resetPw')}</button>
                <button className={`btn sm ${u.active ? 'danger' : 'accent'}`} onClick={() => patch(u.id, { active: !u.active })}>{t(u.active ? 'disable' : 'enable')}</button>
              </span>
            )}
          </section>
        ))}
      </div>
    </>
  )
}

function EvidenceDispositionForm({ evidenceId, onSaved }: { evidenceId: number; onSaved: () => void }) {
  const { t } = useT()
  const [disp, setDisp] = useState<'cleared_as_benign' | 'escalated_suspicious' | 'needs_reinspection'>('cleared_as_benign')
  const [reason, setReason] = useState('')
  const act = useAction()
  return (
    <div className="ev-disp-box">
      <small className="ev-disp-label">{t('evDisp.title')}</small>
      <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
        <select aria-label={t('evDisp.title')} value={disp} onChange={e => setDisp(e.target.value as any)} style={{ width: 'auto', minHeight: 32, fontSize: 12.5 }}>
          <option value="cleared_as_benign">{t('evDisp.cleared_as_benign')}</option>
          <option value="escalated_suspicious">{t('evDisp.escalated_suspicious')}</option>
          <option value="needs_reinspection">{t('evDisp.needs_reinspection')}</option>
        </select>
        <input
          aria-label={t('evDisp.reason')}
          placeholder={t('evDisp.reason')}
          value={reason}
          onChange={e => setReason(e.target.value)}
          style={{ flex: 1, minWidth: 140, minHeight: 32, fontSize: 12.5 }}
        />
        <button
          type="button"
          className="btn sm primary"
          disabled={act.busy || reason.trim().length < 5}
          onClick={() => act.run(async () => {
            await api('POST', `/staff/evidence/${evidenceId}/disposition`, { disposition: disp, reason: reason.trim() })
            setReason('')
            onSaved()
          })}
        >
          {t('evDisp.save')}
        </button>
      </div>
      <Err code={act.error} />
    </div>
  )
}

function AdminVisibilityCard({ c, reload }: { c: any; reload: () => void }) {
  const { t } = useT()
  const [note, setNote] = useState<string>(c.public_note ?? '')
  const [photos, setPhotos] = useState<boolean>(Boolean(c.public_photos))
  const act = useAction()
  const blockedSensitive = Boolean(c.sensitive && !c.human_reviewed)
  const blockedStatus = c.status === 'Disputed' || c.verification_result === 'false_report'
  const cannotPublish = blockedSensitive || blockedStatus
  const canShowPhotos = c.status === 'Resolved' && !cannotPublish
  const setVisible = (visible: boolean) => act.run(async () => {
    await api('POST', '/admin/visibility', {
      ids: [c.id],
      visible,
      public_photos: visible && canShowPhotos ? photos : false,
      public_note: visible ? (note || null) : null,
    })
    reload()
  })
  return (
    <section className="card">
      <div className="row between" style={{ marginBottom: 8 }}>
        <div className="card-title" style={{ marginBottom: 0 }}>
          <Eye size={17} style={{ color: 'var(--accent)' }} />
          <h3>{t('visibility')}</h3>
        </div>
        <span className={`badge nodot ${c.visible ? 'teal' : 'neutral'}`}>{t(c.visible ? 'isPublic' : 'isHidden')}</span>
      </div>
      {blockedSensitive && <p className="note warn">{t('blockedHumanReview')}</p>}
      {!blockedSensitive && blockedStatus && <p className="note warn">{t('publishBlockedStatus')}</p>}
      <Field label={t('publicNote')}>
        <input value={note} disabled={cannotPublish} onChange={e => setNote(e.target.value)} />
      </Field>
      <label className="check">
        <input type="checkbox" checked={canShowPhotos && photos} disabled={!canShowPhotos} onChange={e => setPhotos(e.target.checked)} />
        <span>{t('withPhotos')}</span>
      </label>
      {!cannotPublish && c.status !== 'Resolved' && <p className="muted" style={{ fontSize: 12, marginTop: -4, marginBottom: 8 }}>{t('photosAfterResolvedHint')}</p>}
      <div className="row">
        <button className="btn accent" disabled={act.busy || cannotPublish} onClick={() => setVisible(true)}>{t('publish')}</button>
        <button className="btn" disabled={act.busy || !c.visible} onClick={() => setVisible(false)}>{t('hide')}</button>
      </div>
      <Err code={act.error} />
    </section>
  )
}

function Settings() {
  const { data } = useLoad('/admin/settings')
  const cats = useLoad<any[]>('/admin/categories')
  return (
    <>
      {data ? <SettingsForm initial={data} /> : <Skeleton />}
      {cats.data ? <CategorySlaPolicy key={JSON.stringify(cats.data.map(x => x.override_sla))} initial={cats.data} reload={cats.reload} /> : <Skeleton />}
    </>
  )
}

function CategorySlaPolicy({ initial, reload }: { initial: any[]; reload: () => void }) {
  const { t } = useT()
  const [vals, setVals] = useState<Record<string, string>>(() =>
    Object.fromEntries(initial.map(x => [x.key, x.override_sla != null ? String(x.override_sla) : ''])),
  )
  const [saved, setSaved] = useState(false)
  const [localErr, setLocalErr] = useState('')
  const act = useAction()
  const save = () => {
    setSaved(false)
    setLocalErr('')
    const overrides: Record<string, number | null> = {}
    for (const cat of initial) {
      const raw = (vals[cat.key] ?? '').trim()
      if (!raw) {
        overrides[cat.key] = null
      } else {
        const parsed = Number(raw)
        if (!Number.isInteger(parsed) || parsed < 1 || parsed > 2160) {
          setLocalErr(t('slaRangeError'))
          return
        }
        overrides[cat.key] = parsed
      }
    }
    act.run(async () => {
      await api('PUT', '/admin/categories/sla', { overrides })
      setSaved(true)
      reload()
    })
  }
  return (
    <section className="card">
      <div className="card-title"><SlidersHorizontal size={18} style={{ color: 'var(--accent)' }} /><h3>{t('categoriesSla')}</h3></div>
      <p className="note teal" style={{ marginTop: 0 }}>{t('taxonomyProtectedNote')}</p>
      <div className="table compact">
        <table>
          <thead>
            <tr>
              <th>{t('category')}</th>
              <th>{t('department')}</th>
              <th>{t('subcategory')}</th>
              <th>{t('defaultSla')}</th>
              <th>{t('overrideSla')}</th>
              <th>{t('effectiveSla')}</th>
            </tr>
          </thead>
          <tbody>
            {initial.map(cat => (
              <tr key={cat.key}>
                <td><b>{t(`c.${cat.key}`)}</b><br /><small className="mono muted">{cat.key}</small></td>
                <td>{t(`d.${cat.department}`)}</td>
                <td>
                  <div className="detail-chips">
                    {(cat.subcategories ?? []).map((sub: string) => <span className="detail-chip" key={sub}>{t(`sc.${sub}`)}</span>)}
                  </div>
                </td>
                <td className="tabular">{cat.default_sla}h</td>
                <td>
                  <input
                    type="number"
                    min={1}
                    max={2160}
                    step={1}
                    style={{ width: 96 }}
                    aria-label={`${t('overrideSla')} ${cat.key}`}
                    placeholder={String(cat.default_sla)}
                    value={vals[cat.key] ?? ''}
                    onChange={e => { setVals({ ...vals, [cat.key]: e.target.value }); setSaved(false); setLocalErr('') }}
                  />
                </td>
                <td className="tabular"><b>{cat.effective_sla}h</b></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {localErr && <p className="error">{localErr}</p>}
      <div className="row" style={{ marginTop: 14 }}>
        <button className="btn primary" disabled={act.busy} onClick={save}>{t('saveSla')}</button>
        {saved && <span className="ok" style={{ margin: 0 }}>{t('saved')}</span>}
      </div>
      <Err code={act.error} />
    </section>
  )
}

function SettingsForm({ initial }: { initial: any }) {
  const { t } = useT()
  const [s, setS] = useState({ ...initial, milestones: initial.milestones.join(', '), milestone_rewards: initial.milestone_rewards.join(', ') })
  const [saved, setSaved] = useState(false)
  const act = useAction()
  const nums = (v: string) => v.split(',').map(x => x.trim()).filter(Boolean).map(Number)
  return (
    <section className="card">
      <div className="card-title"><SettingsIcon size={18} style={{ color: 'var(--primary)' }} /><h3>{t('settings')}</h3></div>
      <div className="grid two">
        {(['milestones', 'milestone_rewards', 'monthly_amount', 'min_resolutions'] as const).map(k => (
          <Field key={k} label={t({ milestones: 'milestones', milestone_rewards: 'milestoneRewards', monthly_amount: 'monthlyAmount', min_resolutions: 'minRes' }[k])}>
            <input value={s[k]} onChange={e => { setS({ ...s, [k]: e.target.value }); setSaved(false) }} />
          </Field>
        ))}
      </div>
      <h4 style={{ marginTop: 18 }}>{t('score')}</h4>
      <div className="grid three">
        {Object.entries(s.weights as Record<string, number>).map(([k, v]) => (
          <Field key={k} label={t(k === 'reopen' ? 'reopen_w' : k)}>
            <input type="number" value={v} onChange={e => setS({ ...s, weights: { ...s.weights, [k]: +e.target.value } })} />
          </Field>
        ))}
      </div>
      <div className="row" style={{ marginTop: 14 }}>
        <button className="btn primary" onClick={() => act.run(async () => {
          await api('PUT', '/admin/settings', { ...s, milestones: nums(s.milestones), milestone_rewards: nums(s.milestone_rewards), monthly_amount: +s.monthly_amount, min_resolutions: +s.min_resolutions })
          setSaved(true)
        })}>{t('save')}</button>
        {saved && <span className="ok" style={{ margin: 0 }}>{t('saved')}</span>}
      </div>
      <Err code={act.error} />
    </section>
  )
}

function PreventiveActionsHistory({ open }: { open: (ref: string) => void }) {
  const { t, when } = useT()
  const { data, error } = useLoad<any[]>('/admin/memory/preventive-actions')
  return (
    <section className="card">
      <div className="card-title"><History size={18} className="ico-primary" /><h3>{t('prevHistory.title')}</h3></div>
      <Err code={error} />
      {!data ? <Skeleton /> : data.length === 0 ? <EmptyState message={t('prevHistory.empty')} /> : (
        <div className="stack">
          {data.map(row => (
            <div className="card subcard" style={{ marginBottom: 0 }} key={row.id}>
              <div className="row between" style={{ gap: 6, flexWrap: 'wrap' }}>
                <b>{row.locality_label} · {t(`c.${row.category}`)} / {t(`sc.${row.subcategory}`)}</b>
                <span className={`badge ${row.decision === 'approved' ? 'good' : 'warn'}`}>{t(`rootCause.dec.${row.decision}`)}</span>
              </div>
              <p style={{ margin: '6px 0 4px', fontSize: 13 }}>{row.note}</p>
              <small className="muted">
                <b>{row.decided_by}</b> · {when(row.decided_at)} · {t('prevHistory.reportCount')}: {row.report_count_at_decision}
                {Array.isArray(row.evidence_refs) && row.evidence_refs.length > 0 && (
                  <> · {row.evidence_refs.map((r: string) => <span key={r}> <button type="button" className="link mono" onClick={() => open(r)}>{r}</button></span>)}</>
                )}
              </small>
            </div>
          ))}
        </div>
      )}
    </section>
  )
}

function CivicMemory({ user, open }: { user: any; open: (ref: string) => void }) {
  const { t, when } = useT()
  const [days, setDays] = useState('90')
  const [category, setCategory] = useState('')
  const [risk, setRisk] = useState('')
  const [patId, setPatId] = useState<number | null>(null)
  const act = useAction()
  const q = new URLSearchParams({ days, ...(category ? { category } : {}), ...(risk ? { risk_level: risk } : {}) }).toString()
  const { data, error, reload } = useLoad<any>(`/staff/memory/summary?${q}`)
  const { data: meta } = useLoad('/meta')
  const pat = useLoad<any>(patId ? `/staff/memory/patterns/${patId}` : null)

  if (!data) return <><Err code={error} /><Skeleton /></>
  const tone = (lv: string) => lv === 'high' ? 'bad' : lv === 'medium' ? 'wait' : 'good'

  return (
    <>
      <p className="note teal"><BrainCircuit size={15} style={{ verticalAlign: '-3px', marginRight: 6 }} />{t('memoryDisclaimer')}</p>
      <div className="filters">
        <select aria-label={t('period')} value={days} onChange={e => { setDays(e.target.value); setPatId(null) }}>
          <option value="30">{t('days30')}</option>
          <option value="90">{t('days90')}</option>
          <option value="180">{t('days180')}</option>
          <option value="365">{t('days365')}</option>
          <option value="0">{t('all')}</option>
        </select>
        <select aria-label={t('category')} value={category} onChange={e => { setCategory(e.target.value); setPatId(null) }}>
          <option value="">{t('category')}: {t('all')}</option>
          {Object.keys(meta?.categories ?? {}).map(k => <option key={k} value={k}>{t(`c.${k}`)}</option>)}
        </select>
        <select aria-label={t('risk')} value={risk} onChange={e => { setRisk(e.target.value); setPatId(null) }}>
          <option value="">{t('risk')}: {t('all')}</option>
          <option value="high">{t('high')}</option>
          <option value="medium">{t('medium')}</option>
          <option value="low">{t('low')}</option>
        </select>
        {user.role === 'admin' && (
          <button className="btn" disabled={act.busy} onClick={() => act.run(async () => { await api('POST', '/admin/memory/rebuild'); setPatId(null); reload() })}>
            <RefreshCw size={15} /> {t('rebuildMemory')}
          </button>
        )}
      </div>
      <Err code={error || act.error} />

      <div className="grid stats six">
        <Stat label={t('trackedPatterns')} value={data.stats.total_patterns} icon={<BrainCircuit size={18} />} tone="navy" />
        <Stat label={t('recurringLocations')} value={data.stats.recurring_locations} icon={<MapPin size={18} />} tone="teal" />
        <Stat label={t('recurredAfterClosure')} value={data.stats.recurred_after_resolution} icon={<TrendingUp size={18} />} tone="amber" />
        <Stat label={t('reopenedPatterns')} value={data.stats.reopened_patterns} icon={<RefreshCw size={18} />} tone="red" />
        <Stat label={t('highRiskPatterns')} value={data.stats.high_risk_patterns} icon={<AlertTriangle size={18} />} tone="red" />
        <Stat label={t('breached')} value={data.stats.total_sla_breaches} icon={<Clock size={18} />} tone="amber" />
      </div>

      <section className="card">
        <div className="card-title"><MapPin size={18} style={{ color: 'var(--accent)' }} /><h3>{t('recurringLocations')}</h3></div>
        {data.recurring_locations?.length ? (
          <div className="table compact">
            <table>
              <thead><tr><th>{t('area')}</th><th>{t('category')}</th><th>{t('total')}</th><th>{t('postResRecurrence')}</th><th>{t('reopened')}</th><th>{t('breached')}</th><th>{t('avgQuality')}</th><th>{t('avgFeedback')}</th><th>{t('risk')}</th><th /></tr></thead>
              <tbody>
                {data.recurring_locations.map((p: any) => (
                  <tr key={p.id}>
                    <td><b>{[p.area, p.street, p.landmark, p.ward].filter(Boolean).join(', ') || p.location_key}</b></td>
                    <td>{t(`c.${p.category}`)} / {t(`sc.${p.subcategory}`)}</td>
                    <td className="tabular">{p.complaint_count}</td>
                    <td className="tabular">{p.recurred_after_resolution_count}</td>
                    <td className="tabular">{p.reopen_count}</td>
                    <td className="tabular">{p.sla_breach_count}</td>
                    <td className="tabular">{p.avg_quality ?? '—'}</td>
                    <td className="tabular">{p.avg_feedback ?? '—'}</td>
                    <td><span className={`badge ${tone(p.risk_level)}`}>{t(p.risk_level)} ({Math.round(p.risk_score * 100)}%)</span><br /><small>{t('confidenceLabel')}: {Math.round(p.confidence * 100)}%</small></td>
                    <td><button className={`btn sm ${patId === p.id ? 'primary' : ''}`} onClick={() => setPatId(patId === p.id ? null : p.id)}>{t('viewEvidence')}</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <EmptyState message={t('empty')} />}
      </section>

      {patId && (
        <section className="card">
          <div className="row between" style={{ marginBottom: 10 }}>
            <h3 style={{ margin: 0 }}>{t('viewEvidence')}</h3>
            <button className="icon-btn" onClick={() => setPatId(null)} aria-label="close"><X size={15} /></button>
          </div>
          {pat.loading && <Skeleton />}
          <Err code={pat.error} />
          {pat.data?.history && (
            <>
              {pat.data.truncated && <p className="note warn">{t('truncatedEvidence')} ({pat.data.history.length} / {pat.data.total_evidence_count})</p>}
              <div className="table">
                <table>
                  <thead><tr><th>{t('complaintId')}</th><th>{t('title')}</th><th>{t('status')}</th><th>{t('quality')}</th><th>{t('feedback')}</th></tr></thead>
                  <tbody>
                    {pat.data.history.map((h: any) => (
                      <tr key={h.ref}>
                        <td className="mono" style={{ whiteSpace: 'nowrap' }}><button className="link" onClick={() => open(h.ref)}>{h.ref}</button></td>
                        <td>{h.title}</td>
                        <td><Badge status={h.status} />{h.relation_type && <span className="badge teal nodot">{t(`rel.${h.relation_type}`)}</span>}{h.reopen_count > 0 && h.relation_type !== 'reopened' && <span className="badge bad nodot">{t('rel.reopened')} ({h.reopen_count})</span>}<br /><small>{when(h.created_at)}</small></td>
                        <td className="tabular">{h.quality ?? '—'}</td>
                        <td className="tabular">{h.feedback_rating ?? (h.feedback_lost_on_reopen ? t('feedbackLostReopen') : '—')}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </section>
      )}

      <div className="chart-grid">
        <GroupedBarChart
          title={t('chart.topCategories')}
          rows={(data.top_categories ?? []).map((c: any) => ({ label: t(`c.${c.category}`), count: Number(c.count) || 0 }))}
          series={[{ key: 'count', label: t('total'), color: '#0f2d59' }]}
        />
        <MultiLineChart
          title={t('recurrenceTrends')}
          rows={(data.trends ?? []).map((m: any) => ({
            label: m.month,
            total: Number(m.total) || 0,
            resolved: Number(m.resolved) || 0,
            recurred: Number(m.recurred) || 0,
            reopened: Number(m.reopened ?? 0) || 0,
            breached: Number(m.sla_breached) || 0,
          }))}
          series={[
            { key: 'total', label: t('total'), color: '#0f2d59' },
            { key: 'resolved', label: t('resolved'), color: '#0d9488' },
            { key: 'recurred', label: t('postResRecurrence'), color: '#d97706' },
            { key: 'breached', label: t('breached'), color: '#dc2626' },
          ]}
        />
      </div>

      <Suspense fallback={<Skeleton />}>
        <HotspotPanel
          endpoint="/staff/memory/hotspots"
          rootCauseEndpoint="/staff/memory/root-causes"
          openRef={open}
          canDecide={user.role === 'admin'}
        />
      </Suspense>

      {user.role === 'admin' && <PreventiveActionsHistory open={open} />}

      <section className="card">
        <div className="card-title"><TrendingUp size={18} style={{ color: 'var(--accent)' }} /><h3>{t('recurrenceTrends')}</h3></div>
        {data.trends?.length ? (
          <div className="table compact">
            <table>
              <thead><tr><th>{t('month')}</th><th>{t('total')}</th><th>{t('resolved')}</th><th>{t('postResRecurrence')}</th><th>{t('reopened')}</th><th>{t('breached')}</th></tr></thead>
              <tbody>
                {data.trends.map((m: any) => (
                  <tr key={m.month}><td className="mono">{m.month}</td><td className="tabular">{m.total}</td><td className="tabular">{m.resolved}</td><td className="tabular">{m.recurred}</td><td className="tabular">{m.reopened ?? 0}</td><td className="tabular">{m.sla_breached}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <EmptyState message={t('empty')} />}
      </section>

      <section className="card">
        <div className="card-title"><ShieldCheck size={18} style={{ color: 'var(--accent)' }} /><h3>{t('preventiveRecommendations')}</h3></div>
        {data.recommendations?.length ? (
          <div className="stack">
            {data.recommendations.map((rec: any) => (
              <div className="card subcard rec-card" style={{ marginBottom: 0 }} key={rec.pattern_id}>
                <div className="row between" style={{ marginBottom: 6 }}>
                  <b>{[rec.area, rec.street, rec.landmark, rec.ward].filter(Boolean).join(', ') || rec.location_key}</b>
                  <span className={`badge ${tone(rec.risk_level)}`}>{t(rec.risk_level)} ({Math.round(rec.risk_score * 100)}%)</span>
                </div>
                <p style={{ marginBottom: 8 }}>{t(`rec.${rec.action_key}`)}</p>
                <small className="muted">
                  {t('evidenceCount')}: {rec.evidence_count} · {t('confidenceLabel')}: {Math.round(rec.confidence * 100)}% · {(rec.evidence_refs ?? []).map((r: string) => <span key={r}> <button className="link mono" onClick={() => open(r)}>{r}</button></span>)}{rec.truncated && <> · ({t('truncatedEvidence')})</>}
                </small>
              </div>
            ))}
          </div>
        ) : <EmptyState message={t('empty')} />}
      </section>
    </>
  )
}

function AuditLog() {
  const { t, when } = useT()
  const { data } = useLoad<any[]>('/admin/audit')
  if (!data) return <Skeleton />
  if (!data.length) return <EmptyState message={t('empty')} />
  return (
    <div className="table compact audit-table">
      <table>
        <thead><tr><th>{t('auditTime')}</th><th>{t('auditActor')}</th><th>{t('auditAction')}</th><th>{t('auditTarget')}</th><th>{t('auditDetails')}</th></tr></thead>
        <tbody>
          {data.map((a, i) => (
            <tr key={i}>
              <td className="mono">{when(a.at)}</td>
              <td><b>{a.actor}</b></td>
              <td><span className="badge info nodot">{a.action}</span></td>
              <td className="mono" style={{ whiteSpace: 'nowrap' }}>{a.target || '—'}</td>
              <td>
                <div className="detail-chips">
                  {a.detail && typeof a.detail === 'object'
                    ? Object.entries(a.detail).map(([k, v]) => <span className="detail-chip" key={k}>{k}: {String(v)}</span>)
                    : a.detail ? <span className="detail-chip">{String(a.detail)}</span> : '—'}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Account({ user }: { user: any }) {
  const { t } = useT()
  const [oldPw, setOldPw] = useState('')
  const [newPw, setNewPw] = useState('')
  const [confirmPw, setConfirmPw] = useState('')
  const [localErr, setLocalErr] = useState('')
  const [done, setDone] = useState(false)
  const { run, error, busy } = useAction()

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    setDone(false)
    setLocalErr('')
    if (newPw.length < 8) {
      setLocalErr(t('pwMinLen'))
      return
    }
    if (newPw !== confirmPw) {
      setLocalErr(t('pwMismatch'))
      return
    }
    run(async () => {
      const r = await api('POST', '/auth/password', { old: oldPw, new: newPw })
      if (r?.token) setToken(r.token)
      setOldPw('')
      setNewPw('')
      setConfirmPw('')
      setDone(true)
    })
  }

  return (
    <div className="detail-grid">
      <section className="card">
        <div className="card-title"><UsersIcon size={17} style={{ color: 'var(--primary)' }} /><h3>{t('account')}</h3></div>
        <dl>
          <dt>{t('staffId')}</dt><dd className="mono">{user.login_id}</dd>
          <dt>{t('name')}</dt><dd>{user.name}</dd>
          <dt>{t('role')}</dt><dd><span className="badge teal nodot">{t(`role_${user.role}`)}</span></dd>
          {user.department && <><dt>{t('department')}</dt><dd>{t(`d.${user.department}`)}</dd></>}
        </dl>
      </section>

      <section className="card">
        <div className="card-title"><KeyRound size={17} style={{ color: 'var(--accent)' }} /><h3>{t('changePassword')}</h3></div>
        <p className="note teal" style={{ marginTop: 0 }}>{t('pwHint')}</p>
        <form onSubmit={submit}>
          <Field label={t('currentPassword')}>
            <input type="password" value={oldPw} onChange={e => { setOldPw(e.target.value); setDone(false) }} autoComplete="current-password" required />
          </Field>
          <Field label={t('newPassword')}>
            <input type="password" value={newPw} onChange={e => { setNewPw(e.target.value); setDone(false); setLocalErr('') }} autoComplete="new-password" minLength={8} required />
          </Field>
          <Field label={t('confirmPassword')}>
            <input type="password" value={confirmPw} onChange={e => { setConfirmPw(e.target.value); setDone(false); setLocalErr('') }} autoComplete="new-password" minLength={8} required />
          </Field>
          {localErr && <p className="error">{localErr}</p>}
          {done && <p className="ok">{t('pwChanged')}</p>}
          <Err code={error} />
          <div className="row" style={{ marginTop: 12 }}>
            <button type="submit" className="btn primary" disabled={busy || !oldPw || !newPw || !confirmPw}>{t('changePassword')}</button>
          </div>
        </form>
      </section>
    </div>
  )
}

function EscalationOversight({ open }: { open: (ref: string) => void }) {
  const { t, when } = useT()
  const esc = useLoad<any>('/staff/escalations')
  const sched = useLoad<any>('/admin/escalations/scheduler')
  const act = useAction()

  return (
    <div className="stack">
      <section className="card">
        <div className="row between" style={{ flexWrap: 'wrap', gap: 8 }}>
          <div className="card-title" style={{ marginBottom: 0 }}>
            <AlertTriangle size={17} style={{ color: 'var(--warn, #d97706)' }} />
            <h3>{t('escalations')}</h3>
          </div>
          {sched.data && (
            <span className={`badge ${sched.data.state === 'ok' ? 'good' : sched.data.state === 'degraded' ? 'bad' : 'neutral'}`}>
              {t('scheduler.label')}: {t(`scheduler.${sched.data.state}`)}
            </span>
          )}
        </div>
        {sched.data && (
          <p className="muted" style={{ marginTop: 6, fontSize: 13 }}>
            {t('scheduler.interval')}: {sched.data.interval_seconds}s
            {sched.data.last_success_at && ` · ${t('scheduler.lastSuccess')}: ${when(sched.data.last_success_at)}`}
            {sched.data.consecutive_failures > 0 && ` · ${t('scheduler.failures')}: ${sched.data.consecutive_failures}`}
          </p>
        )}
        <Err code={esc.error || act.error} />
        {!esc.data ? (
          <Skeleton />
        ) : (esc.data.events || []).length === 0 ? (
          <EmptyState message={t('empty')} />
        ) : (
          <div className="table compact">
            <table>
              <thead>
                <tr>
                  <th>{t('ref')}</th>
                  <th>{t('escTrigger')}</th>
                  <th>{t('escTargetRole')}</th>
                  <th>{t('status')}</th>
                  <th>{t('reason')}</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {esc.data.events.map((ev: any) => (
                  <tr key={ev.id}>
                    <td><button type="button" className="link mono" onClick={() => open(ev.ref)}>{ev.ref}</button></td>
                    <td>{ev.trigger_type} (C{ev.cycle_number})</td>
                    <td><span className="badge teal nodot">{t(`role_${ev.target_role}`)}</span></td>
                    <td><span className={`badge ${ev.status === 'acknowledged' ? 'good' : ev.status === 'intervention_required' ? 'bad' : 'wait'}`}>{ev.status}</span></td>
                    <td style={{ maxWidth: 280 }}><small>{ev.reason}</small></td>
                    <td>
                      {ev.status !== 'acknowledged' && (
                        <button
                          type="button"
                          className="btn sm primary"
                          disabled={act.busy}
                          onClick={() => act.run(async () => {
                            await api('POST', `/staff/escalations/${ev.id}/acknowledge`, { note: 'Reviewed' })
                            esc.reload()
                          })}
                        >
                          {t('acknowledge')}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
