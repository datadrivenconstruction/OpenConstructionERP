/**
 * E2E: room-by-room logic review in the 4D model.
 *
 * Against a running app with the demo project: builds a small schedule whose
 * order contradicts the architectural model (doors before the walls they sit
 * in), opens the model in 4D, walks to a room and checks that a finding
 * isolates its elements, moves the timeline to the dependent start date and
 * proposes the missing link through the change-review gate.
 */
import { expect, test, type APIRequestContext } from '@playwright/test';

const API = process.env.OE_API_URL ?? 'http://localhost:8000/api';
const DEMO = 'demo@openconstructionerp.com';

async function api(request: APIRequestContext, token: string, method: string, path: string, data?: unknown) {
  const res = await request.fetch(`${API}${path}`, { method, data, headers: { Authorization: `Bearer ${token}` } });
  expect(res.ok(), `${method} ${path} -> ${res.status()}`).toBeTruthy();
  return res.json();
}

test('a finding shows both elements at the dependent start date and proposes the link', async ({ page, request }) => {
  const login = await (await request.post(`${API}/v1/users/auth/demo-login/`, { data: { email: DEMO } })).json();
  const token: string = login.access_token;
  const projects = await api(request, token, 'GET', '/v1/projects/?limit=200');
  const list = Array.isArray(projects) ? projects : projects.items;
  let projectId = '';
  let model: { id: string } | undefined;
  for (const p of list) {
    const models = await api(request, token, 'GET', `/v1/bim_hub/?project_id=${p.id}`);
    model = models.items.find((m: { model_format: string; status: string }) => m.model_format === 'ifc' && m.status === 'ready');
    if (model) {
      projectId = p.id;
      break;
    }
  }
  // Set OE_E2E_REQUIRE_DEMO where the demo model is seeded: a silent skip would leave the headline flow unchecked.
  if (!model && process.env.OE_E2E_REQUIRE_DEMO) throw new Error('demo project with a ready IFC model is not seeded');
  test.skip(!model, 'demo project with a ready IFC model is not seeded');
  const els = (await api(request, token, 'GET', `/v1/bim_hub/models/${model!.id}/elements/?limit=2000`)).items as {
    id: string;
    element_type: string;
  }[];
  const of = (...types: string[]) => els.filter((e) => types.includes(e.element_type)).map((e) => e.id);
  const schedule = await api(request, token, 'POST', '/v1/schedule/schedules/', {
    project_id: projectId,
    name: `Logic review e2e ${Date.now()}`,
    start_date: '2027-03-01',
  });
  for (const [name, start, end, ids] of [
    ['Walls', '2027-03-01', '2027-03-20', of('IfcWall', 'IfcWallStandardCase', 'IfcCurtainWall')],
    ['Doors and windows', '2027-03-15', '2027-03-19', of('IfcDoor', 'IfcWindow')],
  ] as const) {
    await api(request, token, 'POST', `/v1/schedule/schedules/${schedule.id}/activities/`, {
      schedule_id: schedule.id,
      name,
      start_date: start,
      end_date: end,
      bim_element_ids: ids,
    });
  }

  await page.addInitScript(
    ([a, r]) => {
      localStorage.setItem('oe_access_token', a);
      localStorage.setItem('oe_refresh_token', r);
      localStorage.setItem('oe_remember', '1');
    },
    [token, login.refresh_token],
  );
  await page.goto(`/projects/${projectId}/bim/${model!.id}`);
  await page.selectOption('[data-testid="bim-color-mode-select"]', '4d_schedule');
  await page.getByTestId('bim-logic-review-toggle').click();
  const panel = page.getByRole('complementary', { name: 'Logic review' });
  const schedulePicker = panel.locator('select');
  if (await schedulePicker.count()) await schedulePicker.selectOption({ label: schedule.name });
  await panel.locator('[data-row]').first().click();
  const finding = panel.locator('[data-row]').filter({ hasText: 'Doors and windows' }).first();
  await finding.click();
  // The timeline cursor itself moved to the dependent start date (not just any text on the page).
  await expect(page.getByTestId('bim-4d-current-date')).toContainText('2027-03-15');
  await expect(page.getByText(/elements visible in viewport/)).toBeVisible();
  await finding.getByRole('button', { name: 'Propose link' }).click();
  await expect(finding.getByText('Link schedule activities')).toBeVisible();
});
