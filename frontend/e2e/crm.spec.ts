import { expect, test, type APIRequestContext, type Page } from '@playwright/test'

const ADMIN = 'admin@e2e.test'
const USER = 'rep@e2e.test'
const API = 'http://127.0.0.1:8199/api/v1'

/** Every browser request goes out as this person (dev mode only). */
async function actAs(page: Page, email: string) {
  await page.addInitScript((who) => localStorage.setItem('crm_dev_user', who), email)
}

const unique = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`

async function createLead(request: APIRequestContext, as: string, fields: Record<string, unknown>) {
  const res = await request.post(`${API}/leads`, { data: fields, headers: { 'X-Dev-User': as } })
  expect(res.status(), await res.text()).toBe(201)
  return res.json()
}

test('an admin adds a lead and works it through the funnel', async ({ page }) => {
  await actAs(page, ADMIN)
  const name = `Asha ${unique()}`
  await page.goto('/leads')
  await page.getByRole('button', { name: 'Add lead' }).first().click()
  await page.locator('#n_name').fill(name)
  await page.locator('#n_email').fill(`${unique()}@example.com`)
  await page.locator('#n_interest').fill('Corporate training')
  await page.getByRole('dialog').getByRole('button', { name: 'Add lead' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  await page.getByText(name).click()
  const dialog = page.getByRole('dialog', { name })
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: 'Qualify' }).click()
  await expect(dialog.getByText('Qualified by E2E Admin')).toBeVisible()

  await dialog.getByRole('button', { name: 'Call' }).click()
  await dialog.getByLabel('Activity details').fill('Discussed batch dates')
  await dialog.getByRole('button', { name: 'Add to timeline' }).click()
  await expect(dialog.getByText('Discussed batch dates')).toBeVisible()

  await dialog.getByRole('button', { name: 'Mark contacted' }).click()
  await dialog.getByRole('button', { name: 'Mark lost' }).click()
  await dialog.locator('#l_reason').fill('Chose a competitor')
  await dialog.getByRole('button', { name: 'Confirm' }).click()
  await expect(dialog.getByText('Lost because:')).toBeVisible()
})

test('a user sees only their own leads and no admin controls', async ({ page, request }) => {
  const theirs = await createLead(request, USER, { name: `Mine ${unique()}` })
  const other = await createLead(request, ADMIN, { name: `Not yours ${unique()}` })

  await actAs(page, USER)
  await page.goto('/leads')
  await expect(page.getByText(theirs.name)).toBeVisible()
  await expect(page.getByText(other.name)).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Export' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Import' })).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Settings' })).toHaveCount(0)

  await page.getByText(theirs.name).click()
  const dialog = page.getByRole('dialog', { name: theirs.name })
  await expect(dialog.locator('#l_owner')).toHaveCount(0)  // read-only for users
  await expect(dialog.getByRole('button', { name: 'Delete' })).toHaveCount(0)
  await expect(dialog.getByRole('button', { name: /Erase/ })).toHaveCount(0)

  await page.goto('/settings')
  await expect(page).toHaveURL(/\/$/)  // admin pages send users home
})

test('an intake key pushes leads until it is revoked', async ({ page, request }) => {
  await actAs(page, ADMIN)
  await page.goto('/settings')
  const source = `web form ${unique()}`
  await page.getByLabel('New key name').fill(source)
  await page.getByRole('button', { name: 'New key' }).click()
  const key = await page.getByTestId('new-intake-key').inputValue()
  expect(key).toMatch(/^crmik_/)
  await page.getByRole('button', { name: 'I have saved it' }).click()

  const ref = `e2e:${unique()}`
  const push = () => request.post(`${API}/intake/leads`, {
    headers: { 'X-Intake-Token': key },
    data: { items: [{ external_ref: ref, name: `Intake ${ref}`, kind: 'web_form', score: 90, category: 'lead' }] },
  })
  const first = await push()
  expect(first.status()).toBe(200)
  expect((await first.json()).created).toBe(1)

  await page.goto('/leads')
  await expect(page.getByText(`Intake ${ref}`)).toBeVisible()

  await page.goto('/settings')
  page.once('dialog', (d) => d.accept())
  await page.getByRole('row', { name: new RegExp(source) }).getByRole('button', { name: 'Revoke' }).click()
  await expect(page.getByRole('row', { name: new RegExp(source) }).getByText('revoked')).toBeVisible()
  expect((await push()).status()).toBe(401)
})

test('erasing a lead removes it and keeps them from being added back', async ({ page, request }) => {
  const email = `${unique()}@example.com`
  const lead = await createLead(request, ADMIN, { name: `Erase me ${unique()}`, email })

  await actAs(page, ADMIN)
  await page.goto(`/leads?lead=${lead.id}`)
  const dialog = page.getByRole('dialog', { name: lead.name })
  await dialog.getByRole('button', { name: /Erase/ }).click()
  const confirm = page.getByRole('dialog', { name: `Erase ${lead.name}?` })
  await confirm.locator('#e_reason').fill('Asked by email')
  await confirm.getByRole('button', { name: 'Erase' }).click()
  await expect(page.getByText(`${lead.name}'s data was erased.`)).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  const again = await request.post(`${API}/leads`, { data: { name: 'Again', email }, headers: { 'X-Dev-User': ADMIN } })
  expect(again.status()).toBe(422)

  await page.goto('/audit')
  await expect(page.getByText(`Erased lead #${lead.id} at the person's request`)).toBeVisible()
  await expect(page.getByText('Reason: Asked by email')).toBeVisible()
})

test('consent withdrawn shows a do-not-contact warning', async ({ page, request }) => {
  const lead = await createLead(request, ADMIN, { name: `Consent ${unique()}` })
  await actAs(page, ADMIN)
  await page.goto(`/leads?lead=${lead.id}`)
  const dialog = page.getByRole('dialog', { name: lead.name })
  await dialog.locator('#l_consent').selectOption('withdrawn')
  await dialog.locator('#l_consent_note').fill('Asked us to stop calling')
  await dialog.getByRole('button', { name: 'Save changes' }).click()
  await expect(dialog.getByText('Do not contact.')).toBeVisible()
  await expect(dialog.getByText('Consent withdrawn. Asked us to stop calling')).toBeVisible()
})

test('dragging a card on the pipeline moves the lead', async ({ page, request }) => {
  const lead = await createLead(request, ADMIN, { name: `Drag ${unique()}` })
  await actAs(page, ADMIN)
  await page.goto('/pipeline')
  const card = page.getByRole('button', { name: new RegExp(lead.name) })
  await card.dragTo(page.getByRole('region', { name: 'Qualified', exact: true }))
  await expect(page.getByText(`${lead.name} moved to Qualified.`)).toBeVisible()
  await expect(page.getByRole('region', { name: 'Qualified', exact: true }).getByText(lead.name)).toBeVisible()
})

test('the system page reports health', async ({ page }) => {
  await actAs(page, ADMIN)
  await page.goto('/system')
  await expect(page.getByRole('heading', { name: /Health:/ })).toBeVisible()
  await expect(page.getByText('Database schema')).toBeVisible()
  await expect(page.getByText('Not checked: Backups run in the Docker stack')).toBeVisible()
})

/* --------------------------------------------- AI assistant (canned answers) */
test('the assistant scores, summarises and drafts; a person sends', async ({ page, request }) => {
  const first = `Meera${unique()}`
  const lead = await createLead(request, ADMIN, {
    name: `${first} Pillai`, email: `${unique()}@example.com`, message: 'What does the weekend batch cost?',
  })
  await actAs(page, ADMIN)
  await page.goto(`/leads?lead=${lead.id}`)
  const dialog = page.getByRole('dialog', { name: lead.name })
  // Scored in the background after it was added; the window picks it up.
  await expect(dialog.getByText(/Why it scored 64/)).toBeVisible({ timeout: 15_000 })
  await expect(dialog.getByText(/\(AI/)).toBeVisible()

  await dialog.getByRole('button', { name: 'Summarise' }).click()
  await expect(dialog.getByTestId('ai-summary')).toContainText('waiting to hear back')

  await dialog.getByRole('button', { name: 'Draft follow-up' }).click()
  await dialog.getByLabel('What the message should do').fill('Offer a call')
  await dialog.getByRole('button', { name: 'Write draft' }).click()
  const draft = dialog.getByTestId('ai-draft')
  await expect(draft.getByLabel('Message')).toHaveValue(new RegExp(`^Hi ${first},`))
  await expect(draft.getByRole('link', { name: 'Open in email' })).toHaveAttribute('href', /^mailto:/)
  await draft.getByLabel('Message').fill(`Hi ${first}, the weekend batch is [price]. Call on Friday?`)
  await draft.getByRole('button', { name: 'Mark as sent' }).click()
  await expect(dialog.getByTestId('ai-draft')).toHaveCount(0)
  await expect(dialog.getByText(`Hi ${first}, the weekend batch is [price]. Call on Friday?`)).toBeVisible()
})

test('a question in plain English becomes list filters', async ({ page }) => {
  await actAs(page, ADMIN)
  await page.goto('/leads')
  await page.getByLabel('Ask about your leads').fill('my best open leads')
  await page.getByRole('button', { name: 'Ask' }).click()
  await expect(page.getByText('Open leads scoring 60 or more, best first.')).toBeVisible()
  await expect(page.getByText('Score 60+')).toBeVisible()
  await expect(page.getByText('Open leads', { exact: true })).toBeVisible()
  await expect(page).toHaveURL(/min_score=60/)
  await page.getByRole('button', { name: 'Clear', exact: true }).click()
  await expect(page.getByText('Score 60+')).toHaveCount(0)
})

test('a user sees no AI admin page; an admin does', async ({ page }) => {
  await actAs(page, USER)
  await page.goto('/leads')
  await expect(page.getByRole('link', { name: 'AI assistant' })).toHaveCount(0)
  await actAs(page, ADMIN)
  await page.goto('/ai')
  await expect(page.getByRole('heading', { name: 'AI assistant' })).toBeVisible()
  await expect(page.getByText(/Server reachable/)).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Recent jobs' })).toBeVisible()
})

/* ------------------------------------------- tasks, bulk actions, reports */
test('a task added on a lead shows on the Tasks page and can be ticked off', async ({ page, request }) => {
  const lead = await createLead(request, USER, { name: `Tasked ${unique()}` })
  await actAs(page, USER)
  await page.goto(`/leads?lead=${lead.id}`)
  const dialog = page.getByRole('dialog', { name: lead.name })
  const tasks = dialog.getByTestId('lead-tasks')
  await tasks.getByRole('button', { name: 'Add task' }).click()
  await tasks.getByLabel('Task', { exact: true }).fill('Send the brochure')
  await tasks.getByLabel('Due date').fill(new Date().toISOString().slice(0, 10))
  await tasks.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(tasks.getByText('Send the brochure')).toBeVisible()
  await expect(tasks.getByText('Due today')).toBeVisible()
  await expect(dialog.getByText(/^Task added: Send the brochure/)).toBeVisible()
  await dialog.getByRole('button', { name: 'Close' }).click()

  await page.goto('/tasks?view=today')
  const row = page.getByTestId('task-list').locator('li', { hasText: lead.name })
  await expect(row).toContainText('Send the brochure')
  await row.getByRole('button', { name: 'Mark "Send the brochure" done' }).click()
  await expect(page.getByTestId('task-list').locator('li', { hasText: lead.name })).toHaveCount(0)
  await page.getByRole('button', { name: 'Done lately' }).click()
  await expect(page.getByTestId('task-list')).toContainText('Send the brochure')
})

test('an admin assigns and closes several leads at once', async ({ page, request }) => {
  const tag = unique()
  await request.get('http://127.0.0.1:8199/api/auth/me', { headers: { 'X-Dev-User': USER } })
  for (const n of [1, 2, 3]) await createLead(request, ADMIN, { name: `Bulk ${n} ${tag}`, company: `Co ${tag}` })
  await actAs(page, ADMIN)
  await page.goto(`/leads?q=${tag}`)
  await expect(page.getByText(`Bulk 3 ${tag}`)).toBeVisible()
  await page.getByLabel('Select every lead on this page').check()
  const bar = page.getByTestId('bulk-bar')
  await expect(bar).toContainText('3 leads selected')

  await bar.getByRole('button', { name: 'Assign' }).click()
  await bar.getByLabel('Assign to').selectOption({ label: 'Rep' })
  await bar.getByRole('button', { name: 'Apply to 3 leads' }).click()
  await expect(page.getByText('Assigned 3 leads.')).toBeVisible()
  await expect(page.locator('tbody tr', { hasText: tag }).filter({ hasText: 'Rep' })).toHaveCount(3)

  await page.getByLabel('Select every lead on this page').check()
  await bar.getByRole('button', { name: 'Move to stage' }).click()
  await bar.getByLabel('Move to').selectOption('lost')
  await bar.getByLabel(/Reason/).fill('Season ended')
  await bar.getByRole('button', { name: 'Apply to 3 leads' }).click()
  await expect(page.getByText('Moved 3 leads to Lost.')).toBeVisible()
  await expect(page.locator('tbody tr', { hasText: tag }).filter({ hasText: 'Lost' })).toHaveCount(3)
})

test('reports show trends, sources, time in stage, forecast and people', async ({ page }) => {
  await actAs(page, ADMIN)
  await page.goto('/reports')
  for (const heading of ['Leads per week', 'Won value per week', 'Sources', 'Platforms', 'Time in stage', 'Forecast', 'People']) {
    await expect(page.getByRole('heading', { name: heading, exact: true })).toBeVisible()
  }
  await expect(page.getByRole('img', { name: /Leads per week/ })).toBeVisible()
  await page.getByRole('button', { name: 'Table' }).click()
  await expect(page.getByRole('columnheader', { name: 'Week of' })).toBeVisible()
  await page.getByRole('button', { name: '12 months' }).click()
  await expect(page.getByRole('heading', { name: 'Leads per month' })).toBeVisible()
  // A user's report is about them.
  await actAs(page, USER)
  await page.goto('/reports')
  await expect(page.getByRole('heading', { name: 'You', exact: true })).toBeVisible()
})

test('an admin pulls leads across from ai-marketing-os', async ({ page }) => {
  await actAs(page, ADMIN)
  await page.goto('/settings')
  const section = page.getByTestId('marketing-os-settings')
  await expect(section.getByText('No sync yet.')).toBeVisible()
  await section.getByRole('button', { name: 'Sync now' }).click()
  await expect(page.getByText(/ai-marketing-os: 2 new leads from 2 checked/)).toBeVisible()
  await expect(section.getByText(/Last sync/)).toBeVisible()

  // They arrive with the stage and score they had, and their next action as a task.
  await page.goto('/leads?search=from marketing')
  await expect(page.getByText('Mira from marketing')).toBeVisible()
  await expect(page.getByText('Kabir from marketing')).toBeVisible()
  await page.getByText('Mira from marketing').click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('button', { name: 'Mark "Send the fee sheet" done' })).toBeVisible()
  await expect(dialog.getByText('86', { exact: true })).toBeVisible()  // its score from ai-marketing-os stands
  await expect(dialog.getByText(/Imported from ai-marketing-os/)).toBeVisible()
  await page.keyboard.press('Escape')

  // Again from the Leads page: nothing doubled.
  await page.getByRole('button', { name: 'Sync ai-marketing-os' }).click()
  await expect(page.getByText(/ai-marketing-os: 0 new leads from 2 checked/)).toBeVisible()
  await expect(page.getByText('Mira from marketing')).toHaveCount(1)
})

test('a user has no ai-marketing-os sync', async ({ page, request }) => {
  await actAs(page, USER)
  await page.goto('/leads')
  await expect(page.getByRole('heading', { name: 'Leads' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sync ai-marketing-os' })).toHaveCount(0)
  const res = await request.post(`${API}/marketing-os/sync`, { headers: { 'X-Dev-User': USER } })
  expect(res.status()).toBe(403)
})

test('an admin finds companies with the Lead Finder and accepts one as a lead', async ({ page }) => {
  await actAs(page, ADMIN)
  await page.goto('/finder')
  await page.getByRole('button', { name: 'New search' }).first().click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Name', { exact: true }).fill('Coaching in Hyderabad')
  await dialog.getByLabel('Kind of business').selectOption({ label: 'Coaching & training centres' })
  await dialog.getByLabel('Where').fill('Hyderabad')
  await dialog.getByLabel('Who is a good customer?').fill('Coaching centres for JEE and NEET with 100+ students.')
  await dialog.getByRole('button', { name: 'Add search' }).click()

  const card = page.getByTestId('finder-search').filter({ hasText: 'Coaching in Hyderabad' })
  await card.getByRole('button', { name: 'Run' }).click()
  await expect(card.getByText(/3 found, 3 new/)).toBeVisible({ timeout: 15_000 })
  await expect(card.getByText(/Web search found 1 website for 3 looked up/)).toBeVisible()
  // Rated by the (canned) AI, with its reason, and linked to OpenStreetMap.
  const row = page.getByRole('row').filter({ hasText: 'Nova JEE Academy' })
  await expect(row.getByText(/A business of the kind described/)).toBeVisible({ timeout: 15_000 })
  await expect(row.getByRole('link', { name: 'OpenStreetMap' })).toHaveAttribute('href', 'https://www.openstreetmap.org/node/7001')

  // OpenStreetMap had no website for Sunrise Tutorials; web search found its own (not the directory).
  const sunrise = page.getByRole('row').filter({ hasText: 'Sunrise Tutorials' })
  await expect(sunrise.getByRole('link', { name: 'sunrisetutorials.example' })).toHaveAttribute('href', 'https://sunrisetutorials.example')
  await expect(sunrise.getByText('found by web search')).toBeVisible()
  await expect(row.getByText('No website listed, and web search found none')).toBeVisible()

  await row.getByRole('button', { name: 'Accept' }).click()
  await expect(page.getByText('1 added to Leads.')).toBeVisible()
  await page.getByRole('button', { name: 'Dismiss Sunrise Tutorials' }).click()
  await expect(page.getByText(/1 dismissed/)).toBeVisible()
  await expect(page.getByRole('row').filter({ hasText: 'Sunrise Tutorials' })).toHaveCount(0)
  await page.getByRole('button', { name: /^Accepted/ }).click()
  await page.getByRole('row').filter({ hasText: 'Nova JEE Academy' }).getByRole('button', { name: 'Open lead' }).click()
  await expect(page.getByRole('dialog').getByText(/Found by the Lead Finder/).first()).toBeVisible()
  await page.keyboard.press('Escape')

  await page.goto('/leads?search=Nova JEE')
  await expect(page.getByText('Nova JEE Academy').first()).toBeVisible()
})

test('a user reviews prospects but cannot set up searches', async ({ page }) => {
  await actAs(page, USER)
  await page.goto('/finder')
  await expect(page.getByRole('heading', { name: 'Lead Finder' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'New search' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /Run/ })).toHaveCount(0)
})
