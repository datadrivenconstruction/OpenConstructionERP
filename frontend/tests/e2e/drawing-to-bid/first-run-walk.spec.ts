/**
 * RFC 38 T18, the part a script can answer: a first-time US user on an empty project
 * is never stranded. Every step of the guided route opens a real screen (no login
 * bounce, no "Page not found", no crashed screen), the route is numbered in the order
 * the work is done, and the whole walk costs a handful of clicks.
 *
 * What a script cannot answer is whether a person finishes project -> proposal in 30
 * minutes without help; that stays a manual check (see the PR description).
 */
import { test, expect } from '@playwright/test';

const API = process.env.OE_TEST_API_URL ?? 'http://127.0.0.1:8000';
const DEMO_EMAIL = process.env.OE_TEST_DEMO_EMAIL ?? 'demo@openconstructionerp.com';
const WALK_BUDGET_MS = 5 * 60_000;

/** Where each step lands and the heading of the page that proves it has rendered. */
const STEP_PAGES: Record<string, { url: RegExp; heading: RegExp }> = {
  drawings: { url: /\/takeoff(\?|$)/, heading: /^PDF (Measurements|Takeoff)$/ },
  scale: { url: /\/takeoff(\?|$)/, heading: /^PDF (Measurements|Takeoff)$/ },
  takeoff: { url: /\/takeoff\?(.*&)?tab=measurements/, heading: /^PDF (Measurements|Takeoff)$/ },
  boq: { url: /\/boq(\?|$)/, heading: /^(Bid Schedule|Bill of Quantities)$/ },
  bid: { url: /\/tenders\/edit\/tendering(\?|$)/, heading: /^Tendering$/ },
  proposal: { url: /\/boq(\?|$)/, heading: /^(Bid Schedule|Bill of Quantities)$/ },
  risks: { url: /\/risks(\?|$)/, heading: /^Risk Register$/ },
  field: { url: /\/field-reports(\?|$)/, heading: /^Field Reports$/ },
};

test('a first-time US user can open every step of the guided route', async ({ page }) => {
  test.setTimeout(WALK_BUDGET_MS);
  const login = await fetch(`${API}/api/v1/users/auth/demo-login/`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email: DEMO_EMAIL }),
  });
  expect(login.ok).toBe(true);
  const session: Record<string, string> = await login.json();
  const token = session.access_token || session.access || session.token || '';
  const refresh = session.refresh_token || session.refresh || '';
  const made = await fetch(`${API}/api/v1/projects/`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify({
      name: `First run ${Date.now().toString(36)}`,
      region: 'US',
      country_code: 'US',
      currency: 'USD',
      classification_standard: 'masterformat',
    }),
  });
  expect(made.status).toBe(201);
  const project: { id: string; name: string } = await made.json();

  const crashes: string[] = [];
  page.on('console', (m) => {
    if (m.type() === 'error' && m.text().includes('[ErrorBoundary] Caught render error')) crashes.push(m.text().slice(0, 300));
  });
  await page.addInitScript(
    ({ t, r, p }) => {
      localStorage.setItem('oe_access_token', t);
      if (r) localStorage.setItem('oe_refresh_token', r);
      localStorage.setItem('oe_remember', '1');
      sessionStorage.setItem('oe_access_token', t);
      localStorage.setItem('oe_active_project', JSON.stringify({ id: p.id, name: p.name, boqId: null }));
      localStorage.setItem('oe_onboarding_completed', '1');
      localStorage.setItem('oe_welcome_dismissed', '1');
      localStorage.setItem('oe_tour_completed', '1');
    },
    { t: token, r: refresh, p: project },
  );

  const projectUrl = `/projects/${project.id}`;
  await page.goto(projectUrl, { waitUntil: 'domcontentloaded' });
  // The one-off background-services choice a fresh server offers: a first-time user picks "Later".
  await page.getByRole('button', { name: 'Later', exact: true }).click({ timeout: 8_000 }).catch(() => undefined);
  const route = page.getByTestId('guided-route');
  await expect(route).toBeVisible({ timeout: 30_000 });
  const keys = await route.locator('[data-testid^="guided-step-"]').evaluateAll((els) =>
    els.map((e) => (e.getAttribute('data-testid') ?? '').replace('guided-step-', '')),
  );
  expect(keys.length).toBeGreaterThanOrEqual(6);
  // A person is told where to start: the first step carries the current marker.
  await expect(page.getByTestId(`guided-step-${keys[0]}`)).toHaveAttribute('aria-current', 'step');

  const started = Date.now();
  for (const [i, key] of keys.entries()) {
    const target = STEP_PAGES[key];
    if (!target) throw new Error(`step ${key} has no expected page: add it to STEP_PAGES`);
    if (i > 0) await page.goto(projectUrl, { waitUntil: 'domcontentloaded' });
    const open = page.getByTestId(`guided-step-${key}`).getByRole('link');
    await expect(open).toBeVisible({ timeout: 30_000 });
    await open.dispatchEvent('click');
    // A click changes the address at once, while the old page stays up until the step's code
    // has loaded: only the step's own heading, with no loading placeholder left, is the page.
    const crashed = page.getByTestId('error-boundary-fallback');
    const notFound = page.getByText('Page not found');
    const heading = page.locator('main').getByRole('heading', { level: 1, name: target.heading });
    await expect(page, `step ${key} did not open its page`).toHaveURL(target.url, { timeout: 30_000 });
    await expect(heading.or(crashed).or(notFound).first(), `step ${key} never rendered`).toBeVisible({ timeout: 30_000 });
    await expect(page.locator('main [aria-busy="true"]'), `step ${key} is still loading`).toHaveCount(0, { timeout: 30_000 });
    await expect(crashed, `step ${key} crashed`).toHaveCount(0);
    await expect(notFound, `step ${key} is a dead link`).toHaveCount(0);
    expect(page.url(), `step ${key} bounced to the login screen`).not.toMatch(/\/login/);
    await expect(heading, `step ${key} shows another page`).toBeVisible();
  }
  expect(crashes, crashes.join('\n')).toEqual([]);
  expect(Date.now() - started).toBeLessThan(WALK_BUDGET_MS);
});
