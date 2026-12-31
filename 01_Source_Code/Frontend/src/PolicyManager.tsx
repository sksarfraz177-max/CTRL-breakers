/* eslint-disable @typescript-eslint/no-explicit-any */
import { useMemo, useState } from 'react'
import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  Clock,
  Diff,
  FileCheck2,
  History,
  Lock,
  Plus,
  RotateCcw,
  Save,
  Send,
  ShieldAlert,
  ShieldCheck,
  Trash2,
} from 'lucide-react'
import { api } from './api'
import { useT } from './i18n'
import { EmptyState, Err, Field, Skeleton, Stat, useAction, useLoad } from './ui'

type SubTab = 'overview' | 'editor' | 'diff' | 'conflicts'

interface EscalationTier {
  after_pct: number
  target_role: 'officer' | 'verifier' | 'supervisor' | 'senior_officer' | 'admin'
  action: string
}

interface SubcategoryDoc {
  keywords: string[]
  enabled: boolean
}

interface CategoryDoc {
  department: string
  sla_hours: number
  enabled: boolean
  generic_keywords: string[]
  subcategories: Record<string, SubcategoryDoc>
  escalation_tiers: EscalationTier[]
}

interface PolicyDocument {
  categories: Record<string, CategoryDoc>
  urgent_keywords: string[]
  sensitive_protect_baseline: boolean
  extra_sensitive_keywords: string[]
}

interface PolicyRecord {
  id: number
  version_number: number
  name: string
  description: string | null
  status: 'draft' | 'in_review' | 'published' | 'superseded' | 'archived'
  effective_from: string | null
  created_at: string | null
  updated_at: string | null
  created_by: string
  reviewed_by: string | null
  reviewed_at: string | null
  published_at: string | null
  rollback_reason: string | null
  policy_document?: PolicyDocument
}

interface ConflictItem {
  code: string
  severity: 'critical' | 'high' | 'medium' | 'warning'
  path: string
  details: Record<string, any>
  reason_key: string
  suggestion_key: string
  blocking: boolean
  acknowledged?: boolean
}

const KEY_RE = /^[a-z0-9_]{2,40}$/
const SEVERITIES: Array<'critical' | 'high' | 'medium' | 'warning'> = ['critical', 'high', 'medium', 'warning']

function isFutureIso(iso?: string | null): boolean {
  if (!iso) return false
  const normalized = /Z|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`
  const ms = Date.parse(normalized)
  return Number.isFinite(ms) && ms > Date.now()
}

function localInputToUtcIso(val: string): string | null {
  if (!val.trim()) return null
  const dt = new Date(val)
  if (Number.isNaN(dt.getTime())) return null
  return dt.toISOString()
}

function formatJsonValue(v: any): string {
  if (v === null || v === undefined) return '—'
  if (typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean') return String(v)
  return JSON.stringify(v)
}

function formatDiffExplanation(ch: any, t: (k: string) => string): string {
  if (ch?.explanation_key && typeof ch.explanation_key === 'string') {
    const template = t(ch.explanation_key)
    if (template && template !== ch.explanation_key) {
      const params = ch.explanation_params && typeof ch.explanation_params === 'object' ? ch.explanation_params : {}
      return template.replace(/\{(\w+)\}/g, (_m, k: string) =>
        params[k] !== undefined && params[k] !== null ? String(params[k]) : '—',
      )
    }
  }
  return typeof ch?.explanation === 'string' ? ch.explanation : ''
}

function splitKeywords(raw: string): string[] {
  return raw
    .split(',')
    .map(x => x.trim())
    .filter(Boolean)
}

function CommaInput({
  value,
  onChange,
  disabled,
  placeholder,
  ariaLabel,
}: {
  value: string[]
  onChange: (next: string[]) => void
  disabled?: boolean
  placeholder?: string
  ariaLabel?: string
}) {
  const [text, setText] = useState(() => (value || []).join(', '))
  return (
    <input
      type="text"
      aria-label={ariaLabel}
      disabled={disabled}
      placeholder={placeholder}
      value={text}
      onChange={e => {
        setText(e.target.value)
        onChange(splitKeywords(e.target.value))
      }}
    />
  )
}

function StatusBadge({ status, effectiveFrom }: { status: PolicyRecord['status']; effectiveFrom?: string | null }) {
  const { t } = useT()
  const scheduled = status === 'published' && isFutureIso(effectiveFrom)
  const labelKey = scheduled ? 'policy.status.scheduled' : `policy.status.${status}`
  const tone = scheduled
    ? 'info'
    : status === 'published'
      ? 'good'
      : status === 'in_review'
        ? 'wait'
        : status === 'draft'
          ? 'teal'
          : 'bad'
  return <span className={`badge ${tone}`}>{t(labelKey)}</span>
}

function normalizeDoc(raw?: Partial<PolicyDocument> | null): PolicyDocument {
  const cats: Record<string, CategoryDoc> = {}
  const srcCats = raw?.categories && typeof raw.categories === 'object' ? raw.categories : {}
  for (const [ck, cv] of Object.entries(srcCats)) {
    const subs: Record<string, SubcategoryDoc> = {}
    const srcSubs = cv?.subcategories && typeof cv.subcategories === 'object' ? cv.subcategories : {}
    for (const [sk, sv] of Object.entries(srcSubs)) {
      subs[sk] = {
        keywords: Array.isArray(sv?.keywords) ? [...sv.keywords] : [],
        enabled: sv?.enabled !== false,
      }
    }
    cats[ck] = {
      department: typeof cv?.department === 'string' ? cv.department : '',
      sla_hours: typeof cv?.sla_hours === 'number' ? cv.sla_hours : 72,
      enabled: cv?.enabled !== false,
      generic_keywords: Array.isArray(cv?.generic_keywords) ? [...cv.generic_keywords] : [],
      subcategories: subs,
      escalation_tiers: Array.isArray(cv?.escalation_tiers)
        ? cv.escalation_tiers.map(tier => ({
            after_pct: Number(tier.after_pct) || 50,
            target_role: (['officer', 'verifier', 'admin'].includes(tier.target_role) ? tier.target_role : 'admin') as EscalationTier['target_role'],
            action: typeof tier.action === 'string' ? tier.action : '',
          }))
        : [],
    }
  }
  return {
    categories: cats,
    urgent_keywords: Array.isArray(raw?.urgent_keywords) ? [...raw.urgent_keywords] : [],
    sensitive_protect_baseline: true,
    extra_sensitive_keywords: Array.isArray(raw?.extra_sensitive_keywords) ? [...raw.extra_sensitive_keywords] : [],
  }
}

export function PolicyManager() {
  const { t, when } = useT()
  const [subTab, setSubTab] = useState<SubTab>('overview')
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [banner, setBanner] = useState('')

  const list = useLoad<{ active_policy_id: number | null; active_version_number: number | null; policies: PolicyRecord[] }>('/admin/policies')
  const active = useLoad<{ source: string; policy_version_id: number | null; version_number: number | null; name: string; effective_from: string | null }>('/admin/policies/active')
  const detail = useLoad<PolicyRecord>(selectedId ? `/admin/policies/${selectedId}` : null)

  const policies = useMemo(() => list.data?.policies ?? [], [list.data])
  const pendingCount = useMemo(() => policies.filter(p => p.status === 'in_review').length, [policies])
  const scheduledCount = useMemo(() => policies.filter(p => p.status === 'published' && isFutureIso(p.effective_from)).length, [policies])

  const reloadAll = () => {
    list.reload()
    active.reload()
    if (selectedId) detail.reload()
  }

  const openPolicy = (id: number, target: SubTab) => {
    setBanner('')
    setSelectedId(id)
    setSubTab(target)
  }

  const handleCreated = (created: PolicyRecord) => {
    setBanner(t('policy.draftCreated'))
    list.reload()
    active.reload()
    setSelectedId(created.id)
    setSubTab('editor')
  }

  if (!list.data && list.loading) return <Skeleton />
  if (!list.data && list.error) return <Err code={list.error} />

  return (
    <div className="policy-manager">
      <div className="policy-subtabs" role="tablist" aria-label={t('policies')}>
        {([
          ['overview', 'policy.tab.overview', <History key="h" size={15} />],
          ['editor', 'policy.tab.editor', <FileCheck2 key="e" size={15} />],
          ['diff', 'policy.tab.diff', <Diff key="d" size={15} />],
          ['conflicts', 'policy.tab.conflicts', <ShieldCheck key="c" size={15} />],
        ] as Array<[SubTab, string, React.ReactNode]>).map(([key, labelKey, icon]) => (
          <button
            key={key}
            role="tab"
            type="button"
            aria-selected={subTab === key}
            className={`btn sm ${subTab === key ? 'primary' : ''}`}
            onClick={() => { setBanner(''); setSubTab(key) }}
          >
            {icon}
            <span>{t(labelKey)}</span>
          </button>
        ))}
      </div>

      {banner && <p className="ok" role="status" style={{ marginBottom: 12 }}>{banner}</p>}
      <Err code={list.error || active.error} />

      {subTab === 'overview' && (
        <OverviewPanel
          policies={policies}
          activeData={active.data}
          pendingCount={pendingCount}
          scheduledCount={scheduledCount}
          when={when}
          onOpen={openPolicy}
          onCreated={handleCreated}
          onMessage={setBanner}
        />
      )}

      {subTab === 'editor' && (
        selectedId && detail.data ? (
          <PolicyEditorPanel
            key={`${detail.data.id}-${detail.data.updated_at || ''}-${detail.data.status}`}
            record={detail.data}
            onSaved={() => {
              setBanner(t('policy.draftSaved'))
              reloadAll()
            }}
            onGoTab={setSubTab}
          />
        ) : detail.loading ? (
          <Skeleton />
        ) : detail.error ? (
          <Err code={detail.error} />
        ) : (
          <EmptyState message={t('policy.selectPolicyHint')} icon={<FileCheck2 size={22} />} />
        )
      )}

      {subTab === 'diff' && (
        selectedId ? (
          <PolicyDiffPanel
            key={`diff-${selectedId}`}
            policyId={selectedId}
            policies={policies}
          />
        ) : (
          <EmptyState message={t('policy.selectPolicyHint')} icon={<Diff size={22} />} />
        )
      )}

      {subTab === 'conflicts' && (
        selectedId && detail.data ? (
          <PolicyConflictsPanel
            key={`conf-${detail.data.id}-${detail.data.status}-${detail.data.updated_at || ''}`}
            record={detail.data}
            onChanged={(msg, nextSelectedId) => {
              setBanner(msg)
              if (typeof nextSelectedId === 'number') setSelectedId(nextSelectedId)
              reloadAll()
            }}
          />
        ) : detail.loading ? (
          <Skeleton />
        ) : detail.error ? (
          <Err code={detail.error} />
        ) : (
          <EmptyState message={t('policy.selectPolicyHint')} icon={<ShieldCheck size={22} />} />
        )
      )}
    </div>
  )
}

function OverviewPanel({
  policies,
  activeData,
  pendingCount,
  scheduledCount,
  when,
  onOpen,
  onCreated,
  onMessage,
}: {
  policies: PolicyRecord[]
  activeData: { source: string; policy_version_id: number | null; version_number: number | null; name: string; effective_from: string | null } | null
  pendingCount: number
  scheduledCount: number
  when: (d?: string | null) => string
  onOpen: (id: number, target: SubTab) => void
  onCreated: (pv: PolicyRecord) => void
  onMessage: (m: string) => void
}) {
  const { t } = useT()
  const [name, setName] = useState('')
  const [desc, setDesc] = useState('')
  const [baseId, setBaseId] = useState('')
  const [localErr, setLocalErr] = useState('')
  const act = useAction()

  const activeLabel = activeData?.source === 'versioned' ? activeData.name : t('policy.baselineFallback')
  const versionValue = activeData?.version_number ? `v${activeData.version_number}` : t('policy.noActiveVersion')

  const createDraft = (e: React.FormEvent) => {
    e.preventDefault()
    setLocalErr('')
    if (name.trim().length < 3) {
      setLocalErr(t('policy.nameRequired'))
      return
    }
    act.run(async () => {
      const payload: Record<string, any> = { name: name.trim(), description: desc.trim() || null }
      if (baseId) payload.base_policy_id = Number(baseId)
      const created = await api<PolicyRecord>('POST', '/admin/policies', payload)
      setName('')
      setDesc('')
      setBaseId('')
      onCreated(created)
    })
  }

  const clonePolicy = (p: PolicyRecord) => {
    onMessage('')
    act.run(async () => {
      const created = await api<PolicyRecord>('POST', '/admin/policies', {
        name: `${p.name} (Draft)`.slice(0, 120),
        description: p.description,
        base_policy_id: p.id,
      })
      onCreated(created)
    })
  }

  return (
    <>
      <p className="note teal">
        <ShieldCheck size={15} style={{ verticalAlign: '-3px', marginRight: 6 }} />
        {t('policy.aiNoPublishNotice')}
      </p>

      <div className="grid stats">
        <Stat label={t('policy.activePolicy')} value={activeLabel} icon={<CheckCircle2 size={18} />} tone="teal" />
        <Stat label={t('policy.currentVersion')} value={versionValue} icon={<FileCheck2 size={18} />} tone="navy" />
        <Stat label={t('policy.savedVersions')} value={policies.length} icon={<History size={18} />} tone="navy" />
        <Stat label={t('policy.pendingReviews')} value={pendingCount} icon={<Clock size={18} />} tone="amber" />
        <Stat label={t('policy.scheduledFuture')} value={scheduledCount} icon={<AlertTriangle size={18} />} tone="teal" />
      </div>

      {activeData && (
        <section className="card subcard" style={{ marginBottom: 14 }}>
          <div className="row between" style={{ flexWrap: 'wrap', gap: 8 }}>
            <div>
              <strong>{t('policy.activePolicy')}: </strong>
              <span>{activeLabel}</span>
            </div>
            <div className="row" style={{ gap: 8 }}>
              <span className={`badge ${activeData.source === 'versioned' ? 'good' : 'wait'}`}>
                {activeData.source === 'versioned' ? t('policy.sourceVersioned') : t('policy.sourceFallback')}
              </span>
              <small className="muted">
                {t('policy.effectiveFrom')}: {activeData.effective_from ? when(activeData.effective_from) : '—'}
              </small>
            </div>
          </div>
        </section>
      )}

      <section className="card" style={{ marginBottom: 14 }}>
        <div className="card-title"><Plus size={17} style={{ color: 'var(--accent)' }} /><h3>{t('policy.newDraft')}</h3></div>
        <form onSubmit={createDraft}>
          <div className="grid three">
            <Field label={t('policy.draftName')}>
              <input value={name} onChange={e => { setName(e.target.value); setLocalErr('') }} required minLength={3} maxLength={120} />
            </Field>
            <Field label={t('policy.draftDescription')}>
              <input value={desc} onChange={e => setDesc(e.target.value)} maxLength={500} />
            </Field>
            <Field label={t('policy.basePolicy')}>
              <select value={baseId} onChange={e => setBaseId(e.target.value)}>
                <option value="">{t('policy.baseActive')}</option>
                {policies.map(p => (
                  <option key={p.id} value={p.id}>v{p.version_number} · {p.name}</option>
                ))}
              </select>
            </Field>
          </div>
          {localErr && <p className="error" role="alert">{localErr}</p>}
          <Err code={act.error} />
          <div className="row" style={{ marginTop: 10 }}>
            <button type="submit" className="btn primary" disabled={act.busy}>
              <Plus size={15} /> {t('policy.createDraft')}
            </button>
          </div>
        </form>
      </section>

      <section className="card">
        <div className="card-title"><History size={17} style={{ color: 'var(--primary)' }} /><h3>{t('policy.historyTitle')}</h3></div>
        {policies.length === 0 ? (
          <EmptyState message={t('policy.noPolicies')} />
        ) : (
          <div className="table compact">
            <table>
              <thead>
                <tr>
                  <th>{t('policy.version')}</th>
                  <th>{t('policy.name')}</th>
                  <th>{t('status')}</th>
                  <th>{t('policy.createdAt')}</th>
                  <th>{t('policy.publishedAt')}</th>
                  <th>{t('policy.effectiveFrom')}</th>
                  <th>{t('policy.createdBy')}</th>
                  <th>{t('policy.actions')}</th>
                </tr>
              </thead>
              <tbody>
                {policies.map(p => (
                  <tr key={p.id}>
                    <td className="mono">v{p.version_number}</td>
                    <td>
                      <b>{p.name}</b>
                      {p.rollback_reason && <div className="muted"><small>{t('policy.rollbackReasonLabel')}: {p.rollback_reason}</small></div>}
                    </td>
                    <td><StatusBadge status={p.status} effectiveFrom={p.effective_from} /></td>
                    <td>{when(p.created_at)}</td>
                    <td>{when(p.published_at)}</td>
                    <td>{when(p.effective_from)}</td>
                    <td className="mono">{p.created_by}</td>
                    <td>
                      <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
                        <button type="button" className="btn sm" onClick={() => onOpen(p.id, 'editor')}>
                          {p.status === 'draft' ? t('policy.edit') : t('policy.view')}
                        </button>
                        <button type="button" className="btn sm" onClick={() => onOpen(p.id, 'diff')}>
                          {t('policy.tab.diff')}
                        </button>
                        <button type="button" className="btn sm" onClick={() => onOpen(p.id, 'conflicts')}>
                          {p.status === 'published' || p.status === 'superseded' ? t('policy.rollback') : t('policy.tab.conflicts')}
                        </button>
                        <button type="button" className="btn sm" disabled={act.busy} onClick={() => clonePolicy(p)}>
                          {t('policy.cloneDraft')}
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  )
}

function PolicyEditorPanel({
  record,
  onSaved,
  onGoTab,
}: {
  record: PolicyRecord
  onSaved: () => void
  onGoTab: (tab: SubTab) => void
}) {
  const { t } = useT()
  const editable = record.status === 'draft'
  const [name, setName] = useState(record.name)
  const [desc, setDesc] = useState(record.description || '')
  const [doc, setDoc] = useState<PolicyDocument>(() => normalizeDoc(record.policy_document))
  const [newCatKey, setNewCatKey] = useState('')
  const [newCatDept, setNewCatDept] = useState('')
  const [newCatSla, setNewCatSla] = useState('72')
  const [newSubKeys, setNewSubKeys] = useState<Record<string, string>>({})
  const [localErr, setLocalErr] = useState('')
  const act = useAction()

  const updateCat = (catKey: string, patch: Partial<CategoryDoc>) => {
    setDoc(prev => ({
      ...prev,
      categories: {
        ...prev.categories,
        [catKey]: { ...prev.categories[catKey], ...patch },
      },
    }))
  }

  const updateSub = (catKey: string, subKey: string, patch: Partial<SubcategoryDoc>) => {
    setDoc(prev => ({
      ...prev,
      categories: {
        ...prev.categories,
        [catKey]: {
          ...prev.categories[catKey],
          subcategories: {
            ...prev.categories[catKey].subcategories,
            [subKey]: { ...prev.categories[catKey].subcategories[subKey], ...patch },
          },
        },
      },
    }))
  }

  const addCategory = () => {
    setLocalErr('')
    const key = newCatKey.trim().toLowerCase()
    if (!KEY_RE.test(key)) {
      setLocalErr(t('policy.invalidCategoryKey'))
      return
    }
    if (doc.categories[key]) {
      setLocalErr(t('policy.categoryExists'))
      return
    }
    const slaNum = Number(newCatSla)
    setDoc(prev => ({
      ...prev,
      categories: {
        ...prev.categories,
        [key]: {
          department: newCatDept.trim() || key,
          sla_hours: Number.isInteger(slaNum) && slaNum >= 1 && slaNum <= 2160 ? slaNum : 72,
          enabled: true,
          generic_keywords: [],
          subcategories: { general: { keywords: [], enabled: true } },
          escalation_tiers: [],
        },
      },
    }))
    setNewCatKey('')
    setNewCatDept('')
    setNewCatSla('72')
  }

  const addSubcategory = (catKey: string) => {
    setLocalErr('')
    const key = (newSubKeys[catKey] || '').trim().toLowerCase()
    if (!KEY_RE.test(key)) {
      setLocalErr(t('policy.invalidCategoryKey'))
      return
    }
    if (doc.categories[catKey].subcategories[key]) {
      setLocalErr(t('policy.subcategoryExists'))
      return
    }
    updateCat(catKey, {
      subcategories: {
        ...doc.categories[catKey].subcategories,
        [key]: { keywords: [], enabled: true },
      },
    })
    setNewSubKeys(prev => ({ ...prev, [catKey]: '' }))
  }

  const removeSubcategory = (catKey: string, subKey: string) => {
    const nextSubs = { ...doc.categories[catKey].subcategories }
    delete nextSubs[subKey]
    updateCat(catKey, { subcategories: nextSubs })
  }

  const addEscalation = (catKey: string) => {
    updateCat(catKey, {
      escalation_tiers: [
        ...doc.categories[catKey].escalation_tiers,
        { after_pct: 80, target_role: 'admin', action: 'notify_supervisor' },
      ],
    })
  }

  const updateEscalation = (catKey: string, idx: number, patch: Partial<EscalationTier>) => {
    const next = doc.categories[catKey].escalation_tiers.map((tier, i) => (i === idx ? { ...tier, ...patch } : tier))
    updateCat(catKey, { escalation_tiers: next })
  }

  const removeEscalation = (catKey: string, idx: number) => {
    updateCat(catKey, {
      escalation_tiers: doc.categories[catKey].escalation_tiers.filter((_, i) => i !== idx),
    })
  }

  const saveDraft = () => {
    setLocalErr('')
    if (name.trim().length < 3) {
      setLocalErr(t('policy.nameRequired'))
      return
    }
    act.run(async () => {
      await api('PUT', `/admin/policies/${record.id}`, {
        name: name.trim(),
        description: desc.trim() || null,
        policy_document: { ...doc, sensitive_protect_baseline: true },
      })
      onSaved()
    })
  }

  return (
    <section className="card">
      <div className="row between" style={{ flexWrap: 'wrap', gap: 10, marginBottom: 12 }}>
        <div className="row" style={{ gap: 8 }}>
          <h3 style={{ margin: 0 }}>
            {editable ? t('policy.editDraftHint') : t('policy.readOnlyDraftHint')}{record.version_number}
          </h3>
          <StatusBadge status={record.status} effectiveFrom={record.effective_from} />
        </div>
        <div className="row" style={{ gap: 8 }}>
          <button type="button" className="btn sm" onClick={() => onGoTab('diff')}>{t('policy.tab.diff')}</button>
          <button type="button" className="btn sm" onClick={() => onGoTab('conflicts')}>{t('policy.tab.conflicts')}</button>
          {editable && (
            <button type="button" className="btn primary sm" disabled={act.busy} onClick={saveDraft}>
              <Save size={14} /> {t('policy.saveDraft')}
            </button>
          )}
        </div>
      </div>

      {!editable && (
        <p className="note warn">
          <Lock size={14} style={{ verticalAlign: '-2px', marginRight: 6 }} />
          {t('policy.immutableNotice')}
        </p>
      )}
      {localErr && <p className="error" role="alert">{localErr}</p>}
      <Err code={act.error} />

      <div className="grid two" style={{ marginBottom: 16 }}>
        <Field label={t('policy.draftName')}>
          <input value={name} disabled={!editable} onChange={e => setName(e.target.value)} maxLength={120} />
        </Field>
        <Field label={t('policy.draftDescription')}>
          <input value={desc} disabled={!editable} onChange={e => setDesc(e.target.value)} maxLength={500} />
        </Field>
      </div>

      <div className="policy-section">
        <h4>{t('policy.globalRules')}</h4>
        <label className="row" style={{ gap: 8, marginBottom: 10 }}>
          <input type="checkbox" checked disabled />
          <span style={{ fontSize: 13.5 }}><Lock size={13} style={{ verticalAlign: '-2px', marginRight: 4 }} />{t('policy.sensitiveLocked')}</span>
        </label>
        <div className="grid two">
          <Field label={t('policy.urgentKeywords')}>
            <CommaInput
              disabled={!editable}
              value={doc.urgent_keywords}
              onChange={next => setDoc(prev => ({ ...prev, urgent_keywords: next }))}
            />
          </Field>
          <Field label={t('policy.extraSensitiveKeywords')}>
            <CommaInput
              disabled={!editable}
              value={doc.extra_sensitive_keywords}
              onChange={next => setDoc(prev => ({ ...prev, extra_sensitive_keywords: next }))}
            />
          </Field>
        </div>
      </div>

      <div className="policy-section">
        <h4>{t('policy.categories')}</h4>
        {editable && (
          <div className="card subcard policy-add-bar">
            <div className="grid three">
              <Field label={t('policy.categoryKey')}>
                <input
                  value={newCatKey}
                  placeholder={t('policy.categoryKeyPlaceholder')}
                  onChange={e => setNewCatKey(e.target.value)}
                />
              </Field>
              <Field label={t('policy.departmentName')}>
                <input value={newCatDept} onChange={e => setNewCatDept(e.target.value)} />
              </Field>
              <Field label={t('policy.slaHours')}>
                <input type="number" min={1} max={2160} value={newCatSla} onChange={e => setNewCatSla(e.target.value)} />
              </Field>
            </div>
            <button type="button" className="btn sm" style={{ marginTop: 8 }} onClick={addCategory}>
              <Plus size={14} /> {t('policy.addCategory')}
            </button>
          </div>
        )}

        <div className="policy-cat-list">
          {Object.entries(doc.categories).sort(([a], [b]) => a.localeCompare(b)).map(([catKey, cat]) => (
            <div key={catKey} className="policy-cat-box">
              <div className="row between" style={{ marginBottom: 10, flexWrap: 'wrap', gap: 8 }}>
                <span className="mono" style={{ fontWeight: 700, fontSize: 14 }}>{catKey}</span>
                <label className="row" style={{ gap: 6, fontSize: 13 }}>
                  <input
                    type="checkbox"
                    disabled={!editable}
                    checked={cat.enabled}
                    onChange={e => updateCat(catKey, { enabled: e.target.checked })}
                  />
                  <span>{cat.enabled ? t('policy.enabled') : t('policy.disabled')}</span>
                </label>
              </div>
              <div className="grid three">
                <Field label={t('policy.departmentName')}>
                  <input
                    disabled={!editable}
                    value={cat.department}
                    onChange={e => updateCat(catKey, { department: e.target.value })}
                  />
                </Field>
                <Field label={t('policy.slaHours')}>
                  <input
                    type="number"
                    min={1}
                    max={2160}
                    disabled={!editable}
                    value={cat.sla_hours}
                    onChange={e => updateCat(catKey, { sla_hours: Number(e.target.value) })}
                  />
                </Field>
                <Field label={t('policy.genericKeywords')}>
                  <CommaInput
                    disabled={!editable}
                    value={cat.generic_keywords}
                    onChange={next => updateCat(catKey, { generic_keywords: next })}
                  />
                </Field>
              </div>

              <div className="policy-sub-block">
                <div className="row between" style={{ marginBottom: 6 }}>
                  <small style={{ fontWeight: 700 }}>{t('policy.subcategories')}</small>
                </div>
                {Object.entries(cat.subcategories).sort(([a], [b]) => a.localeCompare(b)).map(([subKey, sub]) => (
                  <div key={subKey} className="policy-sub-row">
                    <span className="mono policy-sub-key">{subKey}</span>
                    <label className="row" style={{ gap: 5, fontSize: 12.5 }}>
                      <input
                        type="checkbox"
                        disabled={!editable}
                        checked={sub.enabled}
                        onChange={e => updateSub(catKey, subKey, { enabled: e.target.checked })}
                      />
                      <span>{sub.enabled ? t('policy.enabled') : t('policy.disabled')}</span>
                    </label>
                    <CommaInput
                      ariaLabel={`${catKey}.${subKey}`}
                      disabled={!editable}
                      value={sub.keywords}
                      onChange={next => updateSub(catKey, subKey, { keywords: next })}
                    />
                    {editable && (
                      <button
                        type="button"
                        className="icon-btn"
                        aria-label={t('policy.remove')}
                        title={t('policy.remove')}
                        onClick={() => removeSubcategory(catKey, subKey)}
                      >
                        <Trash2 size={14} />
                      </button>
                    )}
                  </div>
                ))}
                {editable && (
                  <div className="row" style={{ gap: 8, marginTop: 8 }}>
                    <input
                      style={{ maxWidth: 220 }}
                      placeholder={t('policy.subcategoryKey')}
                      value={newSubKeys[catKey] || ''}
                      onChange={e => setNewSubKeys(prev => ({ ...prev, [catKey]: e.target.value }))}
                    />
                    <button type="button" className="btn sm" onClick={() => addSubcategory(catKey)}>
                      <Plus size={13} /> {t('policy.addSubcategory')}
                    </button>
                  </div>
                )}
              </div>

              <div className="policy-sub-block">
                <div className="row between" style={{ marginBottom: 6 }}>
                  <small style={{ fontWeight: 700 }}>{t('policy.escalationTiers')}</small>
                  {editable && (
                    <button type="button" className="btn sm" onClick={() => addEscalation(catKey)}>
                      <Plus size={13} /> {t('policy.addEscalation')}
                    </button>
                  )}
                </div>
                {cat.escalation_tiers.map((tier, idx) => (
                  <div key={idx} className="policy-esc-row">
                    <input
                      type="number"
                      min={1}
                      max={200}
                      disabled={!editable}
                      aria-label={t('policy.afterPct')}
                      value={tier.after_pct}
                      onChange={e => updateEscalation(catKey, idx, { after_pct: Number(e.target.value) })}
                    />
                    <select
                      disabled={!editable}
                      aria-label={t('policy.targetRole')}
                      value={tier.target_role}
                      onChange={e => updateEscalation(catKey, idx, { target_role: e.target.value as EscalationTier['target_role'] })}
                    >
                      <option value="officer">{t('role_officer')}</option>
                      <option value="verifier">{t('role_verifier')}</option>
                      <option value="supervisor">{t('role_supervisor')}</option>
                      <option value="senior_officer">{t('role_senior_officer')}</option>
                      <option value="admin">{t('role_admin')}</option>
                    </select>
                    <input
                      disabled={!editable}
                      aria-label={t('policy.escalationAction')}
                      value={tier.action}
                      onChange={e => updateEscalation(catKey, idx, { action: e.target.value })}
                    />
                    {editable && (
                      <button
                        type="button"
                        className="icon-btn"
                        aria-label={t('policy.remove')}
                        onClick={() => removeEscalation(catKey, idx)}
                      >
                        <Trash2 size={14} />
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      </div>
    </section>
  )
}

function PolicyDiffPanel({ policyId, policies }: { policyId: number; policies: PolicyRecord[] }) {
  const { t } = useT()
  const [against, setAgainst] = useState('')
  const path = `/admin/policies/${policyId}/diff${against ? `?against=${against}` : ''}`
  const diffLoad = useLoad<any>(path)

  if (!diffLoad.data && diffLoad.loading) return <Skeleton />
  if (!diffLoad.data && diffLoad.error) return <Err code={diffLoad.error} />
  const d = diffLoad.data
  const changes: any[] = d?.diff?.changes ?? []
  const sum = d?.diff?.summary ?? { total: 0, added: 0, removed: 0, modified: 0 }
  const impact = d?.impact
  const totals = impact?.totals ?? {}

  const changeTone = (ct: string) => (ct === 'added' ? 'good' : ct === 'removed' ? 'bad' : 'info')

  return (
    <section className="card">
      <div className="row between" style={{ flexWrap: 'wrap', gap: 10, marginBottom: 14 }}>
        <div className="card-title" style={{ margin: 0 }}>
          <Diff size={18} style={{ color: 'var(--primary)' }} />
          <h3>{t('policy.diff.title')} (v{d.version_number})</h3>
        </div>
        <Field label={t('policy.diff.compareAgainst')}>
          <select value={against} onChange={e => setAgainst(e.target.value)}>
            <option value="">{t('policy.diff.currentEffective')}</option>
            {policies.filter(p => p.id !== policyId).map(p => (
              <option key={p.id} value={p.id}>v{p.version_number} · {p.name}</option>
            ))}
          </select>
        </Field>
      </div>

      <div className="grid stats">
        <Stat label={t('policy.diff.totalChanges')} value={sum.total} tone="navy" />
        <Stat label={t('policy.diff.added')} value={sum.added} tone="teal" />
        <Stat label={t('policy.diff.removed')} value={sum.removed} tone="red" />
        <Stat label={t('policy.diff.modified')} value={sum.modified} tone="amber" />
      </div>

      {changes.length === 0 ? (
        <EmptyState message={t('policy.diff.noChanges')} />
      ) : (
        <div className="table compact" style={{ marginBottom: 18 }}>
          <table>
            <thead>
              <tr>
                <th>{t('policy.diff.area')}</th>
                <th>{t('policy.diff.type')}</th>
                <th>{t('policy.diff.fieldPath')}</th>
                <th>{t('policy.diff.previousValue')}</th>
                <th>{t('policy.diff.newValue')}</th>
                <th>{t('policy.diff.explanation')}</th>
              </tr>
            </thead>
            <tbody>
              {changes.map((ch, idx) => (
                <tr key={`${ch.path}-${idx}`}>
                  <td><span className="badge teal nodot">{t(`policy.diff.area.${ch.area}`)}</span></td>
                  <td><span className={`badge ${changeTone(ch.change_type)}`}>{t(`policy.diff.${ch.change_type}`)}</span></td>
                  <td className="mono">{ch.path}</td>
                  <td className="policy-prev-val">{formatJsonValue(ch.previous)}</td>
                  <td className="policy-new-val">{formatJsonValue(ch.new)}</td>
                  <td>{formatDiffExplanation(ch, t)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {impact && (
        <div className="policy-section">
          <h4>{t('policy.diff.impactTitle')}</h4>
          <p className="note teal">{t('policy.diff.impactNote')}</p>
          <p className="muted" style={{ fontSize: 12.5, marginBottom: 10 }}>{t('policy.diff.sensitiveExcluded')}</p>
          <div className="grid stats six">
            <Stat label={t('policy.diff.affectedCategories')} value={totals.affected_categories ?? 0} tone="navy" />
            <Stat label={t('policy.diff.totalComplaints')} value={totals.total_complaints ?? 0} tone="navy" />
            <Stat label={t('policy.diff.pendingComplaints')} value={totals.pending_complaints ?? 0} tone="amber" />
            <Stat label={t('policy.diff.slaAffected')} value={totals.potentially_affected_by_sla ?? 0} tone="red" />
            <Stat label={t('policy.diff.deptAffected')} value={totals.potentially_affected_by_department ?? 0} tone="teal" />
            <Stat label={t('policy.diff.assignedOfficers')} value={totals.assigned_officers ?? 0} tone="navy" />
          </div>
          {Array.isArray(impact.by_category) && impact.by_category.length > 0 && (
            <div className="table compact">
              <table>
                <thead>
                  <tr>
                    <th>{t('category')}</th>
                    <th>{t('policy.diff.totalComplaints')}</th>
                    <th>{t('policy.diff.pendingComplaints')}</th>
                    <th>{t('policy.diff.recentComplaints')}</th>
                    <th>{t('policy.diff.slaAffected')}</th>
                    <th>{t('policy.diff.deptAffected')}</th>
                    <th>{t('policy.diff.assignedOfficers')}</th>
                  </tr>
                </thead>
                <tbody>
                  {impact.by_category.map((row: any) => (
                    <tr key={row.category}>
                      <td className="mono">{row.category}</td>
                      <td className="tabular">{row.total_complaints}</td>
                      <td className="tabular">{row.pending_complaints}</td>
                      <td className="tabular">{row.recent_complaints}</td>
                      <td className="tabular">{row.potentially_affected_by_sla}</td>
                      <td className="tabular">{row.potentially_affected_by_department}</td>
                      <td className="tabular">{row.assigned_officers}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  )
}

function PolicyConflictsPanel({
  record,
  onChanged,
}: {
  record: PolicyRecord
  onChanged: (msg: string, nextSelectedId?: number) => void
}) {
  const { t } = useT()
  const confLoad = useLoad<{ conflicts: ConflictItem[]; summary: any }>(`/admin/policies/${record.id}/conflicts`)
  const [acks, setAcks] = useState<Record<string, { checked: boolean; reason: string }>>({})
  const [returnReason, setReturnReason] = useState('')
  const [archiveReason, setArchiveReason] = useState('')
  const [rollbackReason, setRollbackReason] = useState('')
  const [effectiveInput, setEffectiveInput] = useState('')
  const [localErr, setLocalErr] = useState('')
  const act = useAction()

  const conflicts = useMemo(() => confLoad.data?.conflicts ?? [], [confLoad.data])
  const grouped = useMemo(() => {
    const map: Record<string, ConflictItem[]> = { critical: [], high: [], medium: [], warning: [] }
    for (const c of conflicts) {
      if (map[c.severity]) map[c.severity].push(c)
    }
    return map
  }, [conflicts])

  const hasCritical = grouped.critical.length > 0
  const unackedHigh = grouped.high.filter(c => {
    const k = `${c.code}::${c.path}`
    const st = acks[k]
    return !(st?.checked && st.reason.trim().length >= 5)
  })
  const canProceedPublish = !hasCritical && unackedHigh.length === 0

  const buildAckPayload = () =>
    grouped.high
      .map(c => {
        const k = `${c.code}::${c.path}`
        const st = acks[k]
        if (st?.checked && st.reason.trim().length >= 5) {
          return { code: c.code, path: c.path, reason: st.reason.trim() }
        }
        return null
      })
      .filter(Boolean)

  const submitReview = () => {
    if (!window.confirm(t('policy.workflow.confirmSubmit'))) return
    setLocalErr('')
    act.run(async () => {
      await api('POST', `/admin/policies/${record.id}/submit-review`)
      onChanged(t('policy.workflow.submitted'))
    })
  }

  const returnDraft = () => {
    setLocalErr('')
    if (returnReason.trim().length < 5) {
      setLocalErr(t('policy.workflow.reasonMinLen'))
      return
    }
    if (!window.confirm(t('policy.workflow.confirmReturn'))) return
    act.run(async () => {
      await api('POST', `/admin/policies/${record.id}/return`, { reason: returnReason.trim() })
      onChanged(t('policy.workflow.returned'))
    })
  }

  const archiveDraft = () => {
    if (!window.confirm(t('policy.workflow.confirmArchive'))) return
    setLocalErr('')
    act.run(async () => {
      await api('POST', `/admin/policies/${record.id}/archive`, { reason: archiveReason.trim() || null })
      onChanged(t('policy.workflow.archived'))
    })
  }

  const publish = () => {
    setLocalErr('')
    if (!canProceedPublish) {
      setLocalErr(hasCritical ? t('policy.conflict.blockedCritical') : t('policy.conflict.blockedHigh'))
      return
    }
    const iso = localInputToUtcIso(effectiveInput)
    const future = Boolean(iso && isFutureIso(iso))
    if (!window.confirm(future ? t('policy.workflow.confirmSchedule') : t('policy.workflow.confirmPublish'))) return
    act.run(async () => {
      await api('POST', `/admin/policies/${record.id}/publish`, {
        effective_from: iso,
        acknowledgements: buildAckPayload(),
      })
      onChanged(future ? t('policy.workflow.scheduled') : t('policy.workflow.published'))
    })
  }

  const rollback = () => {
    setLocalErr('')
    if (rollbackReason.trim().length < 5) {
      setLocalErr(t('policy.workflow.reasonMinLen'))
      return
    }
    if (!canProceedPublish) {
      setLocalErr(hasCritical ? t('policy.conflict.blockedCritical') : t('policy.conflict.blockedHigh'))
      return
    }
    if (!window.confirm(t('policy.workflow.confirmRollback'))) return
    act.run(async () => {
      const iso = localInputToUtcIso(effectiveInput)
      const res = await api<any>('POST', `/admin/policies/${record.id}/rollback`, {
        reason: rollbackReason.trim(),
        effective_from: iso,
        acknowledgements: buildAckPayload(),
      })
      onChanged(t('policy.workflow.rolledBack'), res?.policy?.id)
    })
  }

  if (!confLoad.data && confLoad.loading) return <Skeleton />
  if (!confLoad.data && confLoad.error) return <Err code={confLoad.error} />

  const sevTone = (sev: string) => (sev === 'critical' ? 'bad' : sev === 'high' ? 'wait' : sev === 'medium' ? 'info' : 'teal')

  const serverBlockingDetail =
    act.error === 'policy_conflicts_blocking'
    && act.errorDetail
    && typeof act.errorDetail === 'object'
    && Array.isArray((act.errorDetail as any).conflicts)
      ? ((act.errorDetail as any).conflicts as ConflictItem[])
      : null

  return (
    <section className="card">
      <div className="row between" style={{ flexWrap: 'wrap', gap: 10, marginBottom: 12 }}>
        <div className="card-title" style={{ margin: 0 }}>
          <ShieldAlert size={18} style={{ color: 'var(--primary)' }} />
          <h3>{t('policy.conflict.title')} (v{record.version_number})</h3>
        </div>
        <StatusBadge status={record.status} effectiveFrom={record.effective_from} />
      </div>

      {serverBlockingDetail && serverBlockingDetail.length > 0 && (
        <div className="card subcard" role="alert" style={{ marginBottom: 12, borderColor: 'var(--danger-border)' }}>
          <p className="error" style={{ marginBottom: 6 }}>{t('e.policy_conflicts_blocking')}</p>
          <ul style={{ margin: '0 0 8px 18px', padding: 0 }}>
            {serverBlockingDetail.map(c => (
              <li key={`${c.code}::${c.path}`} style={{ fontSize: 13 }}>
                <span className={`badge ${sevTone(c.severity)}`} style={{ marginRight: 6 }}>{t(`policy.conflict.sev.${c.severity}`)}</span>
                <span className="mono">{c.path}</span> — {t(c.reason_key)}
              </li>
            ))}
          </ul>
          <button type="button" className="btn sm" onClick={() => confLoad.reload()}>{t('policy.conflict.refresh')}</button>
        </div>
      )}

      {hasCritical ? (
        <p className="error" role="alert">{t('policy.conflict.blockedCritical')}</p>
      ) : unackedHigh.length > 0 ? (
        <p className="note warn" role="status">{t('policy.conflict.blockedHigh')}</p>
      ) : (
        <p className="note teal" role="status">{t('policy.conflict.canPublish')}</p>
      )}

      {conflicts.length === 0 ? (
        <EmptyState message={t('policy.conflict.none')} icon={<ShieldCheck size={22} />} />
      ) : (
        <div className="policy-conflict-groups">
          {SEVERITIES.map(sev => {
            const items = grouped[sev]
            if (!items.length) return null
            return (
              <div key={sev} className={`policy-conflict-group sev-${sev}`}>
                <div className="row" style={{ gap: 8, marginBottom: 8 }}>
                  <span className={`badge ${sevTone(sev)}`}>{t(`policy.conflict.sev.${sev}`)}</span>
                  <strong className="tabular">{items.length}</strong>
                </div>
                {items.map(c => {
                  const key = `${c.code}::${c.path}`
                  const st = acks[key] || { checked: false, reason: '' }
                  return (
                    <div key={key} className="card subcard policy-conflict-item">
                      <div className="row between" style={{ flexWrap: 'wrap', gap: 6, marginBottom: 6 }}>
                        <span className="mono" style={{ fontWeight: 600 }}>{t('policy.conflict.path')}: {c.path}</span>
                        <span className={`badge ${c.blocking ? 'bad' : 'teal'}`}>
                          {c.blocking ? t('policy.conflict.blocking') : t('policy.conflict.nonBlocking')}
                        </span>
                      </div>
                      <p><b>{t('policy.conflict.whyMatters')}:</b> {t(c.reason_key)}</p>
                      <p><b>{t('policy.conflict.suggestion')}:</b> {t(c.suggestion_key)}</p>
                      {c.details && Object.keys(c.details).length > 0 && (
                        <small className="muted mono" style={{ display: 'block', marginTop: 4 }}>
                          {t('policy.conflict.details')}: {formatJsonValue(c.details)}
                        </small>
                      )}
                      {sev === 'critical' && (
                        <p className="error" style={{ marginTop: 8, marginBottom: 0 }}>
                          <Lock size={13} style={{ verticalAlign: '-2px', marginRight: 5 }} />
                          {t('policy.conflict.noBypass')}
                        </p>
                      )}
                      {sev === 'high' && (record.status === 'in_review' || record.status === 'published' || record.status === 'superseded') && (
                        <div className="policy-ack-box">
                          <label className="row" style={{ gap: 6, fontSize: 13 }}>
                            <input
                              type="checkbox"
                              checked={st.checked}
                              onChange={e => setAcks(prev => ({ ...prev, [key]: { ...st, checked: e.target.checked } }))}
                            />
                            <span>{t('policy.conflict.ackCheckbox')}</span>
                          </label>
                          {st.checked && (
                            <input
                              style={{ marginTop: 6 }}
                              placeholder={t('policy.conflict.ackReason')}
                              aria-label={t('policy.conflict.ackReason')}
                              value={st.reason}
                              onChange={e => setAcks(prev => ({ ...prev, [key]: { ...st, reason: e.target.value } }))}
                            />
                          )}
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            )
          })}
        </div>
      )}

      <div className="policy-section">
        <h4>{t('policy.workflow.title')}</h4>
        {localErr && <p className="error" role="alert">{localErr}</p>}
        <Err code={act.error} />

        {record.status === 'draft' && (
          <div className="grid two">
            <div>
              <button type="button" className="btn primary" disabled={act.busy} onClick={submitReview}>
                <Send size={15} /> {t('policy.workflow.submitReview')}
              </button>
            </div>
            <div>
              <Field label={t('policy.workflow.archiveReason')}>
                <input value={archiveReason} onChange={e => setArchiveReason(e.target.value)} />
              </Field>
              <button type="button" className="btn" style={{ marginTop: 8 }} disabled={act.busy} onClick={archiveDraft}>
                <Archive size={15} /> {t('policy.workflow.archive')}
              </button>
            </div>
          </div>
        )}

        {record.status === 'in_review' && (
          <div className="grid two">
            <div className="card subcard">
              <p className="muted" style={{ fontSize: 13 }}>{t('policy.workflow.futureNote')}</p>
              <Field label={t('policy.workflow.effectiveOptional')}>
                <input type="datetime-local" value={effectiveInput} onChange={e => setEffectiveInput(e.target.value)} />
              </Field>
              <div className="row" style={{ marginTop: 10 }}>
                <button
                  type="button"
                  className="btn primary"
                  disabled={act.busy || !canProceedPublish}
                  onClick={publish}
                >
                  <CheckCircle2 size={15} /> {effectiveInput && isFutureIso(localInputToUtcIso(effectiveInput)) ? t('policy.workflow.schedule') : t('policy.workflow.publish')}
                </button>
              </div>
            </div>
            <div className="card subcard">
              <Field label={t('policy.workflow.returnReason')}>
                <input value={returnReason} onChange={e => setReturnReason(e.target.value)} />
              </Field>
              <button type="button" className="btn" style={{ marginTop: 10 }} disabled={act.busy} onClick={returnDraft}>
                <RotateCcw size={15} /> {t('policy.workflow.returnDraft')}
              </button>
            </div>
          </div>
        )}

        {(record.status === 'published' || record.status === 'superseded') && (
          <div className="card subcard">
            <h4 style={{ marginTop: 0 }}>{t('policy.workflow.rollbackTitle')}</h4>
            <p className="muted" style={{ fontSize: 13 }}>{t('policy.workflow.rollbackHint')}</p>
            <div className="grid two">
              <Field label={t('policy.workflow.rollbackReason')}>
                <input value={rollbackReason} onChange={e => setRollbackReason(e.target.value)} />
              </Field>
              <Field label={t('policy.workflow.effectiveOptional')}>
                <input type="datetime-local" value={effectiveInput} onChange={e => setEffectiveInput(e.target.value)} />
              </Field>
            </div>
            <button
              type="button"
              className="btn primary"
              style={{ marginTop: 10 }}
              disabled={act.busy || !canProceedPublish}
              onClick={rollback}
            >
              <RotateCcw size={15} /> {t('policy.rollback')}
            </button>
          </div>
        )}

        {record.status === 'archived' && (
          <p className="note warn">{t('policy.immutableNotice')}</p>
        )}
      </div>
    </section>
  )
}
