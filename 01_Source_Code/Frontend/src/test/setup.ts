import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, beforeEach, vi } from 'vitest'
import { setToken } from '../api'

// jsdom does not implement window.scrollTo.
Object.defineProperty(window, 'scrollTo', {
  value: vi.fn(),
  writable: true,
})

beforeEach(() => {
  setToken('')
  localStorage.clear()
  location.hash = ''
})

afterEach(() => {
  cleanup()
  setToken('')
  localStorage.clear()
  vi.restoreAllMocks()
})
