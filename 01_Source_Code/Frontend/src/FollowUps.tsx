/* eslint-disable @typescript-eslint/no-explicit-any */
import { useState } from 'react'
import { Bell, CheckCircle2, MessageSquareText, Plus, XCircle } from 'lucide-react'
import { api } from './api'
import { useT } from './i18n'
import { EmptyState, Err, Skeleton, useAction, useLoad } from './ui'

export function AdminFollowUpsPanel({ open }: { open: (ref: string) => void }) {
  const { t, when } = useT()
  const recsLoad = useLoad<any[]>('/admin/followups/recommendations')
  const listLoad = useLoad<any[]>('/admin/followups')
  const act = useAction()
  const [msgEdits, setMsgEdits] = useState<Record<number, string>>({})
  const [notes, setNotes] = useState<Record<number, string>>({})
  const [langPick, setLangPick] = useState<Record<string, 'en' | 'hi' | 'mr'>>({})
  const [banner, setBanner] = useState('')
  const [localErr, setLocalErr] = useState('')

  const reloadAll = () => {
    recsLoad.reload()
    listLoad.reload()
  }

  const createDraft = (rec: any) => {
    setBanner('')
    setLocalErr('')
    act.run(async () => {
      await api('POST', '/admin/followups/drafts', {
        complaint_ref: rec.ref,
        trigger_type: rec.trigger_type,
        audience: rec.audience,
        language: langPick[rec.dedup_key] ?? rec.language ?? 'en',
        task_id: rec.task_id ?? null,
      })
      setBanner(t('followup.draftCreated'))
      reloadAll()
    })
  }

  const saveDraft = (row: any) => {
    setBanner('')
    setLocalErr('')
    act.run(async () => {
      await api('PATCH', `/admin/followups/${row.id}`, {
        message_text: msgEdits[row.id] ?? row.message_text,
        review_note: notes[row.id] ?? row.review_note ?? null,
        mark_in_review: true,
      })
      setBanner(t('followup.saved'))
      reloadAll()
    })
  }

  const approve = (row: any) => {
    setBanner('')
    setLocalErr('')
    act.run(async () => {
      await api('POST', `/admin/followups/${row.id}/approve`, {
        review_note: (notes[row.id] ?? row.review_note ?? '').trim() || null,
      })
      setBanner(t('followup.approved'))
      reloadAll()
    })
  }

  const dismiss = (row: any) => {
    const reason = (notes[row.id] || '').trim()
    setBanner('')
    setLocalErr('')
    if (reason.length < 5) {
      setLocalErr(t('followup.reasonMinLen'))
      return
    }
    act.run(async () => {
      await api('POST', `/admin/followups/${row.id}/dismiss`, { reason })
      setBanner(t('followup.dismissed'))
      reloadAll()
    })
  }

  if ((!recsLoad.data && recsLoad.loading) || (!listLoad.data && listLoad.loading)) return <Skeleton />

  const recs = recsLoad.data ?? []
  const items = listLoad.data ?? []

  return (
    <>
      <p className="note teal">
        <Bell size={15} style={{ verticalAlign: '-3px', marginRight: 6 }} />
        {t('followup.noAutoNotice')}
      </p>
      {banner && <p className="ok" role="status">{banner}</p>}
      {localErr && <p className="error" role="alert">{localErr}</p>}
      <Err code={act.error || recsLoad.error || listLoad.error} />

      <section className="card">
        <div className="card-title"><Bell size={17} style={{ color: 'var(--accent)' }} /><h3>{t('followup.recommendations')}</h3></div>
        {recs.length === 0 ? <EmptyState message={t('followup.noneRecs')} /> : (
          <div className="coord-task-list">
            {recs.map(rec => (
              <div key={rec.dedup_key} className="coord-task-item">
                <div className="row between" style={{ flexWrap: 'wrap', gap: 6, marginBottom: 4 }}>
                  <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
                    <button type="button" className="link mono" onClick={() => open(rec.ref)}>{rec.ref}</button>
                    <span className="badge wait nodot">{t(rec.reason_key)}</span>
                    <span className="badge teal nodot">{t(`followup.audience.${rec.audience}`)}</span>
                    <span className="badge info nodot">{t(`d.${rec.department}`)}</span>
                  </div>
                </div>
                <p style={{ fontSize: 13.5, marginBottom: 8 }}>{rec.preview_message}</p>
                <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                  <select
                    aria-label="language"
                    value={langPick[rec.dedup_key] ?? rec.language ?? 'en'}
                    onChange={e => setLangPick(prev => ({ ...prev, [rec.dedup_key]: e.target.value as 'en' | 'hi' | 'mr' }))}
                  >
                    <option value="en">EN</option>
                    <option value="hi">HI</option>
                    <option value="mr">MR</option>
                  </select>
                  <button type="button" className="btn primary sm" disabled={act.busy} onClick={() => createDraft(rec)}>
                    <Plus size={14} /> {t('followup.createDraft')}
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="card">
        <div className="card-title"><MessageSquareText size={17} style={{ color: 'var(--primary)' }} /><h3>{t('followup.history')}</h3></div>
        {items.length === 0 ? <EmptyState message={t('followup.noneHistory')} /> : (
          <div className="coord-task-list">
            {items.map(row => {
              const editable = row.status === 'draft' || row.status === 'in_review'
              return (
                <div key={row.id} className="coord-task-item">
                  <div className="row between" style={{ flexWrap: 'wrap', gap: 6, marginBottom: 6 }}>
                    <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
                      <button type="button" className="link mono" onClick={() => open(row.ref)}>{row.ref}</button>
                      <span className="badge teal nodot">{t(`followup.audience.${row.audience}`)}</span>
                      <span className={`badge ${row.status === 'approved' ? 'good' : row.status === 'dismissed' ? 'bad' : 'wait'}`}>
                        {t(`followup.status.${row.status}`)}
                      </span>
                      <span className="badge info nodot">
                        {t('followup.delivery')}: {t(`followup.delivery.${row.delivery_status}`)}
                      </span>
                    </div>
                    <small className="muted">{when(row.created_at)}</small>
                  </div>
                  {editable ? (
                    <>
                      <textarea
                        rows={2}
                        aria-label={t('followup.title')}
                        value={msgEdits[row.id] ?? row.message_text}
                        onChange={e => setMsgEdits(prev => ({ ...prev, [row.id]: e.target.value }))}
                      />
                      <div className="coord-controls">
                        <input
                          placeholder={t('followup.dismissReason')}
                          aria-label={t('followup.reviewNote')}
                          value={notes[row.id] ?? row.review_note ?? ''}
                          onChange={e => setNotes(prev => ({ ...prev, [row.id]: e.target.value }))}
                        />
                        <button type="button" className="btn sm" disabled={act.busy} onClick={() => saveDraft(row)}>{t('followup.saveDraft')}</button>
                        <button type="button" className="btn primary sm" disabled={act.busy} onClick={() => approve(row)}>
                          <CheckCircle2 size={14} /> {t('followup.approve')}
                        </button>
                        <button type="button" className="btn danger sm" disabled={act.busy} onClick={() => dismiss(row)}>
                          <XCircle size={14} /> {t('followup.dismiss')}
                        </button>
                      </div>
                    </>
                  ) : (
                    <>
                      <p style={{ fontSize: 13.5, marginBottom: 4 }}>{row.message_text}</p>
                      {row.officer_response && <p className="ok" style={{ fontSize: 13 }}><b>{t('followup.officerResponse')}:</b> {row.officer_response}</p>}
                      {row.review_note && <small className="muted">{t('followup.reviewNote')}: {row.review_note}</small>}
                    </>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </section>

      <SmsSimulatePanel />
    </>
  )
}

function SmsSimulatePanel() {
  const { t } = useT()
  const [message, setMessage] = useState('')
  const [area, setArea] = useState('')
  const [language, setLanguage] = useState<'en' | 'hi' | 'mr'>('en')
  const [result, setResult] = useState<any>(null)
  const act = useAction()

  const runSim = (e: React.FormEvent) => {
    e.preventDefault()
    if (message.trim().length < 5) return
    setResult(null)
    act.run(async () => {
      const r = await api('POST', '/admin/intake/sms-simulate', {
        message: message.trim(),
        area: area.trim(),
        language,
      })
      setResult(r)
    })
  }

  return (
    <section className="card" style={{ marginTop: 16 }}>
      <div className="card-title">
        <MessageSquareText size={17} className="ico-primary" />
        <h3>{t('smsSim.title')}</h3>
      </div>
      <p className="note warn" style={{ marginTop: 0 }}>{t('smsSim.honestNote')}</p>
      <form onSubmit={runSim} className="stack">
        <label className="field">
          <span>{t('smsSim.message')}</span>
          <textarea rows={2} value={message} onChange={e => setMessage(e.target.value)} maxLength={500} placeholder="Paani leakage near Ward 4" />
        </label>
        <div className="grid two">
          <label className="field">
            <span>{t('smsSim.area')}</span>
            <input value={area} onChange={e => setArea(e.target.value)} maxLength={120} />
          </label>
          <label className="field">
            <span>{t('smsSim.language')}</span>
            <select value={language} onChange={e => setLanguage(e.target.value as 'en' | 'hi' | 'mr')}>
              <option value="en">English</option>
              <option value="hi">हिन्दी</option>
              <option value="mr">मराठी</option>
            </select>
          </label>
        </div>
        <div>
          <button type="submit" className="btn primary sm" disabled={act.busy || message.trim().length < 5}>
            {t('smsSim.run')}
          </button>
        </div>
      </form>
      <Err code={act.error} />
      {result && (
        <div className="card subcard" role="status" style={{ marginTop: 12 }}>
          <div className="row" style={{ marginBottom: 8 }}>
            <span className="badge neutral nodot">{t('smsSim.channel')}: {result.channel}</span>
            <span className="badge warn nodot">{t('smsSim.realSms')}: {t('smsSim.no')}</span>
            <span className="badge teal nodot">{t('smsSim.created')}: {t('smsSim.no')}</span>
          </div>
          {result.preview && (
            <dl>
              <dt>{t('category')}</dt><dd>{t(`c.${result.preview.category}`)} / {t(`sc.${result.preview.subcategory}`)}</dd>
              <dt>{t('department')}</dt><dd>{t(`d.${result.preview.department}`)}</dd>
              <dt>{t('urgency')}</dt><dd><span className={`badge ${result.preview.urgency === 'high' ? 'bad' : 'wait'}`}>{t(result.preview.urgency)}</span></dd>
              {result.preview.area && <><dt>{t('area')}</dt><dd>{result.preview.area}</dd></>}
              <dt>{t('smsSim.clarifyNeeded')}</dt><dd>{result.preview.clarification_required ? t('truth.yes') : t('truth.no')}</dd>
              {result.preview.sensitive && <><dt>{t('alerts')}</dt><dd><span className="badge bad">{t('sensitive')}</span></dd></>}
            </dl>
          )}
        </div>
      )}
    </section>
  )
}

export function OfficerFollowUpsPanel() {
  const { t, when } = useT()
  const { data, error, loading, reload } = useLoad<any[]>('/officer/followups')
  const act = useAction()
  const [responses, setResponses] = useState<Record<number, string>>({})
  const [banner, setBanner] = useState('')

  if (!data && loading) return <Skeleton />
  if (!data && error) return <Err code={error} />

  const send = (row: any) => {
    const text = (responses[row.id] || '').trim()
    if (text.length < 5) return
    setBanner('')
    act.run(async () => {
      await api('POST', `/officer/followups/${row.id}/respond`, { response: text })
      setBanner(t('followup.saved'))
      reload()
    })
  }

  return (
    <section className="card">
      <div className="card-title"><Bell size={18} style={{ color: 'var(--accent)' }} /><h3>{t('followups')}</h3></div>
      {banner && <p className="ok" role="status">{banner}</p>}
      <Err code={act.error} />
      {!data?.length ? <EmptyState message={t('followup.noneOfficer')} /> : (
        <div className="coord-task-list">
          {data.map(row => (
            <div key={row.id} className="coord-task-item">
              <div className="row between" style={{ flexWrap: 'wrap', gap: 6, marginBottom: 4 }}>
                <div className="row" style={{ gap: 6 }}>
                  <span className="mono muted">{row.ref}</span>
                  <span className="badge wait nodot">{t(row.reason_key)}</span>
                </div>
                <small className="muted">{when(row.created_at)}</small>
              </div>
              <p style={{ fontSize: 13.5, marginBottom: 6 }}>{row.message_text}</p>
              {row.officer_response && <p className="ok" style={{ fontSize: 13, marginBottom: 6 }}>{row.officer_response}</p>}
              <div className="coord-controls">
                <input
                  placeholder={t('followup.officerResponse')}
                  aria-label={t('followup.officerResponse')}
                  value={responses[row.id] ?? row.officer_response ?? ''}
                  onChange={e => setResponses(prev => ({ ...prev, [row.id]: e.target.value }))}
                />
                <button
                  type="button"
                  className="btn primary sm"
                  disabled={act.busy || (responses[row.id] || '').trim().length < 5}
                  onClick={() => send(row)}
                >
                  {t('followup.saveResponse')}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  )
}
