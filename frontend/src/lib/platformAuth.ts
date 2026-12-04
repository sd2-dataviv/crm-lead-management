/**
 * WorkflowHub sign-in (adapted from the platform's `platformAuth.js`).
 *
 * The platform's gate adds `window.__wfhSso` to the page. It hands over the
 * signed-in user's platform token: from `#sso_token` on the first visit, from
 * the gate's cookie after that. The token is checked by OUR backend against the
 * platform's auth service, then sent on every API call as a Bearer token. The
 * browser never asserts who the user is.
 *
 * Opened outside the platform there is no token: the backend's dev mode signs
 * in without one, and otherwise the app shows a platform email + password form.
 */

const KEY = 'crm_platform_token'
/** The platform login the user signed out of, so it is not silently reused. */
const SIGNED_OUT = 'crm_platform_signed_out'
let memory: string | null = null // used when localStorage is blocked

declare global {
  interface Window {
    __wfhSso?: { token?: () => Promise<string | null> | string | null }
    __wfhSsoToken?: string | null
  }
}

/** Last 24 characters only — never keep a whole token where it is not needed. */
const mark = (t: string | null) => (t ? t.slice(-24) : null)

function ls(key: string, value?: string | null): string | null {
  try {
    if (value === undefined) return localStorage.getItem(key)
    if (value) localStorage.setItem(key, value)
    else localStorage.removeItem(key)
  } catch {
    /* storage blocked (private mode, iframe) — fall back to memory */
  }
  return null
}

export function storedToken(): string | null {
  return ls(KEY) ?? memory
}

function store(token: string | null) {
  memory = token
  ls(KEY, token)
}

/** The token of whoever is signed in to the platform right now, or null. */
async function platformToken(): Promise<string | null> {
  const host = window.__wfhSso
  if (host && typeof host.token === 'function') {
    try {
      const t = await host.token()
      if (t) return t
    } catch {
      /* the helper could not read its cookie — try the other sources */
    }
  }
  if (window.__wfhSsoToken) return window.__wfhSsoToken
  const m = (location.hash || '').match(/[#&]sso_token=([^&]+)/)
  return m ? decodeURIComponent(m[1]) : null
}

function dropTokenFromUrl() {
  if (!location.hash.includes('sso_token=')) return
  const hash = location.hash.replace(/[#&]sso_token=[^&]*/, '')
  try {
    history.replaceState(null, '', location.pathname + location.search + (hash && hash !== '#' ? hash : ''))
  } catch {
    /* the token stays visible, but sign-in still works */
  }
}

/** 'ready': ask /auth/me who we are. 'needs-login': show the sign-in form. */
export type SignInResult = 'ready' | 'needs-login'

/**
 * Exchange whatever platform identity is available for a CRM session.
 * Follows the platform: a new login or another user means a new token.
 * `force` is used after a 401, when our stored token was just refused.
 */
export async function signIn({ force = false } = {}): Promise<SignInResult> {
  if (force) {
    if (window.__wfhSsoToken === storedToken()) window.__wfhSsoToken = null
    store(null)
  }
  const token = await platformToken()
  if (!token || token === storedToken()) return 'ready'
  if (!force && mark(token) === ls(SIGNED_OUT)) return 'needs-login' // signed out of THIS login

  const res = await fetch('/api/auth/platform-session', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token }),
  })
  dropTokenFromUrl()
  if (!res.ok) {
    console.warn('[auth] platform sign-in refused:', res.status)
    return 'needs-login'
  }
  const data = await res.json()
  store(data.access_token)
  ls(SIGNED_OUT, null)
  return 'ready'
}

/** The fallback form: the user's PLATFORM email and password. */
export async function passwordLogin(email: string, password: string): Promise<void> {
  const res = await fetch('/api/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password }),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Sign-in failed')
  store(data.access_token)
  ls(SIGNED_OUT, null)
}

/** Sign out of the CRM. The same platform login will not sign in again by itself. */
export async function signOut(): Promise<void> {
  ls(SIGNED_OUT, mark(await platformToken()) || mark(storedToken()) || ls(SIGNED_OUT))
  store(null)
  location.reload()
}
