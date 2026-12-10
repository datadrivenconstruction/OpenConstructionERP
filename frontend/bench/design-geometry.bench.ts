/**
 * Design geometry benchmark @bench. Needs the backend, the dev server and the fixtures from
 * `py scripts/design_geometry_bench.py fixture`. Writes BENCH_OUT/<size>.json for the runner.
 *
 * Marks read here come from BIMViewer (oe:geometry-start / oe:geometry-loaded / oe:first-frame, detail.modelId).
 */
import { test, expect, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

interface Fixture { size: string; project_id: string; project_name: string; model_id: string }

const API = process.env.OE_TEST_API_URL ?? 'http://localhost:8000';
const EMAIL = process.env.OE_TEST_DEMO_EMAIL ?? 'demo@openconstructionerp.com';
const FIXTURES = process.env.BENCH_FIXTURES ?? '';
const OUT = process.env.BENCH_OUT ?? '';
const EDITS = 20;
const ORBIT_MS = 5000;
const PREVIEW_MODEL = 'design-model-preview';

const fixtures: Record<string, Fixture> = FIXTURES && fs.existsSync(FIXTURES) ? JSON.parse(fs.readFileSync(FIXTURES, 'utf-8')) : {};

function pct(sorted: number[], p: number): number {
  return sorted[Math.min(sorted.length - 1, Math.ceil((p / 100) * sorted.length) - 1)];
}

async function login(page: Page, project?: Fixture): Promise<void> {
  const res = await page.request.post(`${API}/api/v1/users/auth/demo-login/`, { data: { email: EMAIL } });
  expect(res.ok(), 'demo-login').toBeTruthy();
  const body = await res.json();
  await page.addInitScript(({ tok, refresh, email, active }) => {
    for (const s of [localStorage, sessionStorage]) {
      s.setItem('oe_access_token', tok);
      if (refresh) s.setItem('oe_refresh_token', refresh);
    }
    localStorage.setItem('oe_user_email', email);
    if (active) localStorage.setItem('oe_active_project', JSON.stringify(active));
  }, { tok: body.access_token as string, refresh: body.refresh_token as string | undefined, email: EMAIL,
    active: project ? { id: project.project_id, name: project.project_name, boqId: null } : null });
}

async function firstFrame(page: Page, modelId: string, after = 0, timeout = 120_000): Promise<number> {
  const handle = await page.waitForFunction(({ id, t }) => {
    const m = performance.getEntriesByName('oe:first-frame').filter((e) => (e as PerformanceMark).detail?.modelId === id && e.startTime > t);
    return m.length ? m[m.length - 1].startTime : null;
  }, { id: modelId, t: after }, { timeout, polling: 20 });
  return (await handle.jsonValue()) as number;
}

async function heapMb(page: Page): Promise<number> {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Performance.enable');
  await cdp.send('HeapProfiler.collectGarbage');
  const { metrics } = await cdp.send('Performance.getMetrics');
  return (metrics.find((m) => m.name === 'JSHeapUsedSize')?.value ?? NaN) / 2 ** 20;
}

async function orbitFps(page: Page): Promise<number> {
  const box = await page.locator('canvas').first().boundingBox();
  if (!box) throw new Error('no canvas');
  await page.evaluate(() => {
    const w = window as unknown as { __frames: number; __stop: boolean };
    w.__frames = 0; w.__stop = false;
    const tick = () => { w.__frames++; if (!w.__stop) requestAnimationFrame(tick); };
    requestAnimationFrame(tick);
  });
  const cx = box.x + box.width / 2, cy = box.y + box.height / 2;
  await page.mouse.move(cx, cy);
  await page.mouse.down();
  const t0 = Date.now();
  for (let i = 0; Date.now() - t0 < ORBIT_MS; i++) {
    await page.mouse.move(cx + 150 * Math.sin(i / 8), cy + 60 * Math.cos(i / 8));
  }
  const elapsed = (Date.now() - t0) / 1000;
  await page.mouse.up();
  const frames = await page.evaluate(() => { const w = window as unknown as { __frames: number; __stop: boolean }; w.__stop = true; return w.__frames; });
  return frames / elapsed;
}

const STAGES = ['debounce', 'brief', 'worker', 'url', 'mount', 'load', 'frame'] as const;
type Stage = typeof STAGES[number];

/** Per-stage durations of one edit from the oe:edit-* and viewer marks after t0 (the input event). */
async function stageTimes(page: Page, t0: number): Promise<Record<Stage, number>> {
  return page.evaluate(({ t, model }) => {
    const at = (name: string, last = false): number => {
      const m = performance.getEntriesByName(name).filter((e) => e.startTime >= t
        && (!name.startsWith('oe:geometry') && !name.startsWith('oe:first') || (e as PerformanceMark).detail?.modelId === model));
      return m.length ? m[last ? m.length - 1 : 0].startTime : NaN;
    };
    const fire = at('oe:edit-fire', true), brief = at('oe:edit-brief', true), post = at('oe:edit-post', true);
    const gen = at('oe:edit-gen', true), url = at('oe:edit-url', true), state = at('oe:edit-state', true);
    const start = at('oe:geometry-start', true), loaded = at('oe:geometry-loaded', true), frame = at('oe:first-frame', true);
    return { debounce: fire - t, brief: brief - fire, worker: gen - post, url: url - gen, mount: start - state, load: loaded - start, frame: frame - loaded };
  }, { t: t0, model: PREVIEW_MODEL });
}

async function editLatencies(page: Page, fx: Fixture): Promise<{ totals: number[]; stages: Record<Stage, number[]> }> {
  await page.goto('/design/revisions');
  const input = page.locator('[data-testid="model-panel"] input[type="number"]:enabled').first();
  await input.waitFor({ timeout: 60_000 });
  await page.evaluate(() => addEventListener('input', () => { (window as unknown as { __t0: number }).__t0 = performance.now(); }, true));
  await firstFrame(page, PREVIEW_MODEL, 0, 60_000); // the preview of the unedited values
  const lo = Number((await input.getAttribute('min')) ?? 1);
  const hi = Number((await input.getAttribute('max')) ?? lo + 10);
  const step = Number((await input.getAttribute('step')) ?? 1) || 1;
  const out: number[] = [];
  const stages = Object.fromEntries(STAGES.map((k) => [k, [] as number[]])) as Record<Stage, number[]>;
  for (let i = 0; i < EDITS; i++) {
    const v = Math.min(hi, lo + step * ((i % 5) + 1 + (i % 2 ? 0 : 5)));
    const seen = await page.evaluate(() => performance.now());
    await input.fill(String(v));
    const t0 = await page.evaluate(() => (window as unknown as { __t0: number }).__t0);
    const end = await firstFrame(page, PREVIEW_MODEL, Math.max(seen, t0 - 1), 30_000);
    out.push(end - t0);
    const st = await stageTimes(page, t0);
    for (const k of STAGES) if (Number.isFinite(st[k])) stages[k].push(st[k]);
  }
  void fx;
  return { totals: out, stages };
}

test.describe('design geometry @bench', () => {
  for (const size of ['small', 'medium', 'large']) {
    test(`${size} revision @bench`, async ({ browser }) => {
      test.skip(!fixtures[size], 'no fixtures: run `py scripts/design_geometry_bench.py fixture`');
      const fx = fixtures[size];
      const url = `/projects/${fx.project_id}/bim/${fx.model_id}`;
      const ctx = await browser.newContext();
      const page = await ctx.newPage();
      await login(page, fx);
      // Big models reach the viewer as tiles, small ones as one /geometry/ request: count both.
      const geometryUrl = new RegExp(`/models/${fx.model_id}/(geometry|tiles)/`);
      const pending: Promise<number>[] = [];
      let counting = true;
      page.on('response', (r) => {
        if (!counting || !geometryUrl.test(r.url()) || r.request().method() !== 'GET') return;
        pending.push(r.finished().then(() => r.request().sizes()).then((s) => s.responseBodySize).catch(() => 0));
      });
      const wireBytes = async () => { counting = false; return (await Promise.all(pending)).reduce((n, x) => n + x, 0); };
      // cold: fresh context, empty HTTP cache; warm: same context after a full reload
      await page.goto(url);
      const cold = await firstFrame(page, fx.model_id);
      const heap = await heapMb(page);
      await page.waitForLoadState('networkidle', { timeout: 30_000 }).catch(() => undefined); // tiles may still stream
      const transferred = await wireBytes();
      const fps = await orbitFps(page);
      await page.reload();
      const warm = await firstFrame(page, fx.model_id);
      const run = await editLatencies(page, fx);
      const edits = run.totals.sort((a, b) => a - b);
      const stageMetrics: Record<string, number> = {};
      for (const k of STAGES) {
        const v = run.stages[k].sort((a, b) => a - b);
        stageMetrics[`stage_${k}_p50_ms`] = v.length ? pct(v, 50) : NaN;
        stageMetrics[`stage_${k}_p95_ms`] = v.length ? pct(v, 95) : NaN;
      }
      const metrics = {
        ttff_cold_ms: cold, ttff_warm_ms: warm, orbit_fps: fps, js_heap_mb: heap, glb_bytes_transferred: transferred,
        edit_p50_ms: pct(edits, 50), edit_p95_ms: pct(edits, 95), edit_samples: edits.length, ...stageMetrics,
      };
      fs.mkdirSync(OUT, { recursive: true });
      fs.writeFileSync(path.join(OUT, `${size}.json`), JSON.stringify({ metrics }, null, 2));
      fs.writeFileSync(path.join(OUT, 'browser.txt'), `chromium ${browser.version()}`);
      await ctx.close();
    });
  }
});
