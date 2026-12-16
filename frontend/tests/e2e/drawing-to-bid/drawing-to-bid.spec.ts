/**
 * RFC 38 T15: the drawing-to-bid path, end to end, on an imperial project.
 *
 *   project (US, imperial) -> plan PDF -> 1/4" = 1'-0" -> rectangle in sq ft
 *   -> bill position in ft2 -> price -> subcontractor price written back
 *   -> client offer -> accept -> hand-over -> document chat from the bill.
 *
 * Data steps go through the REST API so the numbers can be asserted exactly; the
 * screens a new user steers by (guided route, bill, document chat) are driven in
 * the browser. A drawn rectangle is 20 ft x 15 ft on a 1/4" = 1'-0" sheet, so the
 * area must come back as 300 sq ft: tightly against the stored points, and against
 * the 300 SF the sheet itself states.
 *
 * Runs from playwright.drawing-to-bid.config.ts against a running single-server
 * build (OE_TEST_BASE_URL / OE_TEST_API_URL), the way e2e-cross-os.yml starts one.
 * It creates its own project and never skips for missing seed data.
 */
import { test, expect, type Page } from '@playwright/test';
import {
  buildPlanPdf,
  DRIVEWAY_PT,
  DRIVEWAY_SQFT,
  PPU_QUARTER_INCH,
  SQ_FT_IN_SQ_M,
} from './plan-pdf';

const API = process.env.OE_TEST_API_URL ?? 'http://127.0.0.1:8000';
const DEMO_EMAIL = process.env.OE_TEST_DEMO_EMAIL ?? 'demo@openconstructionerp.com';
const RUN = `${Date.now().toString(36)}`;

interface Session {
  token: string;
  refresh: string;
}

const state: {
  session: Session;
  projectId: string;
  documentId: string;
  measurementId: string;
  boqId: string;
  positionId: string;
  packageId: string;
  bidId: string;
  offerId: string;
} = {} as never;

async function api<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${API}/api/v1${path}`, {
    method,
    headers: {
      Authorization: `Bearer ${state.session.token}`,
      Accept: 'application/json',
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  if (!res.ok) throw new Error(`${method} ${path} -> ${res.status} ${text.slice(0, 300)}`);
  return (text ? JSON.parse(text) : null) as T;
}

async function openWithSession(page: Page, path: string): Promise<void> {
  await page.addInitScript(
    ({ token, refresh, project }) => {
      localStorage.setItem('oe_access_token', token);
      if (refresh) localStorage.setItem('oe_refresh_token', refresh);
      localStorage.setItem('oe_remember', '1');
      sessionStorage.setItem('oe_access_token', token);
      if (refresh) sessionStorage.setItem('oe_refresh_token', refresh);
      localStorage.setItem('oe_active_project', JSON.stringify({ id: project.id, name: project.name, boqId: null }));
      // Quiet the first-run overlays; the guided route is a page, not an overlay.
      localStorage.setItem('oe_onboarding_completed', '1');
      localStorage.setItem('oe_welcome_dismissed', '1');
      localStorage.setItem('oe_tour_completed', '1');
    },
    {
      token: state.session.token,
      refresh: state.session.refresh,
      project: { id: state.projectId, name: `Maple Court yard ${RUN}` },
    },
  );
  await page.goto(path, { waitUntil: 'domcontentloaded' });
}

const sqFt = (squareMetres: number): number => squareMetres / SQ_FT_IN_SQ_M;

test.describe.configure({ mode: 'serial' });

test.describe('RFC 38 T15: drawing to bid on an imperial project', () => {
  test.beforeAll(async () => {
    const res = await fetch(`${API}/api/v1/users/auth/demo-login/`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: DEMO_EMAIL }),
    });
    if (!res.ok) throw new Error(`demo-login failed: ${res.status} ${await res.text()}`);
    const j: Record<string, string> = await res.json();
    state.session = { token: j.access_token || j.access || j.token || '', refresh: j.refresh_token || j.refresh || '' };
    if (!state.session.token) throw new Error('demo-login returned no token');
  });

  test('a new imperial project opens on the guided route, drawing first, bid last', async ({ page }) => {
    const project = await api('POST', '/projects/', {
      name: `Maple Court yard ${RUN}`,
      region: 'US',
      country_code: 'US',
      currency: 'USD',
      classification_standard: 'masterformat',
    });
    state.projectId = project.id;
    // No unit system was asked for: a US project starts in feet and inches (R1).
    expect((await api('GET', `/projects/${state.projectId}`)).metadata.unit_system).toBe('imperial');

    // A second, empty project for the first-run view: the server keeps a project's
    // module-presence answer for 60 s, so the project that is about to receive data
    // must not be opened before it has some.
    const fresh = await api('POST', '/projects/', { name: `Maple Court first run ${RUN}`, region: 'US', currency: 'USD', unit_system: 'imperial' });
    await openWithSession(page, `/projects/${fresh.id}`);
    const route = page.getByTestId('guided-route');
    await expect(route).toBeVisible({ timeout: 30_000 });
    const keys = await route.locator('[data-testid^="guided-step-"]').evaluateAll((els) =>
      els.map((e) => (e.getAttribute('data-testid') ?? '').replace('guided-step-', '')),
    );
    expect(keys.slice(0, 6)).toEqual(['drawings', 'scale', 'takeoff', 'boq', 'bid', 'proposal']);
    await expect(page.getByTestId('guided-step-drawings')).toHaveAttribute('data-status', 'todo');
  });

  test('the plan is read as 1/4" = 1\'-0" and calibrated; a 20 x 15 ft rectangle measures 300 sq ft', async () => {
    const form = new FormData();
    form.append('file', new Blob([new Uint8Array(buildPlanPdf())], { type: 'application/pdf' }), 'driveway-plan.pdf');
    const up = await fetch(`${API}/api/v1/takeoff/documents/upload/?project_id=${state.projectId}`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${state.session.token}` },
      body: form,
    });
    expect(up.status).toBe(201);
    state.documentId = (await up.json()).id;

    // The title block text is proposed as the scale, so nobody types it in by hand.
    const detected = await api('GET', `/takeoff/documents/${state.documentId}/detect-scale/`);
    expect(detected.best.ratio).toBe(48);

    const calibrate = async (ppu: number) =>
      api('PATCH', `/takeoff/documents/${state.documentId}/page-scales/`, {
        page_scales: {
          byPage: { '1': { pixelsPerUnit: ppu, unitLabel: 'm' } },
          defaultScale: { pixelsPerUnit: 100, unitLabel: 'm' },
        },
      });
    await calibrate(PPU_QUARTER_INCH);

    const { x, y, w, h } = DRIVEWAY_PT;
    const points = [
      { x, y },
      { x: x + w, y },
      { x: x + w, y: y + h },
      { x, y: y + h },
    ];
    const created = await api('POST', '/takeoff/measurements/', {
      project_id: state.projectId,
      document_id: state.documentId,
      page: 1,
      type: 'area',
      annotation: 'Driveway',
      measurement_unit: 'm2',
      points,
    });
    state.measurementId = created.id;
    // Against the shoelace sum of the stored points, then against the area the sheet states.
    expect(sqFt(created.measurement_value)).toBeCloseTo(DRIVEWAY_SQFT, 1);
    expect(Math.abs(sqFt(created.measurement_value) - 300) / 300).toBeLessThan(0.001);

    // Reload three times, change the scale, put it back: the stored value never drifts (T4).
    const stored = async (): Promise<number> =>
      (await api('GET', `/takeoff/measurements/${state.measurementId}`)).measurement_value;
    const first = await stored();
    for (let i = 0; i < 3; i++) expect(await stored()).toBe(first);
    await calibrate(PPU_QUARTER_INCH * 2);
    expect(await stored()).toBeCloseTo(first / 4, 6);
    await calibrate(PPU_QUARTER_INCH);
    expect(await stored()).toBeCloseTo(first, 6);
  });

  test('the measurement becomes a bill position in sq ft and is priced', async () => {
    const boq = await api('POST', '/boq/boqs/', { project_id: state.projectId, name: `Yard estimate ${RUN}` });
    state.boqId = boq.id;
    const pos = await api('POST', `/takeoff/measurements/${state.measurementId}/create-boq-position/`, {
      boq_id: state.boqId,
      unit: 'ft2',
      unit_rate: '12.50',
    });
    state.positionId = pos.position_id;
    expect(pos.unit).toBe('ft2');
    expect(Math.abs(pos.quantity - 300) / 300).toBeLessThan(0.001);

    const row = await api('GET', `/boq/positions/${state.positionId}`);
    expect(Number(row.unit_rate)).toBe(12.5);
    expect(Number(row.total)).toBeCloseTo(pos.quantity * 12.5, 2);

    const link = await api('GET', `/takeoff/measurements/${state.measurementId}`);
    expect(link.linked_boq_position_id).toBe(state.positionId);
  });

  test('a subcontractor price comes back into the bill', async () => {
    const pkg = await api('POST', '/tendering/packages/from-boq/', {
      project_id: state.projectId,
      boq_id: state.boqId,
      package_name: 'Driveway concrete',
    });
    state.packageId = pkg.id;
    const bid = await api('POST', `/tendering/packages/${state.packageId}/bids/`, {
      company_name: `Brightfield Concrete ${RUN}`,
      currency: 'USD',
      status: 'submitted',
      total_amount: '3300',
      line_items: [
        { position_id: state.positionId, description: 'Driveway', unit: 'ft2', quantity: 300, unit_rate: '11.00', total: 3300 },
      ],
    });
    state.bidId = bid.id;
    await api('PATCH', `/tendering/packages/${state.packageId}`, { status: 'issued' });
    await api('PATCH', `/tendering/packages/${state.packageId}`, { status: 'collecting' });
    const won = await api('POST', `/tendering/packages/${state.packageId}/apply-winner/?bid_id=${state.bidId}`, {});
    expect(won.positions_updated).toBe(1);
    const row = await api('GET', `/boq/positions/${state.positionId}`);
    expect(Number(row.unit_rate)).toBe(11);
  });

  test('the client offer matches the bill, is accepted and the project is handed over', async () => {
    const contact = await api('POST', '/contacts/', {
      contact_type: 'client',
      company_name: `Maple Court Owners ${RUN}`,
      primary_email: `owner-${RUN}@maple.example`,
      billing_address: { street: '2210 Maple Court', city: 'Denver', postal_code: '80206', country: 'US' },
    });
    const offer = await api('POST', '/offers/', { project_id: state.projectId, boq_id: state.boqId });
    state.offerId = offer.id;
    await api('PATCH', `/offers/${state.offerId}`, { contact_id: contact.id });
    const check = await api('GET', `/offers/${state.offerId}/validate`);
    expect(check.can_send).toBe(true);

    await api('POST', `/offers/${state.offerId}/send`, { via: 'download' });
    const accepted = await api('POST', `/offers/${state.offerId}/accept`, { create_contract: false });
    expect(accepted.offer.status).toBe('accepted');

    const bill = await api('GET', `/boq/boqs/${state.boqId}`);
    const billTotal = bill.positions.reduce((sum: number, p: { total: string }) => sum + Number(p.total), 0);
    expect(Number(accepted.offer.totals.net)).toBeCloseTo(billTotal, 1);

    const handover = await api('POST', `/offers/${state.offerId}/handover`, {});
    expect(handover.already).toBe(false);
    expect(handover.schedule_id).toBeTruthy();
    expect(handover.activities).toBeGreaterThan(0);
    const again = await api('POST', `/offers/${state.offerId}/handover`, {});
    expect(again.already).toBe(true);

    const contract = await api('GET', `/offers/projects/${state.projectId}/contract-value`);
    expect(Number(contract.contract_value)).toBeCloseTo(Number(accepted.offer.totals.gross), 2);
  });

  test('the guided route shows the work done and waits for a person on the checks', async ({ page }) => {
    await openWithSession(page, `/projects/${state.projectId}`);
    await expect(page.getByTestId('guided-route')).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId('guided-step-drawings')).toHaveAttribute('data-status', 'done', { timeout: 30_000 });
    await expect(page.getByTestId('guided-step-takeoff')).toHaveAttribute('data-status', 'review');
    await expect(page.getByTestId('guided-step-bid')).toHaveAttribute('data-status', 'review');
    // The project page keeps re-flowing while its widgets load, so the button never reads as stable.
    await page.getByTestId('guided-step-bid').getByRole('button', { name: 'I checked this' }).dispatchEvent('click');
    await expect(page.getByTestId('guided-step-bid')).toHaveAttribute('data-status', 'done');
  });

  test('the priced bill opens the document chat with prompts for the bill', async ({ page }) => {
    await openWithSession(page, `/boq/${state.boqId}`);
    await expect(page.getByText('Driveway').first()).toBeVisible({ timeout: 30_000 });
    await page.getByTestId('boq-ai-chat-button').dispatchEvent('click');
    const panel = page.getByTestId('document-chat-panel');
    await expect(panel).toBeVisible();
    await expect(panel.getByText('Find missing items')).toBeVisible();
  });
});
