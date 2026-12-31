/* eslint-disable @typescript-eslint/no-explicit-any */
/* Browser-only stand-in for the backend, used by the demo build. It follows the
   main workflow rules; the real enforcement lives in backend/. */
import { store } from './store'

const words: Record<string, [string, number, Record<string, string[]>]> = {
  water: ['Water Supply', 48, { leakage: ['leak', 'गळत', 'गळती', 'रिसाव', 'लीक', 'pipe'], no_supply: ['no water', 'पाणी येत नाही', 'पानी नहीं'], contaminated: ['dirty water', 'दूषित', 'गंदा पानी'] }],
  roads: ['Public Works', 168, { pothole: ['pothole', 'खड्ड', 'गड्ढ'], damaged: ['road', 'रस्ता', 'सड़क'] }],
  sanitation: ['Sanitation', 48, { garbage: ['garbage', 'कचरा', 'waste'], drainage: ['drain', 'गटार', 'नाली', 'sewage'] }],
  electricity: ['Electricity', 24, { streetlight: ['streetlight', 'street light', 'पथदिव', 'स्ट्रीट लाइट'], outage: ['power', 'वीज', 'बिजली'], hazard: ['wire', 'तार', 'spark'] }],
  health: ['Health', 72, { mosquito: ['mosquito', 'डास', 'मच्छर', 'dengue'], facility: ['hospital', 'रुग्णालय', 'अस्पताल'] }],
  other: ['General Administration', 120, { general: [] }],
}

const iso = (ms = Date.now()) => new Date(ms).toISOString()
const fresh = () => ({
  complaints: [] as any[], notes: [] as any[], audit: [] as any[], evidence: [] as any[], rewards: [] as any[],
  users: [
    { id: 1, login_id: 'ADMIN', name: 'Main Admin', role: 'admin', active: true, language: 'en' },
    { id: 2, login_id: 'VER001', name: 'Verifier One', role: 'verifier', active: true, language: 'en' },
    { id: 3, login_id: 'OFF001', name: 'Officer One', role: 'officer', department: 'Water Supply', active: true, language: 'en' },
    { id: 4, login_id: 'OFF002', name: 'Officer Two', role: 'officer', department: 'Public Works', active: true, language: 'en' },
  ],
  settings: { milestones: [5, 10, 25, 50, 100], milestone_rewards: [0, 500, 1500, 3000, 7000], monthly_amount: 5000, min_resolutions: 1, weights: { resolution: 10, complexity: 3, quality: 2, sla: 10, feedback: 2, reopen: 8, rejected: 5 } } as any,
})

// Invented rows, marked "Sample", so the demo does not open empty.
function seeded() {
  const d = fresh()
  const rows: [string, string, string, string, string, boolean][] = [
    ['Sample: garbage not collected', 'sanitation', 'garbage', 'Sample Ward 2', 'Pending Verification', false],
    ['Sample: large pothole near bus stop', 'roads', 'pothole', 'Sample Ward 7', 'In Progress', true],
    ['Sample: streetlight not working', 'electricity', 'streetlight', 'Sample Ward 4', 'Resolved', true],
  ]
  rows.forEach(([title, category, subcategory, area, status, visible], i) => {
    const at = iso(Date.now() - (3 - i) * 3600000)
    d.complaints.push({ id: i + 1, ref: `GRV-${1001 + i}`, title, description: title, category, subcategory, department: words[category][0], area, status, visible,
      created_at: at, resolved_at: status === 'Resolved' ? iso() : null, sla_due: Date.parse(at) + words[category][1] * 3600000, urgency: 'medium', phone: '9000000000', code: `sample${i}`,
      history: [{ previous: '', new: status, status, actor: 'sample', reason: '', at }], reports: [], reopen_count: 0, rejected: 0, public_note: status === 'Resolved' ? 'Sample: lamp replaced' : '' })
  })
  return d
}

let db: ReturnType<typeof fresh>
try { db = JSON.parse(store.get('demo-db') || '') } catch { db = seeded() }
const save = () => store.set('demo-db', JSON.stringify(db))
const otps: Record<string, string> = {}
const fail = (code: string): never => { throw new Error(code) }

function classify(text: string) {
  const q = text.toLowerCase()
  for (const [category, [department, sla, subs]] of Object.entries(words))
    for (const [subcategory, keys] of Object.entries(subs))
      if (keys.some(k => q.includes(k))) return { category, subcategory, department, sla }
  return { category: 'other', subcategory: 'general', department: 'General Administration', sla: 120 }
}

const audit = (actor: string, action: string, target = '', detail = {}) => db.audit.unshift({ actor, action, target, detail, at: iso() })
const notify = (key: string, ref: string, to: (u: any) => boolean) => db.users.filter(to).forEach(u => db.notes.unshift({ uid: u.id, key, ref, read: false, at: iso() }))
function move(c: any, next: string, actor: string, reason = '', allowed?: string[]) {
  if (allowed && !allowed.includes(c.status)) fail('invalid_status')
  c.history.push({ previous: c.status, new: next, status: next, actor, reason, at: iso() })
  audit(actor, 'status', c.ref, { previous: c.status, new: next })
  c.status = next
}
const find = (ref: string) => db.complaints.find(c => c.ref === String(ref).toUpperCase()) ?? fail('not_found')

function view(c: any) {
  const total = c.sla_due - Date.parse(c.created_at)
  const left = c.sla_due - (c.resolved_at ? Date.parse(c.resolved_at) : Date.now())
  const used = 1 - left / total
  return { ...c, phone: `******${c.phone.slice(-4)}`, sla_hours_left: Math.round(left / 360000) / 10, breach_risk: used >= 1 ? 'breached' : used >= 0.75 ? 'high' : 'low' }
}
const publicView = (c: any) => ({
  ref: c.ref, category: c.category, subcategory: c.subcategory, area: c.area, status: c.status, created_at: c.created_at, resolved_at: c.resolved_at, note: c.public_note,
  photos: c.public_photos && c.status === 'Resolved' ? db.evidence.filter(e => e.ref === c.ref && e.kind !== 'inspection') : [],
})

function board(period: string) {
  const now = new Date()
  const first = period === 'month' ? now.getMonth() : period === 'quarter' ? now.getMonth() - (now.getMonth() % 3) : 0
  const start = new Date(now.getFullYear(), first, 1).getTime()
  const w = db.settings.weights
  return db.users.filter(u => u.role === 'officer' && u.active).map(u => {
    const mine = db.complaints.filter(c => c.officer_id === u.id)
    const all = mine.filter(c => c.status === 'Resolved' && !c.duplicate_of)
    const done = all.filter(c => Date.parse(c.resolved_at) >= start)
    const sum = (f: (c: any) => number) => done.reduce((a, c) => a + f(c), 0)
    const sla = done.length ? done.filter(c => Date.parse(c.resolved_at) <= c.sla_due).length / done.length : 0
    const reopened = mine.reduce((a, c) => a + c.reopen_count, 0)
    const rejected = mine.reduce((a, c) => a + c.rejected, 0)
    const parts = { resolution: w.resolution * done.length, complexity: w.complexity * sum(c => (c.urgency === 'high' ? 3 : 2)), quality: w.quality * sum(c => c.quality), sla: w.sla * sla, feedback: w.feedback * sum(c => c.feedback || 0), reopen: -w.reopen * reopened, rejected: -w.rejected * rejected }
    const m: number[] = db.settings.milestones
    return {
      officer_id: u.id, login_id: u.login_id, name: u.name, department: u.department, verified: done.length, lifetime_verified: all.length,
      quality: done.length ? +(sum(c => c.quality) / done.length).toFixed(1) : 0, sla: Math.round(sla * 100), feedback: done.length ? +(sum(c => c.feedback || 0) / done.length).toFixed(1) : 0,
      avg_hours: done.length ? +(sum(c => (Date.parse(c.resolved_at) - Date.parse(c.created_at)) / 3600000) / done.length).toFixed(1) : 0,
      reopened, parts, score: Math.round(Object.values(parts).reduce((a, b) => a + b, 0) * 10) / 10, eligible: done.length >= db.settings.min_resolutions,
      current_milestone: m.filter(x => all.length >= x).pop() ?? 0, next_milestone: m.find(x => x > all.length) ?? null,
      milestone_rewards: m.reduce((a, x, i) => a + (all.length >= x ? db.settings.milestone_rewards[i] : 0), 0),
      monthly_rewards: db.rewards.filter(r => r.officer_id === u.id).reduce((a, r) => a + r.amount, 0),
      assigned: mine.length, pending: mine.filter(c => ['Assigned', 'Reopened'].includes(c.status)).length, in_progress: mine.filter(c => c.status === 'In Progress').length, completed: mine.filter(c => c.status === 'Resolved').length,
    }
  }).sort((a, b) => b.score - a.score)
}

function reply(q: string, lang: string, rows: any[], own?: any) {
  const m = q.match(/grv-?\s*(\d+)/i)
  const c = m ? rows.find(x => x.ref === `GRV-${m[1]}`) : own
  const pick = (en: string, hi: string, mr: string) => (lang === 'hi' ? hi : lang === 'mr' ? mr : en)
  if (c) return `${c.ref}: ${c.status} · ${c.area}`
  if (m) return pick('I could not find that complaint in what you can access.', 'आपकी पहुँच में यह शिकायत नहीं मिली।', 'तुम्हाला उपलब्ध माहितीत ही तक्रार सापडली नाही.')
  return pick(`${rows.length} complaints in your view. Give a Complaint ID for details.`, `आपके दायरे में ${rows.length} शिकायतें। विवरण के लिए शिकायत आईडी दें।`, `तुमच्या कक्षेत ${rows.length} तक्रारी. तपशीलासाठी तक्रार आयडी द्या.`)
}

const photos: Record<number, string> = {}
export const mockPhoto = (id: number) => photos[id] ?? db.evidence.find(e => e.id === id)?.data ?? ''

async function addPhoto(form: FormData, ref: string, kind: string, by: string) {
  const data = await new Promise<string>(ok => { const r = new FileReader(); r.onload = () => ok(r.result as string); r.readAsDataURL(form.get('photo') as Blob) })
  const id = Date.now()
  const lat = Number(form.get('latitude'))
  const lng = Number(form.get('longitude'))
  photos[id] = data
  const hash = `${data.length.toString(16)}${data.slice(-24).replace(/\W/g, '')}`
  if (db.evidence.some(e => e.data === data)) fail('duplicate_photo')
  db.evidence.push({ id, ref, kind, by, data, latitude: lat, longitude: lng, location: `${lat.toFixed(5)}, ${lng.toFixed(5)}`, received_at: iso(), sha256: hash, flags: [] })
}

export async function mock(method: string, path: string, body: any, token: string): Promise<any> {
  const out = await route(method, path, body, token)
  save()
  return JSON.parse(JSON.stringify(out ?? { ok: true }))
}

async function route(method: string, path: string, b: any, token: string): Promise<any> {
  const url = new URL(path, 'http://demo')
  const p = url.pathname
  const q = url.searchParams
  const me = db.users.find(u => String(u.id) === token && u.active)
  const need = (role?: string) => (!me ? fail('login_required') : role && me.role !== role ? fail('forbidden') : me)
  const mineOnly = () => (need().role === 'officer' ? db.complaints.filter(c => c.officer_id === me!.id) : db.complaints)
  const pub = () => db.complaints.filter(c => c.visible)
  const owned = () => { const c = find(b.complaint_id); return (b.tracking_code && b.tracking_code === c.code) || b.otp_token === `otp:${c.phone}` ? c : fail('not_found') }
  let m: RegExpMatchArray | null

  if (p === '/meta') return { categories: Object.fromEntries(Object.entries(words).map(([k, v]) => [k, { department: v[0] }])), server_stt: false }
  if (p === '/otp/send') { otps[b.phone] = String(Math.floor(100000 + Math.random() * 900000)); return { dev_code: otps[b.phone] } }
  if (p === '/otp/verify') return otps[b.phone] === b.code ? { otp_token: `otp:${b.phone}` } : fail('otp_wrong')
  if (p === '/ai/analyze') {
    const k = classify(b.text)
    const sensitive = /bribe|harass|threat|लाच|रिश्वत|धमकी|छळ/i.test(b.text)
    return { ...k, title: b.text.slice(0, 80), sensitive, urgency: sensitive || /urgent|danger|धोका|खतरा/i.test(b.text) ? 'high' : 'medium', missing: [...(b.area ? [] : ['area']), ...(b.text.length < 30 ? ['details'] : [])], duplicates: db.complaints.filter(c => c.category === k.category && c.area === b.area && c.status !== 'Resolved').slice(0, 3).map(c => ({ ref: c.ref })) }
  }
  if (p === '/complaints/') {
    if (!String(b.otp_token).startsWith('otp:')) fail('otp_required')
    const k = classify(b.description)
    const category = b.category || k.category
    const [department, sla, subs] = words[category]
    const a = await route('POST', '/ai/analyze', { text: b.description, area: b.area }, '')
    const id = db.complaints.length + 1
    const c = { ...b, otp_token: undefined, id, ref: `GRV-${1000 + id}`, category, department, subcategory: category === k.category ? k.subcategory : Object.keys(subs)[0], status: 'Submitted', history: [], reports: [], phone: b.otp_token.slice(4), code: Math.random().toString(36).slice(2, 12), urgency: a.urgency, sensitive: a.sensitive, duplicate_of: a.duplicates.length ? Number(a.duplicates[0].ref.slice(4)) - 1000 : null, created_at: iso(), sla_due: Date.now() + sla * 3600000, visible: false, reopen_count: 0, rejected: 0 }
    db.complaints.push(c)
    move(c, 'Pending Verification', 'system')
    notify('n_new_verification', c.ref, u => u.role === 'verifier')
    return { ref: c.ref, tracking_code: c.code }
  }
  if (p === '/complaints/track') { const c = owned(); return { ...c, code: undefined, phone: undefined, reports: undefined, address: undefined } }
  if (p === '/complaints/feedback') { const c = owned(); if (c.status !== 'Resolved') fail('invalid_status'); c.feedback = b.rating; c.feedbackComment = b.comment; return }
  if (p === '/complaints/reopen') { const c = owned(); move(c, 'Reopened', 'citizen', b.reason, ['Resolved']); c.reopen_count++; c.resolved_at = null; c.feedback = null; notify('n_reopened', c.ref, u => u.role === 'admin' || u.id === c.officer_id); return }
  if (p === '/public/complaints') {
    const st = q.get('status'), day = (c: any) => c.created_at.slice(0, 10)
    const rows = pub().filter(c => (!q.get('q') || c.ref.includes(q.get('q')!.toUpperCase())) && (!q.get('category') || c.category === q.get('category')) && (!q.get('area') || c.area.toLowerCase().includes(q.get('area')!.toLowerCase())) && (!st || (st === 'pending' ? !['Resolved', 'In Progress'].includes(c.status) : c.status === st)) && (!q.get('date_from') || day(c) >= q.get('date_from')!) && (!q.get('date_to') || day(c) <= q.get('date_to')!))
    return (q.get('order') === 'oldest' ? rows : [...rows].reverse()).map(publicView)
  }
  if (p === '/public/stats') { const r = pub(), done = r.filter(c => c.status === 'Resolved').length, prog = r.filter(c => c.status === 'In Progress').length; return { total: r.length, resolved: done, in_progress: prog, pending: r.length - done - prog } }
  if (p === '/ai/citizen') return { answer: reply(b.question, b.language, pub(), b.tracking_code ? owned() : undefined) }
  // Browser-only demo preview has no password store; real scrypt auth lives in backend/routers/staff.py.
  if (p === '/auth/login') { const u = db.users.find(x => x.login_id === String(b.login_id || '').toUpperCase() && x.active && String(b.password || '').length > 0) ?? fail('bad_credentials'); audit(u.login_id, 'login'); return { token: String(u.id), user: u } }
  if (p === '/auth/forgot') { const u = db.users.find(x => x.login_id === b.login_id.toUpperCase()); if (u) (u as any).reset_requested = true; return }
  if ((m = p.match(/^\/auth\/language\/(\w+)/))) { need().language = m[1]; return }
  if (p === '/staff/notifications') return db.notes.filter(n => n.uid === need().id).slice(0, 30)
  if (p === '/staff/notifications/read') return void db.notes.filter(n => n.uid === need().id).forEach(n => (n.read = true))
  if (p === '/staff/complaints') return [...mineOnly()].reverse().map(view)
  if ((m = p.match(/^\/staff\/complaints\/(.+)/))) {
    const c = find(m[1]); if (!mineOnly().includes(c)) fail('not_found')
    return { ...view(c), evidence: db.evidence.filter(e => e.ref === c.ref), feedback: c.feedback ? { rating: c.feedback, comment: c.feedbackComment } : null }
  }
  if (p === '/ai/staff') return { answer: reply(`${b.question} ${b.complaint_id ?? ''}`, b.language, mineOnly()) }
  if (p === '/staff/leaderboard') { need(); return board(q.get('period') || 'month') }

  if ((m = p.match(/^\/officer\/([^/]+)\/(\w+)/))) {
    need('officer'); const c = find(m[1]); if (c.officer_id !== me!.id) fail('not_found')
    if (m[2] === 'start') return move(c, 'In Progress', me!.login_id, '', ['Assigned', 'Reopened'])
    if (c.status !== 'In Progress') fail('invalid_status')
    if (m[2] === 'evidence') { await addPhoto(b, c.ref, String(b.get('kind')), me!.login_id); c.fresh = c.fresh || b.get('kind') === 'after'; return }
    if (m[2] === 'submit' && !c.fresh) fail('photo_required')
    c.reports.push({ by: me!.login_id, text: b.text, at: iso() })
    if (m[2] === 'submit') { c.fresh = false; move(c, 'Resolution Submitted', me!.login_id, b.text); move(c, 'Resolution Under Verification', 'system'); notify('n_review_resolution', c.ref, u => u.role === 'verifier') }
    return
  }
  if ((m = p.match(/^\/verifier\/([^/]+)\/(\w+)/))) {
    need('verifier'); const c = find(m[1])
    if (m[2] === 'photo') return addPhoto(b, c.ref, 'inspection', me!.login_id)
    c.reports.push({ by: me!.login_id, text: b.text, at: iso() })
    if (m[2] === 'inspect') {
      if (c.status !== 'Pending Verification') fail('invalid_status')
      c.verification_result = b.result
      if (b.result === 'genuine') { move(c, 'Verified', me!.login_id, b.text); notify('n_assign', c.ref, u => u.role === 'admin') }
      else if (b.result !== 'not_found') { move(c, 'Disputed', me!.login_id, b.text); notify('n_disputed', c.ref, u => u.role === 'admin') }
      return
    }
    if (c.status !== 'Resolution Under Verification') fail('invalid_status')
    if (b.approve) { c.resolved_at = iso(); c.quality = b.quality; move(c, 'Resolved', me!.login_id, b.text); notify('n_approved', c.ref, u => u.id === c.officer_id) }
    else { c.rejected++; move(c, 'In Progress', me!.login_id, b.text); notify('n_rejected', c.ref, u => u.id === c.officer_id) }
    return
  }

  if (p.startsWith('/admin/')) {
    need('admin')
    if (p === '/admin/users') {
      if (method === 'GET') return db.users.map(u => ({ ...u, password: undefined }))
      if (db.users.some(u => u.login_id === b.login_id.toUpperCase())) fail('id_taken')
      if (b.password.length < 8 || !b.name || !b.login_id) fail('invalid')
      db.users.push({ ...b, id: db.users.length + 1, login_id: b.login_id.toUpperCase(), active: true, language: 'en' }); return
    }
    if ((m = p.match(/^\/admin\/users\/(\d+)/))) { const u: any = db.users.find(x => x.id === +m![1]); Object.assign(u, b); if (b.password) u.reset_requested = false; return }
    if ((m = p.match(/^\/admin\/complaints\/([^/]+)\/(\w+)/))) {
      const c = find(m[1])
      if (m[2] === 'assign') { if (c.sensitive && !c.human_reviewed) fail('review_required'); move(c, 'Assigned', 'ADMIN', '', ['Verified', 'Reopened', 'Assigned', 'In Progress']); c.officer_id = b.officer_id; notify('n_assigned', c.ref, u => u.id === b.officer_id); return }
      if (b.action === 'review_ok') c.human_reviewed = true
      if (b.action === 'accept') move(c, 'Verified', 'ADMIN', b.text, ['Disputed', 'Pending Verification'])
      if (b.action === 'reinspect') move(c, 'Pending Verification', 'ADMIN', b.text, ['Disputed', 'Pending Verification'])
      if (b.action === 'uphold_false') c.verification_result = 'false_report'
      c.reports.push({ by: 'ADMIN', text: b.text, at: iso() }); return
    }
    if (p === '/admin/visibility') return void db.complaints.filter(c => b.ids.includes(c.id)).forEach(c => { c.visible = b.visible; if (b.visible) { c.public_photos = b.public_photos; if (b.public_note) c.public_note = b.public_note } audit('ADMIN', 'visibility', c.ref, { visible: b.visible }) })
    if (p === '/admin/analytics') {
      const depts = [...new Set(db.complaints.map(c => c.department))].map(d => { const r = db.complaints.filter(c => c.department === d); return { department: d, total: r.length, resolved: r.filter(c => c.status === 'Resolved').length, breached: r.filter(c => view(c).breach_risk === 'breached').length } })
      return { departments: depts, alerts: db.complaints.flatMap(c => [c.duplicate_of && { ref: c.ref, type: 'duplicate' }, c.sensitive && !c.human_reviewed && { ref: c.ref, type: 'sensitive' }].filter(Boolean)), at_risk: db.complaints.filter(c => c.status !== 'Resolved' && view(c).breach_risk !== 'low').map(c => c.ref), recurrence: [] }
    }
    if (p === '/admin/audit') return db.audit.slice(0, 300)
    if (p === '/admin/settings') { if (method === 'PUT') { db.settings = b; audit('ADMIN', 'settings') } return db.settings }
    if (p === '/admin/rewards') return db.rewards
    if (p === '/admin/rewards/approve') { if (db.rewards.some(r => r.month === b.month)) fail('already_done'); const r = board('month').find(x => x.officer_id === b.officer_id && x.eligible) ?? fail('not_eligible'); db.rewards.push({ month: b.month, officer_id: r.officer_id, name: r.name, amount: db.settings.monthly_amount }); return }
  }
  return fail('not_found')
}
