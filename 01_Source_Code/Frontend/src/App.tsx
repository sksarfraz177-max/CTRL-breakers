import { useEffect, useState } from 'react'
import {
  Activity,
  BarChart3,
  CheckCircle2,
  Clock,
  FileText,
  Globe,
  Menu,
  Mic,
  Moon,
  ShieldCheck,
  Sparkles,
  Sun,
  Users,
  X,
} from 'lucide-react'
import { DEMO } from './api'
import { DonutChart } from './Charts'
import { PublicCards, PublicPage, Register } from './Citizen'
import { CitizenAuth } from './CitizenAuth'
import { useT, type Lang } from './i18n'
import { Staff } from './Staff'
import { store } from './store'
import { Chat, JanSetuMark, Stat, useLoad } from './ui'
import './App.css'

const PAGES = ['register', 'citizen', 'public', 'assistant', 'staff']

function Home({ go }: { go: (p: string) => void }) {
  const { t } = useT()
  const stats = useLoad('/public/stats').data
  const list = useLoad<{ status: string; category?: string }[]>('/public/complaints').data ?? []
  const catCounts = Object.entries(
    list.reduce<Record<string, number>>((acc, item) => {
      if (item.category) acc[item.category] = (acc[item.category] ?? 0) + 1
      return acc
    }, {}),
  ).map(([k, v]) => ({ label: t(`c.${k}`), value: v }))
  const steps = [
    { Icon: FileText, key: 'step1' },
    { Icon: Users, key: 'step2' },
    { Icon: ShieldCheck, key: 'step3' },
    { Icon: CheckCircle2, key: 'step4' },
  ]
  return (
    <main>
      <section className="hero">
        <div className="hero-inner">
          <div className="hero-eyebrow"><Sparkles size={14} /> {t('aiPowered')}</div>
          <h1>{t('heroTitle')}</h1>
          <p className="hero-lead">{t('heroText')}</p>
          <div className="row center">
            <button className="btn accent big-btn" onClick={() => go('register')}><Mic size={18} /> {t('voice')}</button>
            <button className="btn primary big-btn" onClick={() => go('register')}><FileText size={18} /> {t('register')}</button>
            <button className="btn big-btn" onClick={() => go('citizen')}><Users size={18} /> {t('citizen')}</button>
          </div>
          <div className="hero-trust"><ShieldCheck size={16} /> <span>{t('noAccount')} · {t('trustLine')}</span></div>
        </div>
      </section>

      <div className="page">
        {stats && (
          <>
            <div className="grid stats">
              <Stat label={t('total')} value={stats.total} icon={<BarChart3 size={18} />} tone="navy" />
              <Stat label={t('pending')} value={stats.pending} icon={<Clock size={18} />} tone="amber" />
              <Stat label={t('inProgress')} value={stats.in_progress} icon={<Activity size={18} />} tone="navy" />
              <Stat label={t('resolved')} value={stats.resolved} icon={<CheckCircle2 size={18} />} tone="teal" />
            </div>
            {stats.total > 0 && (
              <div className="chart-grid">
                <DonutChart
                  title={t('chart.statusDist')}
                  data={[
                    { label: t('pending'), value: stats.pending, color: '#d97706' },
                    { label: t('inProgress'), value: stats.in_progress, color: '#2563eb' },
                    { label: t('resolved'), value: stats.resolved, color: '#0d9488' },
                  ]}
                />
                <DonutChart title={t('chart.categoryDist')} data={catCounts} />
              </div>
            )}
          </>
        )}

        <section className="section-block">
          <div className="section-head"><h2>{t('how')}</h2></div>
          <div className="home-process-bar">
            {steps.map(({ Icon, key }, i) => (
              <div className="card step-card" key={key}>
                <div className="step-top">
                  <span className="step-num">{i + 1}</span>
                  <Icon size={20} className="step-ico" />
                </div>
                <h3>{t(key)}</h3>
              </div>
            ))}
          </div>
        </section>

        <section className="section-block">
          <div className="section-head"><h2>{t('languages')}</h2></div>
          <div className="lang-chips">
            <span className="lang-chip">English <span>EN</span></span>
            <span className="lang-chip">हिन्दी <span>HI</span></span>
            <span className="lang-chip">मराठी <span>MR</span></span>
          </div>
        </section>

        <section className="section-block">
          <div className="section-head">
            <h2>{t('latest')}</h2>
            <button className="btn sm" onClick={() => go('public')}>{t('public')}</button>
          </div>
          <PublicCards rows={list.slice(0, 3) as never[]} />
        </section>

        <section className="section-block">
          <div className="section-head"><h2>{t('recent')}</h2></div>
          <PublicCards rows={list.filter(c => c.status === 'Resolved').slice(0, 3) as never[]} />
        </section>
      </div>
    </main>
  )
}

export default function App() {
  const { t, lang, setLang } = useT()
  const read = () => {
    if (location.hash === '#/track') return 'citizen'
    return PAGES.find(p => location.hash === `#/${p}`) ?? ''
  }
  const [page, setPage] = useState(read)
  const [citizenAuthView, setCitizenAuthView] = useState<'login' | 'register'>('login')
  const [dark, setDark] = useState(() => store.get('theme') === 'dark')
  const [menuOpen, setMenuOpen] = useState(false)
  useEffect(() => {
    const on = () => {
      const next = read()
      setPage(next)
      if (next !== 'staff') window.scrollTo({ top: 0, left: 0, behavior: 'auto' })
    }
    addEventListener('hashchange', on)
    return () => removeEventListener('hashchange', on)
  }, [])
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? 'dark' : 'light'
    store.set('theme', dark ? 'dark' : 'light')
  }, [dark])
  const go = (p: string) => {
    setPage(p)
    setMenuOpen(false)
    if (p !== 'staff') window.scrollTo({ top: 0, left: 0, behavior: 'auto' })
    try { location.hash = `/${p}` } catch { /* sandboxed preview */ }
  }
  return (
    <>
      {DEMO && <div className="banner">{t('demoBanner')}</div>}
      <header className="site-header">
        <button className="brand" onClick={() => go('')}>
          <span className="brand-mark"><JanSetuMark size={22} /></span>
          <span><b>{t('brand')}</b><small>{t('tagline')}</small></span>
        </button>

        <nav className={`top-nav ${menuOpen ? 'open' : ''}`} aria-label="Main">
          {['', ...PAGES].map(p => (
            <button
              key={p}
              className={p === 'staff' ? 'staff-cta' : page === p ? 'on' : ''}
              onClick={() => go(p)}
            >
              {t(p === '' ? 'home' : p === 'staff' ? 'staffLogin' : p)}
            </button>
          ))}
        </nav>

        <div className="header-controls">
          <div className="lang-wrap">
            <Globe size={15} />
            <select aria-label="language" value={lang} onChange={e => setLang(e.target.value as Lang)}>
              <option value="en">English</option>
              <option value="hi">हिन्दी</option>
              <option value="mr">मराठी</option>
            </select>
          </div>
          <button className="icon-btn" aria-label={t('theme')} title={t('theme')} onClick={() => setDark(!dark)}>
            {dark ? <Sun size={16} /> : <Moon size={16} />}
          </button>
          <button className="icon-btn mobile-menu-btn" aria-label={t('menu')} onClick={() => setMenuOpen(!menuOpen)}>
            {menuOpen ? <X size={18} /> : <Menu size={18} />}
          </button>
        </div>
      </header>

      {/* Staff stays mounted so a login survives switching pages. */}
      <div hidden={page !== 'staff'} style={{ flex: page === 'staff' ? 1 : undefined, display: page === 'staff' ? 'flex' : undefined, flexDirection: 'column' }}>
        <Staff />
      </div>
      {page === '' && <Home go={go} />}
      {page === 'register' && <Register onOpenAuth={(mode) => { setCitizenAuthView(mode); go('citizen') }} />}
      {page === 'citizen' && <CitizenAuth key={citizenAuthView} initialView={citizenAuthView} onFileComplaint={() => go('register')} />}
      {page === 'public' && <PublicPage />}
      {page === 'assistant' && <main className="page narrow"><Chat path="/ai/citizen" /></main>}

      <footer className="site-footer">
        <div className="footer-inner">
          <span>© 2026 {t('brand')} · {t('footer')}</span>
          <span>{t('aiPowered')}</span>
        </div>
      </footer>
    </>
  )
}
