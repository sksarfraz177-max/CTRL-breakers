import { useCallback, useEffect, useState } from 'react'
import { ChevronDown, ChevronUp, Eye, EyeOff, KeyRound, LogOut, RefreshCw, ShieldCheck, UserCheck, UserPlus } from 'lucide-react'
import { ApiError } from './api'
import { useT } from './i18n'
import { Badge, EmptyState, Err, Field, Skeleton } from './ui'

const BASE = (import.meta.env.VITE_API_URL || '') + '/api'
const TOKEN_KEY = 'citizen_token'
const LOGIN_ID_RE = /^[a-z0-9][a-z0-9._-]{3,39}$/
const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

interface CitizenProfile {
  citizen_code: string
  login_id?: string | null
  phone_masked: string
  display_name?: string | null
  email?: string | null
  address?: string | null
  has_password?: boolean
  created_at?: string | null
  complaint_count?: number
}

interface PrioritySummary {
  level: string
  reasons?: string[]
  redacted?: boolean
}

interface CommonGrievanceSummary {
  group_code?: string
  group_status?: string
  member_status?: string
  confirmed_report_count?: number
  work_item?: {
    work_item_code?: string
    work_item_status?: string
    member_status?: string
    linked_count?: number
    resolution_summary?: string
  } | null
}

interface CitizenComplaintRow {
  ref: string
  title: string
  category?: string
  subcategory?: string
  department?: string
  area?: string
  status: string
  created_at?: string | null
  resolved_at?: string | null
  priority_summary?: PrioritySummary | null
  common_grievance?: CommonGrievanceSummary | null
}

interface CitizenComplaintDetail extends CitizenComplaintRow {
  description: string
  history?: { status: string; at: string }[]
  feedback?: number | null
  feedback_detail?: { rating: number; comment: string; at?: string | null } | null
  reopen_history?: { text: string; at?: string | null }[]
  clarification_requested?: boolean
  followups?: { trigger_type: string; message_text: string; delivery_status: string; approved_at?: string | null }[]
  clarification_replies?: { text: string; at?: string | null }[]
}

function readToken(): string {
  try {
    return sessionStorage.getItem(TOKEN_KEY) || ''
  } catch {
    return ''
  }
}

function saveToken(value: string) {
  try {
    if (value) sessionStorage.setItem(TOKEN_KEY, value)
    else sessionStorage.removeItem(TOKEN_KEY)
  } catch {
    /* ignore storage errors in restricted contexts */
  }
}

function isStrongPassword(pw: string): boolean {
  return (
    pw.length >= 8
    && pw.length <= 128
    && /[A-Z]/.test(pw)
    && /[a-z]/.test(pw)
    && /\d/.test(pw)
    && /[^A-Za-z0-9]/.test(pw)
  )
}

async function citizenApi<T = unknown>(
  method: string,
  path: string,
  token: string,
  body?: unknown,
): Promise<T> {
  const res = await fetch(BASE + path, {
    method,
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  }).catch(() => {
    throw new Error('failed')
  })
  if (!res.ok) {
    const detail = (await res.json().catch(() => ({}))).detail
    if (typeof detail === 'string') {
      throw new ApiError(detail, res.status, detail)
    }
    throw new ApiError(res.status === 422 ? 'invalid' : 'failed', res.status, detail)
  }
  return res.json() as Promise<T>
}

function formatDate(val?: string | null): string {
  if (!val) return '—'
  const d = new Date(val.endsWith('Z') ? val : `${val}Z`)
  if (Number.isNaN(d.getTime())) return val.slice(0, 10)
  return d.toLocaleDateString()
}

type AuthView = 'login' | 'register' | 'register_otp' | 'forgot' | 'forgot_reset' | 'otp_legacy'

function PasswordField({
  label,
  value,
  onChange,
  show,
  onToggle,
  placeholder,
  disabled,
  autoComplete,
}: {
  label: string
  value: string
  onChange: (v: string) => void
  show: boolean
  onToggle: () => void
  placeholder?: string
  disabled?: boolean
  autoComplete?: string
}) {
  const { t } = useT()
  return (
    <Field label={label}>
      <div className="row" style={{ gap: 6, alignItems: 'center' }}>
        <input
          type={show ? 'text' : 'password'}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={placeholder}
          disabled={disabled}
          autoComplete={autoComplete}
          style={{ flex: 1 }}
        />
        <button
          type="button"
          className="icon-btn"
          onClick={onToggle}
          aria-label={show ? t('ca.hidePassword') : t('ca.showPassword')}
          title={show ? t('ca.hidePassword') : t('ca.showPassword')}
        >
          {show ? <EyeOff size={16} /> : <Eye size={16} />}
        </button>
      </div>
    </Field>
  )
}

export function CitizenAuth({ onFileComplaint, initialView }: { onFileComplaint?: () => void; initialView?: AuthView }) {
  const { t } = useT()
  const [token, setCitizenToken] = useState<string>(() => readToken())
  const [profile, setProfile] = useState<CitizenProfile | null>(null)
  const [complaints, setComplaints] = useState<CitizenComplaintRow[]>([])
  const [loadingDash, setLoadingDash] = useState(false)
  const [expandedRef, setExpandedRef] = useState<string>('')
  const [detailMap, setDetailMap] = useState<Record<string, CitizenComplaintDetail>>({})
  const [fbRating, setFbRating] = useState<Record<string, number>>({})
  const [fbComment, setFbComment] = useState<Record<string, string>>({})
  const [reopenReason, setReopenReason] = useState<Record<string, string>>({})
  const [clarifyText, setClarifyText] = useState<Record<string, string>>({})
  const [actionBusyRef, setActionBusyRef] = useState('')
  const [actionMsg, setActionMsg] = useState<Record<string, { ok?: string; err?: string }>>({})

  const [view, setView] = useState<AuthView>(initialView || 'login')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [cooldown, setCooldown] = useState(0)
  const [devCode, setDevCode] = useState('')

  // Login ID + password state
  const [loginId, setLoginId] = useState('')
  const [loginPassword, setLoginPassword] = useState('')
  const [showLoginPw, setShowLoginPw] = useState(false)

  // Registration state
  const [fullName, setFullName] = useState('')
  const [regPhone, setRegPhone] = useState('')
  const [regEmail, setRegEmail] = useState('')
  const [regAddress, setRegAddress] = useState('')
  const [regLoginId, setRegLoginId] = useState('')
  const [regPassword, setRegPassword] = useState('')
  const [regConfirm, setRegConfirm] = useState('')
  const [showRegPw, setShowRegPw] = useState(false)
  const [idCheckStatus, setIdCheckStatus] = useState<'idle' | 'available' | 'taken'>('idle')
  const [regOtpCode, setRegOtpCode] = useState('')

  // Forgot password state
  const [forgotId, setForgotId] = useState('')
  const [forgotCode, setForgotCode] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [newConfirm, setNewConfirm] = useState('')
  const [showNewPw, setShowNewPw] = useState(false)

  // Legacy OTP-only login state
  const [legacyPhone, setLegacyPhone] = useState('')
  const [legacyCode, setLegacyCode] = useState('')
  const [legacyOtpSent, setLegacyOtpSent] = useState(false)

  useEffect(() => {
    if (cooldown <= 0) return
    const timer = window.setTimeout(() => setCooldown((c) => Math.max(0, c - 1)), 1000)
    return () => window.clearTimeout(timer)
  }, [cooldown])

  const loadDashboard = useCallback(async (activeToken: string) => {
    setLoadingDash(true)
    setError('')
    try {
      const [me, list] = await Promise.all([
        citizenApi<CitizenProfile>('GET', '/citizen/me', activeToken),
        citizenApi<CitizenComplaintRow[]>('GET', '/citizen/complaints', activeToken),
      ])
      setProfile(me)
      setComplaints(list)
      setDetailMap({})
      if (expandedRef) {
        try {
          const freshDet = await citizenApi<CitizenComplaintDetail>(
            'GET',
            `/citizen/complaints/${encodeURIComponent(expandedRef)}`,
            activeToken,
          )
          setDetailMap({ [expandedRef]: freshDet })
        } catch {
          // Expanded item will lazy-load on reopen if transient fetch fails.
        }
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        saveToken('')
        setCitizenToken('')
        setProfile(null)
        setComplaints([])
        setDetailMap({})
        setExpandedRef('')
      } else {
        setError(e instanceof Error ? e.message : 'failed')
      }
    } finally {
      setLoadingDash(false)
    }
  }, [expandedRef])

  useEffect(() => {
    if (!token) return
    let active = true
    Promise.all([
      citizenApi<CitizenProfile>('GET', '/citizen/me', token),
      citizenApi<CitizenComplaintRow[]>('GET', '/citizen/complaints', token),
    ])
      .then(([me, list]) => {
        if (!active) return
        setProfile(me)
        setComplaints(list)
        setError('')
      })
      .catch((e) => {
        if (!active) return
        if (e instanceof ApiError && e.status === 401) {
          saveToken('')
          setCitizenToken('')
          setProfile(null)
          setComplaints([])
        } else {
          setError(e instanceof Error ? e.message : 'failed')
        }
      })
    return () => { active = false }
  }, [token])

  const switchView = (next: AuthView) => {
    setView(next)
    setError('')
    setNotice('')
    setDevCode('')
  }

  const handlePasswordLogin = async () => {
    setError('')
    setNotice('')
    setBusy(true)
    try {
      const res = await citizenApi<{ token: string; citizen: CitizenProfile }>(
        'POST',
        '/citizen/auth/login',
        '',
        { login_id: loginId.trim(), password: loginPassword },
      )
      saveToken(res.token)
      setCitizenToken(res.token)
      setProfile(res.citizen)
      setLoginPassword('')
      setNotice(t('ca.signedIn'))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed')
    } finally {
      setBusy(false)
    }
  }

  const handleCheckLoginId = async () => {
    const norm = regLoginId.trim().toLowerCase()
    if (!LOGIN_ID_RE.test(norm)) {
      setError('invalid_login_id')
      setIdCheckStatus('idle')
      return
    }
    setError('')
    try {
      const res = await citizenApi<{ available: boolean; login_id: string }>(
        'GET',
        `/citizen/auth/check-login-id?login_id=${encodeURIComponent(norm)}`,
        '',
      )
      setIdCheckStatus(res.available ? 'available' : 'taken')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed')
    }
  }

  const validateRegFields = (): boolean => {
    const normLogin = regLoginId.trim().toLowerCase()
    if (fullName.trim().length < 2) { setError('invalid'); return false }
    if (regPhone.length !== 10) { setError('invalid'); return false }
    if (regEmail.trim() && !EMAIL_RE.test(regEmail.trim())) { setError('invalid_email'); return false }
    if (regAddress.trim().length < 3) { setError('invalid'); return false }
    if (!LOGIN_ID_RE.test(normLogin)) { setError('invalid_login_id'); return false }
    if (regPassword !== regConfirm) { setError('password_mismatch'); return false }
    if (!isStrongPassword(regPassword)) { setError('weak_password'); return false }
    return true
  }

  const handleRegisterSendOtp = async () => {
    setError('')
    setNotice('')
    if (!validateRegFields()) return
    setBusy(true)
    try {
      const res = await citizenApi<{ sent: boolean; resend_after?: number; dev_code?: string }>(
        'POST',
        '/citizen/auth/register/otp',
        '',
        {
          full_name: fullName.trim(),
          phone: regPhone.trim(),
          email: regEmail.trim() || null,
          address: regAddress.trim(),
          login_id: regLoginId.trim().toLowerCase(),
          password: regPassword,
          confirm_password: regConfirm,
        },
      )
      setView('register_otp')
      setCooldown(res.resend_after ?? 30)
      setDevCode(res.dev_code ?? '')
      setNotice(t('ca.otpSent'))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed')
    } finally {
      setBusy(false)
    }
  }

  const handleRegisterComplete = async () => {
    setError('')
    setNotice('')
    setBusy(true)
    try {
      const normLogin = regLoginId.trim().toLowerCase()
      await citizenApi<{ registered: boolean; citizen: CitizenProfile }>(
        'POST',
        '/citizen/auth/register/complete',
        '',
        {
          full_name: fullName.trim(),
          phone: regPhone.trim(),
          email: regEmail.trim() || null,
          address: regAddress.trim(),
          login_id: normLogin,
          password: regPassword,
          confirm_password: regConfirm,
          code: regOtpCode.trim(),
        },
      )
      setLoginId(normLogin)
      setLoginPassword('')
      setRegPassword('')
      setRegConfirm('')
      setRegOtpCode('')
      setDevCode('')
      setCooldown(0)
      setIdCheckStatus('idle')
      setView('login')
      setNotice(t('ca.registrationSuccess'))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed')
    } finally {
      setBusy(false)
    }
  }

  const handleForgotSendOtp = async () => {
    setError('')
    setNotice('')
    if (forgotId.trim().length < 4) { setError('invalid'); return }
    setBusy(true)
    try {
      const res = await citizenApi<{ sent: boolean; resend_after?: number; dev_code?: string }>(
        'POST',
        '/citizen/auth/forgot/otp',
        '',
        { identifier: forgotId.trim() },
      )
      setView('forgot_reset')
      setCooldown(res.resend_after ?? 30)
      setDevCode(res.dev_code ?? '')
      setNotice(t('ca.forgotOtpSent'))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed')
    } finally {
      setBusy(false)
    }
  }

  const handleForgotReset = async () => {
    setError('')
    setNotice('')
    if (newPassword !== newConfirm) { setError('password_mismatch'); return }
    if (!isStrongPassword(newPassword)) { setError('weak_password'); return }
    setBusy(true)
    try {
      await citizenApi<{ ok: boolean }>('POST', '/citizen/auth/forgot/reset', '', {
        identifier: forgotId.trim(),
        code: forgotCode.trim(),
        new_password: newPassword,
        confirm_password: newConfirm,
      })
      setForgotCode('')
      setNewPassword('')
      setNewConfirm('')
      setDevCode('')
      setCooldown(0)
      setView('login')
      setNotice(t('ca.passwordResetDone'))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed')
    } finally {
      setBusy(false)
    }
  }

  const handleLegacySendOtp = async () => {
    setError('')
    setNotice('')
    setBusy(true)
    try {
      const res = await citizenApi<{ sent: boolean; resend_after?: number; dev_code?: string }>(
        'POST',
        '/citizen/auth/otp/send',
        '',
        { phone: legacyPhone.trim() },
      )
      setLegacyOtpSent(true)
      setCooldown(res.resend_after ?? 30)
      setDevCode(res.dev_code ?? '')
      setNotice(t('ca.otpSent'))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed')
    } finally {
      setBusy(false)
    }
  }

  const handleLegacyVerifyOtp = async () => {
    setError('')
    setNotice('')
    setBusy(true)
    try {
      const res = await citizenApi<{ token: string; citizen: CitizenProfile }>(
        'POST',
        '/citizen/auth/otp/verify',
        '',
        { phone: legacyPhone.trim(), code: legacyCode.trim() },
      )
      saveToken(res.token)
      setCitizenToken(res.token)
      setProfile(res.citizen)
      setLegacyOtpSent(false)
      setLegacyCode('')
      setDevCode('')
      setNotice(t('ca.signedIn'))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed')
    } finally {
      setBusy(false)
    }
  }

  const handleLogout = async () => {
    setBusy(true)
    setError('')
    try {
      if (token) await citizenApi('POST', '/citizen/auth/logout', token)
    } catch {
      /* clear local session even if server already invalidated it */
    } finally {
      saveToken('')
      setCitizenToken('')
      setProfile(null)
      setComplaints([])
      setDetailMap({})
      setExpandedRef('')
      setView('login')
      setNotice(t('ca.loggedOut'))
      setBusy(false)
    }
  }

  const toggleDetail = async (compRef: string) => {
    if (expandedRef === compRef) {
      setExpandedRef('')
      return
    }
    setExpandedRef(compRef)
    if (!detailMap[compRef] && token) {
      try {
        const det = await citizenApi<CitizenComplaintDetail>(
          'GET',
          `/citizen/complaints/${encodeURIComponent(compRef)}`,
          token,
        )
        setDetailMap((prev) => ({ ...prev, [compRef]: det }))
      } catch (e) {
        setError(e instanceof Error ? e.message : 'failed')
      }
    }
  }

  const refreshOne = async (compRef: string) => {
    if (!token) return
    const [list, det] = await Promise.all([
      citizenApi<CitizenComplaintRow[]>('GET', '/citizen/complaints', token),
      citizenApi<CitizenComplaintDetail>('GET', `/citizen/complaints/${encodeURIComponent(compRef)}`, token),
    ])
    setComplaints(list)
    setDetailMap((prev) => ({ ...prev, [compRef]: det }))
  }

  const submitFeedback = async (compRef: string) => {
    if (!token || actionBusyRef) return
    setActionBusyRef(compRef)
    setActionMsg((prev) => ({ ...prev, [compRef]: {} }))
    try {
      await citizenApi('POST', `/citizen/complaints/${encodeURIComponent(compRef)}/feedback`, token, {
        rating: fbRating[compRef] ?? 5,
        comment: (fbComment[compRef] || '').trim(),
      })
      await refreshOne(compRef)
      setFbComment((prev) => ({ ...prev, [compRef]: '' }))
      setActionMsg((prev) => ({ ...prev, [compRef]: { ok: t('ca.feedbackSaved') } }))
    } catch (e) {
      setActionMsg((prev) => ({ ...prev, [compRef]: { err: e instanceof Error ? e.message : 'failed' } }))
    } finally {
      setActionBusyRef('')
    }
  }

  const submitReopen = async (compRef: string) => {
    if (!token || actionBusyRef) return
    const reason = (reopenReason[compRef] || '').trim()
    if (reason.length < 5) {
      setActionMsg((prev) => ({ ...prev, [compRef]: { err: 'invalid' } }))
      return
    }
    setActionBusyRef(compRef)
    setActionMsg((prev) => ({ ...prev, [compRef]: {} }))
    try {
      await citizenApi('POST', `/citizen/complaints/${encodeURIComponent(compRef)}/reopen`, token, { reason })
      await refreshOne(compRef)
      setReopenReason((prev) => ({ ...prev, [compRef]: '' }))
      setActionMsg((prev) => ({ ...prev, [compRef]: { ok: t('ca.reopenSaved') } }))
    } catch (e) {
      setActionMsg((prev) => ({ ...prev, [compRef]: { err: e instanceof Error ? e.message : 'failed' } }))
    } finally {
      setActionBusyRef('')
    }
  }

  const submitClarify = async (compRef: string) => {
    if (!token || actionBusyRef) return
    const text = (clarifyText[compRef] || '').trim()
    if (text.length < 5) {
      setActionMsg((prev) => ({ ...prev, [compRef]: { err: 'invalid' } }))
      return
    }
    setActionBusyRef(compRef)
    setActionMsg((prev) => ({ ...prev, [compRef]: {} }))
    try {
      await citizenApi('POST', `/citizen/complaints/${encodeURIComponent(compRef)}/clarify`, token, { text })
      await refreshOne(compRef)
      setClarifyText((prev) => ({ ...prev, [compRef]: '' }))
      setActionMsg((prev) => ({ ...prev, [compRef]: { ok: t('clarify.saved') } }))
    } catch (e) {
      setActionMsg((prev) => ({ ...prev, [compRef]: { err: e instanceof Error ? e.message : 'failed' } }))
    } finally {
      setActionBusyRef('')
    }
  }

  // ---------------- Authenticated Citizen Dashboard ----------------
  if (token && (profile || loadingDash)) {
    return (
      <main className="page">
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="row between" style={{ flexWrap: 'wrap', gap: 12 }}>
            <div>
              <h2 style={{ display: 'flex', alignItems: 'center', gap: 8, margin: 0 }}>
                <UserCheck size={20} /> {t('ca.dashboardTitle')}
              </h2>
              {profile && (
                <p className="muted" style={{ margin: '6px 0 0' }}>
                  <b>{t('ca.accountId')}:</b> {profile.citizen_code}
                  {profile.login_id ? <> · <b>{t('ca.loginId')}:</b> {profile.login_id}</> : null}
                  {' · '}<b>{t('ca.phone')}:</b> {profile.phone_masked}
                  {profile.display_name ? ` · ${profile.display_name}` : ''}
                </p>
              )}
            </div>
            <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
              <button className="btn sm" type="button" onClick={() => void loadDashboard(token)} disabled={loadingDash}>
                <RefreshCw size={14} /> {t('ca.refresh')}
              </button>
              {onFileComplaint && (
                <button className="btn sm primary" type="button" onClick={onFileComplaint}>
                  {t('register')}
                </button>
              )}
              <button className="btn sm" type="button" onClick={() => void handleLogout()} disabled={busy}>
                <LogOut size={14} /> {t('ca.logout')}
              </button>
            </div>
          </div>
          {notice && <p className="muted" style={{ marginTop: 8 }}>{notice}</p>}
          <Err code={error} />
        </div>

        <section className="card">
          <h3 style={{ marginTop: 0 }}>{t('ca.myComplaints')}</h3>
          {loadingDash && complaints.length === 0 ? (
            <Skeleton />
          ) : complaints.length === 0 ? (
            <EmptyState message={t('ca.noComplaints')} />
          ) : (
            <div className="stack" style={{ gap: 10 }}>
              {complaints.map((c) => {
                const isOpen = expandedRef === c.ref
                const det = detailMap[c.ref]
                const pri = c.priority_summary
                return (
                  <div key={c.ref} className="card" style={{ padding: 14 }}>
                    <div className="row between" style={{ flexWrap: 'wrap', gap: 8 }}>
                      <div>
                        <div className="row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                          <b>{c.ref}</b>
                          <Badge status={c.status} />
                          {pri && !pri.redacted && pri.level && (
                            <span className="pill">{t(`csi.level.${pri.level.toLowerCase()}`)}</span>
                          )}
                          {c.common_grievance?.group_code && (
                            <span className="pill">{c.common_grievance.group_code}</span>
                          )}
                        </div>
                        <div style={{ marginTop: 4 }}>{c.title}</div>
                        <div className="muted" style={{ fontSize: '0.88em', marginTop: 2 }}>
                          {t('ca.submittedOn')}: {formatDate(c.created_at)}
                          {c.category ? ` · ${t(`c.${c.category}`)}` : ''}
                          {c.department ? ` · ${t(`d.${c.department}`)}` : ''}
                          {c.area ? ` · ${c.area}` : ''}
                        </div>
                      </div>
                      <button className="btn sm" type="button" onClick={() => void toggleDetail(c.ref)}>
                        {isOpen ? <ChevronUp size={14} /> : <ChevronDown size={14} />}{' '}
                        {isOpen ? t('ca.hideDetails') : t('ca.viewDetails')}
                      </button>
                    </div>

                    {isOpen && (
                      <div style={{ marginTop: 12, paddingTop: 10, borderTop: '1px solid var(--border)' }}>
                        {!det ? (
                          <Skeleton />
                        ) : (
                          <>
                            <p style={{ margin: '0 0 8px' }}>{det.description}</p>
                            <div className="muted" style={{ fontSize: '0.88em', margin: '0 0 8px', display: 'flex', flexWrap: 'wrap', gap: 12 }}>
                              <span><b>{t('category')}:</b> {det.category ? t(`c.${det.category}`) : '—'}{det.subcategory ? ` / ${t(`sc.${det.subcategory}`)}` : ''}</span>
                              <span><b>{t('department')}:</b> {det.department ? t(`d.${det.department}`) : '—'}</span>
                              <span><b>{t('status')}:</b> {t(`s.${det.status}`)}</span>
                              {det.resolved_at && <span><b>{t('resolved')}:</b> {formatDate(det.resolved_at)}</span>}
                            </div>
                            {det.priority_summary && (
                              <p className="muted" style={{ margin: '0 0 8px' }}>
                                <b>{t('ca.priority')}:</b>{' '}
                                {det.priority_summary.redacted
                                  ? t('csi.redacted')
                                  : `${t(`csi.level.${det.priority_summary.level.toLowerCase()}`)}${
                                      det.priority_summary.reasons?.length
                                        ? ` (${det.priority_summary.reasons.map((r) => t(`csi.r.${r}`)).join(', ')})`
                                        : ''
                                    }`}
                              </p>
                            )}
                            {det.common_grievance?.group_code && (
                              <div className="note teal" style={{ margin: '0 0 8px' }}>
                                <b>{t('cv.citizenLinked')}:</b> <span className="mono">{det.common_grievance.group_code}</span>
                                {det.common_grievance.group_status ? ` (${t(`cv.status.${det.common_grievance.group_status}`)})` : ''}
                                {det.common_grievance.work_item?.work_item_code && (
                                  <>
                                    <br />
                                    <b>{t('cg.citizenProgress')}:</b>{' '}
                                    <span className="mono">{det.common_grievance.work_item.work_item_code}</span> ·{' '}
                                    {det.common_grievance.work_item.work_item_status === 'Pending Assignment'
                                      ? t('cg.status.pending_assignment')
                                      : t(`s.${det.common_grievance.work_item.work_item_status}`)}
                                    {det.common_grievance.work_item.resolution_summary && (
                                      <> — {det.common_grievance.work_item.resolution_summary}</>
                                    )}
                                  </>
                                )}
                                <small className="muted" style={{ display: 'block', marginTop: 4 }}>{t('cv.citizenIndependentNote')}</small>
                              </div>
                            )}
                            {det.history && det.history.length > 0 && (
                              <div className="muted" style={{ fontSize: '0.88em', marginBottom: 10 }}>
                                <b>{t('ca.statusHistory')}:</b>{' '}
                                {det.history.map((h) => `${t(`s.${h.status}`)} (${formatDate(h.at)})`).join(' → ')}
                              </div>
                            )}

                            {Array.isArray(det.reopen_history) && det.reopen_history.length > 0 && (
                              <div className="note warn" style={{ margin: '8px 0' }}>
                                <b>{t('ca.reopenHistory')}:</b>
                                <ul style={{ margin: '4px 0 0 18px', padding: 0 }}>
                                  {det.reopen_history.map((rh, i) => (
                                    <li key={`rh-${i}`}>{rh.text} <small className="muted">({formatDate(rh.at)})</small></li>
                                  ))}
                                </ul>
                              </div>
                            )}

                            {Array.isArray(det.followups) && det.followups.length > 0 && (
                              <div className="note info" style={{ margin: '8px 0' }}>
                                <b>{t('followup.citizenTitle')}:</b>
                                <ul style={{ margin: '4px 0 0 18px', padding: 0 }}>
                                  {det.followups.map((fu, i) => (
                                    <li key={`fu-${i}`}>{fu.message_text} <small className="muted">({formatDate(fu.approved_at)})</small></li>
                                  ))}
                                </ul>
                              </div>
                            )}

                            {Array.isArray(det.clarification_replies) && det.clarification_replies.length > 0 && (
                              <div className="note teal" style={{ margin: '8px 0' }}>
                                <b>{t('clarify.sentTitle')}:</b>
                                <ul style={{ margin: '4px 0 0 18px', padding: 0 }}>
                                  {det.clarification_replies.map((cr, i) => (
                                    <li key={`cr-${i}`}>{cr.text} <small className="muted">({formatDate(cr.at)})</small></li>
                                  ))}
                                </ul>
                              </div>
                            )}

                            {det.clarification_requested && (
                              <div className="card subcard" style={{ marginTop: 10 }}>
                                <h4 style={{ margin: '0 0 4px' }}>{t('clarify.title')}</h4>
                                <p className="muted" style={{ margin: '0 0 8px', fontSize: 13 }}>{t('clarify.hint')}</p>
                                <Field label={t('clarify.label')}>
                                  <textarea
                                    rows={2}
                                    value={clarifyText[c.ref] || ''}
                                    onChange={(e) => setClarifyText((prev) => ({ ...prev, [c.ref]: e.target.value }))}
                                  />
                                </Field>
                                <button
                                  type="button"
                                  className="btn primary sm"
                                  disabled={actionBusyRef === c.ref || (clarifyText[c.ref] || '').trim().length < 5}
                                  onClick={() => void submitClarify(c.ref)}
                                >
                                  {t('clarify.send')}
                                </button>
                              </div>
                            )}

                            {det.status === 'Resolved' && (
                              <div className="grid two" style={{ marginTop: 10, gap: 10 }}>
                                <div className="card subcard" style={{ margin: 0 }}>
                                  <h4 style={{ margin: '0 0 6px' }}>{t('feedback')}</h4>
                                  {det.feedback_detail ? (
                                    <p className="ok" style={{ margin: 0 }}>
                                      {t('rate')}: {det.feedback_detail.rating} / 5
                                      {det.feedback_detail.comment ? <> — {det.feedback_detail.comment}</> : null}
                                    </p>
                                  ) : det.feedback ? (
                                    <p className="ok" style={{ margin: 0 }}>{t('rate')}: {det.feedback} / 5</p>
                                  ) : (
                                    <>
                                      <div className="rating-pills" style={{ marginBottom: 8 }}>
                                        {[1, 2, 3, 4, 5].map((n) => (
                                          <button
                                            key={n}
                                            type="button"
                                            className={`rating-pill ${(fbRating[c.ref] ?? 5) === n ? 'on' : ''}`}
                                            aria-pressed={(fbRating[c.ref] ?? 5) === n}
                                            onClick={() => setFbRating((prev) => ({ ...prev, [c.ref]: n }))}
                                          >
                                            {n}
                                          </button>
                                        ))}
                                      </div>
                                      <Field label={t('comment')}>
                                        <input
                                          value={fbComment[c.ref] || ''}
                                          onChange={(e) => setFbComment((prev) => ({ ...prev, [c.ref]: e.target.value }))}
                                        />
                                      </Field>
                                      <button
                                        type="button"
                                        className="btn accent sm"
                                        disabled={actionBusyRef === c.ref}
                                        onClick={() => void submitFeedback(c.ref)}
                                      >
                                        {t('send')}
                                      </button>
                                    </>
                                  )}
                                </div>

                                <div className="card subcard danger-card" style={{ margin: 0 }}>
                                  <h4 style={{ margin: '0 0 6px' }}>{t('reopen')}</h4>
                                  <Field label={t('reason')}>
                                    <textarea
                                      rows={2}
                                      value={reopenReason[c.ref] || ''}
                                      onChange={(e) => setReopenReason((prev) => ({ ...prev, [c.ref]: e.target.value }))}
                                    />
                                  </Field>
                                  <button
                                    type="button"
                                    className="btn danger sm"
                                    disabled={actionBusyRef === c.ref || (reopenReason[c.ref] || '').trim().length < 5}
                                    onClick={() => void submitReopen(c.ref)}
                                  >
                                    {t('reopen')}
                                  </button>
                                </div>
                              </div>
                            )}

                            {actionMsg[c.ref]?.ok && <p className="ok" role="status" style={{ marginTop: 8 }}>{actionMsg[c.ref].ok}</p>}
                            {actionMsg[c.ref]?.err && <Err code={actionMsg[c.ref].err || ''} />}
                          </>
                        )}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </section>
      </main>
    )
  }

  // ---------------- Citizen Authentication Views ----------------
  return (
    <main className="page narrow">
      <div className="card">
        <h2 style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 0 }}>
          {view === 'register' || view === 'register_otp' ? <UserPlus size={20} /> : view === 'forgot' || view === 'forgot_reset' ? <KeyRound size={20} /> : <ShieldCheck size={20} />}
          {view === 'register' || view === 'register_otp'
            ? t('ca.signUp')
            : view === 'forgot' || view === 'forgot_reset'
              ? t('ca.forgotTitle')
              : view === 'otp_legacy'
                ? t('ca.legacyOtpTitle')
                : t('ca.signIn')}
        </h2>

        <div className="row" style={{ gap: 8, marginBottom: 16, flexWrap: 'wrap' }}>
          <button
            type="button"
            className={`btn sm ${view === 'login' ? 'primary' : ''}`}
            onClick={() => switchView('login')}
          >
            {t('ca.signIn')}
          </button>
          <button
            type="button"
            className={`btn sm ${view === 'register' || view === 'register_otp' ? 'primary' : ''}`}
            onClick={() => switchView('register')}
          >
            {t('ca.signUp')}
          </button>
        </div>

        {/* ---- LOGIN TAB (Login ID + Password) ---- */}
        {view === 'login' && (
          <form
            className="stack"
            style={{ gap: 10 }}
            onSubmit={(e) => { e.preventDefault(); void handlePasswordLogin() }}
          >
            <Field label={t('ca.loginId')}>
              <input
                type="text"
                value={loginId}
                onChange={(e) => setLoginId(e.target.value)}
                placeholder={t('ca.loginIdPlaceholder')}
                autoComplete="username"
                disabled={busy}
              />
            </Field>
            <PasswordField
              label={t('ca.password')}
              value={loginPassword}
              onChange={setLoginPassword}
              show={showLoginPw}
              onToggle={() => setShowLoginPw((s) => !s)}
              placeholder={t('ca.passwordPlaceholder')}
              autoComplete="current-password"
              disabled={busy}
            />
            <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
              <button type="submit" className="btn primary" disabled={busy || !loginId.trim() || !loginPassword}>
                {busy ? t('ca.loading') : t('ca.loginBtn')}
              </button>
              <button type="button" className="btn" onClick={() => switchView('forgot')} disabled={busy}>
                {t('ca.forgotBtn')}
              </button>
            </div>
            <button type="button" className="link" style={{ alignSelf: 'flex-start', fontSize: 13 }} onClick={() => switchView('otp_legacy')}>
              {t('ca.useOtpInstead')}
            </button>
          </form>
        )}

        {/* ---- REGISTER TAB ---- */}
        {view === 'register' && (
          <form
            className="stack"
            style={{ gap: 10 }}
            onSubmit={(e) => { e.preventDefault(); void handleRegisterSendOtp() }}
          >
            <Field label={t('ca.fullName')}>
              <input type="text" maxLength={100} value={fullName} onChange={(e) => setFullName(e.target.value)} placeholder={t('ca.fullNamePlaceholder')} disabled={busy} />
            </Field>
            <Field label={t('ca.phone')}>
              <input
                type="tel"
                inputMode="numeric"
                maxLength={10}
                value={regPhone}
                onChange={(e) => setRegPhone(e.target.value.replace(/\D/g, '').slice(0, 10))}
                placeholder={t('ca.phonePlaceholder')}
                disabled={busy}
              />
            </Field>
            <Field label={t('ca.emailOptional')}>
              <input type="email" maxLength={160} value={regEmail} onChange={(e) => setRegEmail(e.target.value)} placeholder={t('ca.emailPlaceholder')} disabled={busy} />
            </Field>
            <Field label={t('ca.address')}>
              <input type="text" maxLength={500} value={regAddress} onChange={(e) => setRegAddress(e.target.value)} placeholder={t('ca.addressPlaceholder')} disabled={busy} />
            </Field>
            <Field label={t('ca.loginId')}>
              <div className="row" style={{ gap: 6 }}>
                <input
                  type="text"
                  maxLength={40}
                  value={regLoginId}
                  onChange={(e) => { setRegLoginId(e.target.value); setIdCheckStatus('idle') }}
                  placeholder={t('ca.loginIdPlaceholder')}
                  disabled={busy}
                  style={{ flex: 1 }}
                />
                <button type="button" className="btn sm" onClick={() => void handleCheckLoginId()} disabled={busy || regLoginId.trim().length < 4}>
                  {t('ca.checkAvailability')}
                </button>
              </div>
              {idCheckStatus === 'available' && <small className="ok">{t('ca.loginIdAvailable')}</small>}
              {idCheckStatus === 'taken' && <small className="error">{t('e.login_id_taken')}</small>}
            </Field>
            <PasswordField
              label={t('ca.password')}
              value={regPassword}
              onChange={setRegPassword}
              show={showRegPw}
              onToggle={() => setShowRegPw((s) => !s)}
              placeholder={t('ca.passwordPlaceholder')}
              autoComplete="new-password"
              disabled={busy}
            />
            <PasswordField
              label={t('ca.confirmPassword')}
              value={regConfirm}
              onChange={setRegConfirm}
              show={showRegPw}
              onToggle={() => setShowRegPw((s) => !s)}
              placeholder={t('ca.confirmPasswordPlaceholder')}
              autoComplete="new-password"
              disabled={busy}
            />
            <small className="muted">{t('ca.passwordPolicyHint')}</small>
            <button type="submit" className="btn primary" disabled={busy}>
              {busy ? t('ca.loading') : t('ca.sendOtp')}
            </button>
          </form>
        )}

        {/* ---- REGISTER OTP VERIFICATION ---- */}
        {view === 'register_otp' && (
          <div className="stack" style={{ gap: 10 }}>
            <p className="muted" style={{ margin: 0 }}>{t('ca.verifyToCreateNote')}</p>
            <Field label={t('ca.otpCode')}>
              <input
                type="text"
                inputMode="numeric"
                maxLength={6}
                value={regOtpCode}
                onChange={(e) => setRegOtpCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                placeholder="123456"
                disabled={busy}
              />
            </Field>
            {devCode && <p className="muted" style={{ margin: 0 }}>{t('ca.devOtpHint')}: <b>{devCode}</b></p>}
            <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
              <button type="button" className="btn primary" disabled={busy || regOtpCode.length !== 6} onClick={() => void handleRegisterComplete()}>
                {busy ? t('ca.loading') : t('ca.completeRegistration')}
              </button>
              <button type="button" className="btn" disabled={busy || cooldown > 0} onClick={() => void handleRegisterSendOtp()}>
                {cooldown > 0 ? `${t('ca.resendIn')} ${cooldown}s` : t('ca.resendOtp')}
              </button>
              <button type="button" className="btn" disabled={busy} onClick={() => switchView('register')}>
                {t('back')}
              </button>
            </div>
          </div>
        )}

        {/* ---- FORGOT PASSWORD STEP 1 ---- */}
        {view === 'forgot' && (
          <form
            className="stack"
            style={{ gap: 10 }}
            onSubmit={(e) => { e.preventDefault(); void handleForgotSendOtp() }}
          >
            <p className="muted" style={{ margin: 0 }}>{t('ca.forgotNote')}</p>
            <Field label={t('ca.phoneOrLoginId')}>
              <input
                type="text"
                value={forgotId}
                onChange={(e) => setForgotId(e.target.value)}
                placeholder={t('ca.phoneOrLoginIdPlaceholder')}
                disabled={busy}
              />
            </Field>
            <div className="row" style={{ gap: 8 }}>
              <button type="submit" className="btn primary" disabled={busy || forgotId.trim().length < 4}>
                {busy ? t('ca.loading') : t('ca.sendOtp')}
              </button>
              <button type="button" className="btn" onClick={() => switchView('login')} disabled={busy}>{t('back')}</button>
            </div>
          </form>
        )}

        {/* ---- FORGOT PASSWORD STEP 2 ---- */}
        {view === 'forgot_reset' && (
          <form
            className="stack"
            style={{ gap: 10 }}
            onSubmit={(e) => { e.preventDefault(); void handleForgotReset() }}
          >
            <Field label={t('ca.otpCode')}>
              <input
                type="text"
                inputMode="numeric"
                maxLength={6}
                value={forgotCode}
                onChange={(e) => setForgotCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                placeholder="123456"
                disabled={busy}
              />
            </Field>
            {devCode && <p className="muted" style={{ margin: 0 }}>{t('ca.devOtpHint')}: <b>{devCode}</b></p>}
            <PasswordField
              label={t('ca.newPassword')}
              value={newPassword}
              onChange={setNewPassword}
              show={showNewPw}
              onToggle={() => setShowNewPw((s) => !s)}
              autoComplete="new-password"
              disabled={busy}
            />
            <PasswordField
              label={t('ca.confirmPassword')}
              value={newConfirm}
              onChange={setNewConfirm}
              show={showNewPw}
              onToggle={() => setShowNewPw((s) => !s)}
              autoComplete="new-password"
              disabled={busy}
            />
            <small className="muted">{t('ca.passwordPolicyHint')}</small>
            <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
              <button type="submit" className="btn primary" disabled={busy || forgotCode.length !== 6}>
                {busy ? t('ca.loading') : t('ca.resetPasswordBtn')}
              </button>
              <button type="button" className="btn" disabled={busy || cooldown > 0} onClick={() => void handleForgotSendOtp()}>
                {cooldown > 0 ? `${t('ca.resendIn')} ${cooldown}s` : t('ca.resendOtp')}
              </button>
            </div>
          </form>
        )}

        {/* ---- LEGACY OTP-ONLY SIGN IN ---- */}
        {view === 'otp_legacy' && (
          <div className="stack" style={{ gap: 10 }}>
            <p className="muted" style={{ margin: 0 }}>{t('ca.noPasswordNote')}</p>
            <Field label={t('ca.phone')}>
              <input
                type="tel"
                inputMode="numeric"
                maxLength={10}
                value={legacyPhone}
                onChange={(e) => setLegacyPhone(e.target.value.replace(/\D/g, '').slice(0, 10))}
                placeholder={t('ca.phonePlaceholder')}
                disabled={busy}
              />
            </Field>
            {!legacyOtpSent ? (
              <div className="row" style={{ gap: 8 }}>
                <button type="button" className="btn primary" disabled={busy || legacyPhone.length !== 10} onClick={() => void handleLegacySendOtp()}>
                  {t('ca.sendOtp')}
                </button>
                <button type="button" className="btn" onClick={() => switchView('login')} disabled={busy}>{t('back')}</button>
              </div>
            ) : (
              <>
                <Field label={t('ca.otpCode')}>
                  <input
                    type="text"
                    inputMode="numeric"
                    maxLength={6}
                    value={legacyCode}
                    onChange={(e) => setLegacyCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                    placeholder="123456"
                    disabled={busy}
                  />
                </Field>
                {devCode && <p className="muted" style={{ margin: 0 }}>{t('ca.devOtpHint')}: <b>{devCode}</b></p>}
                <div className="row" style={{ gap: 8 }}>
                  <button type="button" className="btn primary" disabled={busy || legacyCode.length !== 6} onClick={() => void handleLegacyVerifyOtp()}>
                    {t('ca.verifyOtp')}
                  </button>
                  <button type="button" className="btn" disabled={busy || cooldown > 0} onClick={() => void handleLegacySendOtp()}>
                    {cooldown > 0 ? `${t('ca.resendIn')} ${cooldown}s` : t('ca.resendOtp')}
                  </button>
                </div>
              </>
            )}
          </div>
        )}

        {notice && <p className="ok" style={{ marginTop: 10 }}>{notice}</p>}
        <Err code={error} />

        <p className="muted" style={{ marginTop: 16, fontSize: '0.88em' }}>
          {t('ca.optionalAccountNote')}
        </p>
      </div>
    </main>
  )
}
