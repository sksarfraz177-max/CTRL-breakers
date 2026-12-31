/* eslint-disable react-refresh/only-export-components */
import { createContext, useContext, useEffect, useState, type Context, type ReactNode } from 'react'
import en from './i18n/en.json'
import { store } from './store'

export type Lang = 'en' | 'hi' | 'mr'
const enDict: Record<string, string> = en
const cache: Partial<Record<Lang, Record<string, string>>> = { en: enDict }
const loaders: Partial<Record<Lang, () => Promise<{ default: Record<string, string> }>>> = {
  hi: () => import('./i18n/hi.json'),
  mr: () => import('./i18n/mr.json'),
}

type Ctx = { lang: Lang; setLang: (l: Lang) => void; t: (k: string) => string; when: (d?: string | null) => string }

const formatWhen = (lang: Lang, d?: string | null) =>
  d ? new Date(/Z|[+-]\d\d:\d\d$/.test(d) ? d : d + 'Z').toLocaleString(`${lang}-IN`, { dateStyle: 'medium', timeStyle: 'short' }) : '—'

const DEFAULT_CTX: Ctx = {
  lang: 'en',
  setLang: () => {},
  t: (k: string) => enDict[k] ?? k.replace(/^\w+\./, ''),
  when: (d?: string | null) => formatWhen('en', d),
}

// Share a single Context instance across Vite HMR and lazy-loaded chunks so useT()
// never splits across duplicate module instances.
const globalRef = globalThis as typeof globalThis & { __loksphereI18nContext?: Context<Ctx> }
const I18n: Context<Ctx> = globalRef.__loksphereI18nContext ?? createContext<Ctx>(DEFAULT_CTX)
globalRef.__loksphereI18nContext = I18n

export const useT = (): Ctx => useContext(I18n) ?? DEFAULT_CTX

export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLang] = useState<Lang>(() => (store.get('lang') as Lang) || 'en')
  const [, setVersion] = useState(0)

  useEffect(() => {
    store.set('lang', lang)
    document.documentElement.lang = lang
    if (!cache[lang] && loaders[lang]) {
      let live = true
      loaders[lang]!().then(mod => {
        cache[lang] = mod.default
        if (live) setVersion(v => v + 1)
      }).catch(() => {})
      return () => { live = false }
    }
  }, [lang])

  const active = cache[lang] ?? enDict
  const t = (k: string) => active[k] ?? enDict[k] ?? k.replace(/^\w+\./, '')
  // Server times are UTC without a suffix.
  const when = (d?: string | null) => formatWhen(lang, d)
  return <I18n.Provider value={{ lang, setLang, t, when }}>{children}</I18n.Provider>
}
