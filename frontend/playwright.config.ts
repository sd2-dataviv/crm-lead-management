/**
 * Browser tests of the main journeys.
 *
 *   npm run e2e                      # uses Chromium (npx playwright install chromium)
 *   PW_CHANNEL=msedge npm run e2e    # or a browser already on this machine
 *
 * Starts its own API (dev mode, a fresh SQLite file, nothing shared with your
 * .env database) and a Vite dev server proxying to it. Tests switch between an
 * admin and a user with the dev-mode X-Dev-User header.
 */
import { defineConfig } from '@playwright/test'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const API_PORT = 8199
const FAKES_PORT = 8198
const WEB_PORT = 5199
const python = process.env.E2E_PYTHON
  ?? join('..', 'backend', '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
const database = join(tmpdir(), `crm-e2e-${process.pid}-${Date.now()}.db`).replace(/\\/g, '/')

export const ADMIN_EMAIL = 'admin@e2e.test'
export const USER_EMAIL = 'rep@e2e.test'

export default defineConfig({
  testDir: './e2e',
  // One shared database: run the journeys one after another.
  workers: 1,
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  timeout: 30_000,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: `http://localhost:${WEB_PORT}`,
    channel: process.env.PW_CHANNEL || undefined,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  webServer: [
    {
      command: `"${python}" -m uvicorn app.main:app --port ${API_PORT}`,
      cwd: '../backend',
      url: `http://127.0.0.1:${API_PORT}/health`,
      timeout: 60_000,
      reuseExistingServer: false,
      env: {
        AUTH_MODE: 'dev',
        DEV_ROLE: 'admin',
        BOOTSTRAP_EMAIL: ADMIN_EMAIL,
        BOOTSTRAP_NAME: 'E2E Admin',
        CRM_ADMIN_EMAILS: ADMIN_EMAIL,
        DATABASE_URL: `sqlite:///${database}`,
        DB_HOST: '',
        INTAKE_TOKEN: '',
        BACKUP_DIR: join(tmpdir(), 'crm-e2e-no-backups'),
        ORG_NAME: 'E2E Org',
        // Canned AI answers: the browser tests exercise the screens, not the model.
        LLM_BASE_URL: 'fake://',
        // A stand-in ai-marketing-os (e2e/fake_services.py). Manual sync
        // only, so leads never appear under the other tests unasked.
        MARKETING_OS_API_URL: `http://127.0.0.1:${FAKES_PORT}`,
        WFH_APP_KEY: 'e2e-app-key',
        MARKETING_OS_SYNC_MINUTES: '0',
        // OpenStreetMap stand-ins in the same fake server. Websites are not read
        // in the browser tests (the stand-in is not on the public internet, so
        // it would rightly be refused); the backend tests cover website reading.
        NOMINATIM_URL: `http://127.0.0.1:${FAKES_PORT}/nominatim`,
        OVERPASS_URL: `http://127.0.0.1:${FAKES_PORT}/overpass`,
        SEARXNG_URL: `http://127.0.0.1:${FAKES_PORT}/searxng`,
        DISCOVERY_FETCH_WEBSITES: 'false',
        DISCOVERY_DELAY_SECONDS: '0',
      },
    },
    {
      command: `"${python}" -I e2e/fake_services.py ${FAKES_PORT}`,
      url: `http://127.0.0.1:${FAKES_PORT}/health`,
      timeout: 30_000,
      reuseExistingServer: false,
    },
    {
      command: `npx vite --port ${WEB_PORT} --strictPort`,
      url: `http://localhost:${WEB_PORT}`,
      timeout: 60_000,
      reuseExistingServer: false,
      env: { VITE_PROXY_TARGET: `http://127.0.0.1:${API_PORT}` },
    },
  ],
})
