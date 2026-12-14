// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { readFileSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { ALL_MODULES, CORE_MODULE_KEYS } from '@/features/onboarding/modules';
import { LEARN_GROUP_ID, navGroups } from '@/app/layout/navCatalog';
import {
  CATALOG_ROWS,
  CORE_ROUTES,
  composeMenu,
  diffRoutes,
  docFromRoutes,
  docRoutes,
  quickRoutes,
  rarelyUsed,
  suggestedRows,
} from './composeMenu';
import { MENU_ROW_TIERS } from './menuTiers';
import { AREA_BY_GROUP } from './menuAreas';
import { applyAnswers, defaultAnswer, visibleQuestions } from './quickQuestions';

const PRESETS_PY = readFileSync(resolve(__dirname, '../../../../backend/app/core/onboarding_presets.py'), 'utf8');

/** enabled_modules of one preset, read from the Python source of truth. */
function presetModules(key: string): string[] {
  const start = PRESETS_PY.indexOf(`"${key}": CompanyPreset(`);
  const block = PRESETS_PY.slice(start, PRESETS_PY.indexOf('),\n    "', start + 10));
  const list = block.slice(block.indexOf('enabled_modules=['));
  return [...list.slice(0, list.indexOf(']')).matchAll(/"([a-z0-9_\-]+)"/g)].map((m) => m[1]!);
}

const PRESETS = ['general_contractor', 'bim_vdc', 'procurement_manager', 'site_supervisor', 'hse_manager', 'quality_manager', 'sustainability_esg', 'real_estate_developer', 'estimator'].map(
  (key) => ({ key, enabled_modules: presetModules(key) }),
);

describe('tier table', () => {
  it('covers every menu row exactly once, and nothing else', () => {
    const routes = navGroups.filter((g) => g.id !== LEARN_GROUP_ID).flatMap((g) => g.items.map((i) => i.to));
    expect(new Set(MENU_ROW_TIERS.map((r) => r.route))).toEqual(new Set(routes));
    expect(MENU_ROW_TIERS.length).toBe(routes.length);
  });

  it('names real module catalogue keys or backend module folders', () => {
    const known = new Set([
      ...ALL_MODULES.map((m) => m.key),
      ...readdirSync(resolve(__dirname, '../../../../backend/app/modules')),
    ]);
    expect(MENU_ROW_TIERS.filter((r) => !known.has(r.module)).map((r) => r.module)).toEqual([]);
  });

  it('keeps every section in exactly one area, overview and learn excepted', () => {
    for (const g of navGroups) {
      if (g.id === 'grp_overview' || g.id === LEARN_GROUP_ID) continue;
      expect(AREA_BY_GROUP.get(g.id), g.id).toBeDefined();
    }
  });
});

describe('quick menu size', () => {
  it('lands a general contractor at 25 to 30 rows, with common rows offered as suggestions', () => {
    const gc = new Set(presetModules('general_contractor'));
    const routes = quickRoutes(gc);
    expect(routes.length).toBeGreaterThanOrEqual(25);
    expect(routes.length).toBeLessThanOrEqual(30);
    for (const r of CORE_ROUTES) expect(routes).toContain(r);
    const extra = suggestedRows(gc, new Set(routes));
    expect(extra.length).toBeGreaterThan(0);
    expect(extra.every((r) => r.tier === 'common')).toBe(true);
  });

  it('suggests advanced rows first when a menu is long, never core rows', () => {
    const all = CATALOG_ROWS.map((r) => r.route);
    const rare = rarelyUsed(all);
    expect(rare).not.toContain('/');
    expect(rare).not.toContain('/boq');
    expect(CATALOG_ROWS.find((r) => r.route === rare[0])?.tier).toBe('advanced');
  });
});

describe('composeMenu precedence', () => {
  const doc = docFromRoutes(['/', '/projects', '/boq', '/tenders', '/rfi', '/schedule'], {
    labels: { '/boq': { de: 'Leistungsverzeichnis' } },
    roles: { estimator: { add: ['/finance'], remove: ['/rfi'] } },
    density: 'compact',
  });

  it('returns null without a company menu so the full catalogue shows', () => {
    expect(composeMenu({ doc: null, locale: 'en' })).toBeNull();
  });

  it('applies the role view as a narrowing only', () => {
    const m = composeMenu({ doc, role: 'estimator', locale: 'en' })!;
    const routes = m.sections.flatMap((s) => s.rows.map((r) => r.route));
    expect(routes).not.toContain('/rfi');
    expect(routes).not.toContain('/finance');
    expect(m.narrowed).toEqual(['/rfi']);
  });

  it('lets personal hide and pin win over the company menu', () => {
    const m = composeMenu({ doc, hidden: ['/schedule'], pinned: ['/boq'], locale: 'en' })!;
    const routes = m.sections.flatMap((s) => s.rows.map((r) => r.route));
    expect(routes).toEqual(['/', '/projects', '/tenders', '/rfi']);
  });

  it('resolves names custom, then pack, then the default', () => {
    const de = composeMenu({ doc, locale: 'de-DE', packLabels: { boq: { de: 'LV' }, tendering: { de: 'Vergabe' } } })!;
    const rows = de.sections.flatMap((s) => s.rows);
    expect(rows.find((r) => r.route === '/boq')?.label).toBe('Leistungsverzeichnis');
    expect(rows.find((r) => r.route === '/tenders')?.label).toBe('Vergabe');
    expect(rows.find((r) => r.route === '/rfi')?.label).toBeUndefined();
  });

  it('keeps density from the company unless the person overrides it', () => {
    expect(composeMenu({ doc, locale: 'en' })!.density).toBe('compact');
    expect(composeMenu({ doc, locale: 'en', density: 'descriptions' })!.density).toBe('descriptions');
  });

  it('round-trips order through the document and reports a diff', () => {
    const reordered = docFromRoutes(['/projects', '/', '/schedule'], { groupOrder: ['grp_scheduling', 'grp_overview'] });
    expect(docRoutes(reordered)).toEqual(['/schedule', '/projects', '/']);
    expect(diffRoutes(docRoutes(doc), docRoutes(reordered))).toEqual({
      added: [],
      removed: ['/boq', '/tenders', '/rfi'],
    });
  });
});

describe('quick questions', () => {
  const core = new Set(CORE_MODULE_KEYS);

  it('pre-sets answers from the company type', () => {
    const chosen = new Set(['general_contractor']);
    const site = visibleQuestions(chosen).find((q) => q.id === 'site')!;
    expect(defaultAnswer(site, chosen, PRESETS)).toBe('yes');
  });

  it('shows the units question only for developers, homebuilders and owners', () => {
    expect(visibleQuestions(new Set(['general_contractor'])).map((q) => q.id)).not.toContain('units');
    expect(visibleQuestions(new Set(['real_estate_developer'])).map((q) => q.id)).toContain('units');
  });

  it('never removes core modules, modules a chosen type needs, or pack recommendations', () => {
    const chosen = new Set(['estimator']);
    const base = new Set(presetModules('estimator'));
    const bim = presetModules('bim_vdc');
    const withBim = applyAnswers(base, { bim: 'yes' }, PRESETS, chosen, core);
    expect(bim.every((m) => withBim.has(m))).toBe(true);
    const keep = new Set([bim.find((m) => !base.has(m))!]);
    const without = applyAnswers(withBim, { bim: 'no' }, PRESETS, chosen, core, keep);
    for (const m of base) expect(without.has(m)).toBe(true);
    for (const m of keep) expect(without.has(m)).toBe(true);
  });
});

describe('role views and the way back', () => {
  it('hides what the role removes but never Dashboard or Projects', () => {
    const doc = docFromRoutes(['/', '/projects', '/boq', '/schedule'], {
      roles: { site: { add: [], remove: ['/', '/projects', '/boq'] } },
    });
    const menu = composeMenu({ doc, role: 'site', locale: 'en' });
    const rows = menu!.sections.flatMap((s) => s.rows.map((r) => r.route));
    expect(rows).toContain('/');
    expect(rows).toContain('/projects');
    expect(rows).toContain('/schedule');
    expect(rows).not.toContain('/boq');
  });

  it('shows the whole company menu to a role that has no view', () => {
    const doc = docFromRoutes(['/', '/projects', '/boq'], { roles: { site: { add: [], remove: ['/boq'] } } });
    const rows = composeMenu({ doc, role: 'estimator', locale: 'en' })!.sections.flatMap((s) => s.rows.map((r) => r.route));
    expect(rows).toContain('/boq');
  });
});
