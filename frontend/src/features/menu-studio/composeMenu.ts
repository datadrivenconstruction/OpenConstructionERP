// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The company menu as plain data, and the one function that layers it.
//
// Precedence, top wins:
//   1. personal: pinned rows (shown in Pinned above the menu) and hidden rows
//   2. role view: only removes rows from the company menu, never adds
//   3. company menu (`oe.menu/1`): which rows, their sections, order, names, density
//   4. module catalogue: every other row lives under More modules and Ctrl+K
// Module enable state is a separate concept the sidebar applies on top; nothing
// here switches a module on or off.

import { LEARN_GROUP_ID, navGroups } from '@/app/layout/navCatalog';
import { TIER_BY_ROUTE, type MenuTier } from './menuTiers';

export const MENU_SCHEMA = 'oe.menu/1';
export type Density = 'compact' | 'normal' | 'descriptions';
export const MENU_ROLES = ['estimator', 'project_manager', 'site', 'procurement', 'finance'] as const;
export type MenuRole = (typeof MENU_ROLES)[number];
/** Rows every company menu keeps (the server refuses a menu without the first two). */
export const CORE_ROUTES: readonly string[] = ['/', '/projects', '/files', '/inbox'];
/** Over this many rows people find things more slowly (the Quick default lands at 25-30). */
export const COMFORTABLE_ROWS = 30;

export interface MenuDocItem {
  route: string;
  module: string | null;
  group: string;
  order: number;
}

export interface MenuDoc {
  schema: string;
  areas: string[];
  items: MenuDocItem[];
  groups: { id: string; order: number; labels: Record<string, string> }[];
  labels: Record<string, Record<string, string>>;
  density: Density;
  roles: Record<string, { add: string[]; remove: string[] }>;
}

export interface CatalogRow {
  route: string;
  group: string;
  module: string | null;
  tier: MenuTier;
}

/** Every menu row in catalogue order, with its section, module and tier. */
export const CATALOG_ROWS: readonly CatalogRow[] = navGroups
  .filter((g) => g.id !== LEARN_GROUP_ID)
  .flatMap((g) =>
    g.items.map((item) => {
      const tier = TIER_BY_ROUTE.get(item.to);
      return { route: item.to, group: g.id, module: tier?.module ?? null, tier: tier?.tier ?? 'advanced' };
    }),
  );

const ROW_BY_ROUTE: ReadonlyMap<string, CatalogRow> = new Map(CATALOG_ROWS.map((r) => [r.route, r]));
const GROUP_ORDER: ReadonlyMap<string, number> = new Map(navGroups.map((g, i) => [g.id, i]));

export function catalogRow(route: string): CatalogRow | undefined {
  return ROW_BY_ROUTE.get(route);
}

/** The rows Quick setup puts in the menu for a module set: core rows plus essentials of those modules. */
export function quickRoutes(modules: ReadonlySet<string>): string[] {
  const core = new Set(CORE_ROUTES);
  return CATALOG_ROWS.filter(
    (r) => core.has(r.route) || (r.tier === 'essentials' && r.module !== null && modules.has(r.module)),
  ).map((r) => r.route);
}

/** Common rows of the chosen modules that are not in the menu yet: the "Add" suggestions. */
export function suggestedRows(modules: ReadonlySet<string>, inMenu: ReadonlySet<string>): CatalogRow[] {
  return CATALOG_ROWS.filter(
    (r) => r.tier === 'common' && r.module !== null && modules.has(r.module) && !inMenu.has(r.route),
  );
}

/** Rows a long menu could move to More modules first: advanced, then common, never core. */
export function rarelyUsed(routes: readonly string[]): string[] {
  const core = new Set(CORE_ROUTES);
  const rank: Record<MenuTier, number> = { advanced: 0, common: 1, essentials: 2 };
  return routes
    .filter((r) => !core.has(r) && (ROW_BY_ROUTE.get(r)?.tier ?? 'advanced') !== 'essentials')
    .sort((a, b) => rank[ROW_BY_ROUTE.get(a)?.tier ?? 'advanced'] - rank[ROW_BY_ROUTE.get(b)?.tier ?? 'advanced']);
}

export interface DocOptions {
  density?: Density;
  labels?: MenuDoc['labels'];
  groupLabels?: Record<string, Record<string, string>>;
  roles?: MenuDoc['roles'];
  areas?: string[];
  /** Explicit group order (ids); missing groups follow in catalogue order. */
  groupOrder?: readonly string[];
}

/**
 * An `oe.menu/1` document from an ordered route list. Rows keep the order they
 * are given inside their section; sections follow `groupOrder`, then the
 * catalogue. Unknown routes are dropped.
 */
export function docFromRoutes(routes: readonly string[], opts: DocOptions = {}): MenuDoc {
  const rows = routes.map((r) => ROW_BY_ROUTE.get(r)).filter((r): r is CatalogRow => r !== undefined);
  const seen = new Set<string>();
  const unique = rows.filter((r) => (seen.has(r.route) ? false : (seen.add(r.route), true)));
  const explicit = opts.groupOrder ?? [];
  const groupIds = [...new Set(unique.map((r) => r.group))].sort((a, b) => {
    const ia = explicit.indexOf(a);
    const ib = explicit.indexOf(b);
    if (ia !== -1 || ib !== -1) return (ia === -1 ? 999 : ia) - (ib === -1 ? 999 : ib);
    return (GROUP_ORDER.get(a) ?? 999) - (GROUP_ORDER.get(b) ?? 999);
  });
  const perGroup = new Map<string, number>();
  return {
    schema: MENU_SCHEMA,
    areas: opts.areas ?? [],
    items: unique.map((r) => {
      const order = perGroup.get(r.group) ?? 0;
      perGroup.set(r.group, order + 1);
      return { route: r.route, module: r.module, group: r.group, order };
    }),
    groups: groupIds.map((id, order) => ({ id, order, labels: opts.groupLabels?.[id] ?? {} })),
    labels: Object.fromEntries(Object.entries(opts.labels ?? {}).filter(([r]) => seen.has(r))),
    density: opts.density ?? 'normal',
    roles: opts.roles ?? {},
  };
}

/** The routes of a document in display order. */
export function docRoutes(doc: MenuDoc): string[] {
  const g = new Map(doc.groups.map((x) => [x.id, x.order]));
  return [...doc.items]
    .sort((a, b) => (g.get(a.group) ?? 999) - (g.get(b.group) ?? 999) || a.order - b.order)
    .map((i) => i.route);
}

export interface ComposeInput {
  doc: MenuDoc | null;
  role?: string | null;
  hidden?: readonly string[];
  pinned?: readonly string[];
  locale: string;
  /** Pack local names, `{module: {locale: label}}`. */
  packLabels?: Record<string, Record<string, string>>;
  /** Personal density override. */
  density?: Density | null;
}

export interface ComposedRow {
  route: string;
  module: string | null;
  /** A literal name (custom or pack); undefined = the row's own translated name. */
  label?: string;
}

export interface ComposedSection {
  id: string;
  label?: string;
  rows: ComposedRow[];
}

export interface ComposedMenu {
  sections: ComposedSection[];
  density: Density;
  rowCount: number;
  /** Routes in the company menu that this person does not see here (role, hidden or pinned). */
  narrowed: string[];
}

function pickLabel(per: Record<string, string> | undefined, locale: string): string | undefined {
  if (!per) return undefined;
  const base = locale.split('-')[0]!;
  const v = per[locale] ?? per[base];
  return v && v.trim() ? v.trim() : undefined;
}

/** Layer personal state, the role view and the company menu. `null` = no company menu (full catalogue). */
export function composeMenu(input: ComposeInput): ComposedMenu | null {
  const { doc } = input;
  if (!doc) return null;
  // Dashboard and Projects are the way back: a role view never hides them (the server enforces the same).
  const roleRemoved = new Set(
    (input.role ? (doc.roles[input.role]?.remove ?? []) : []).filter((r) => r !== '/' && r !== '/projects'),
  );
  const hidden = new Set(input.hidden ?? []);
  const pinned = new Set(input.pinned ?? []);
  const groupOrder = new Map(doc.groups.map((g) => [g.id, g]));
  const narrowed: string[] = [];
  const sections = new Map<string, ComposedSection>();
  const ordered = [...doc.items].sort(
    (a, b) => (groupOrder.get(a.group)?.order ?? 999) - (groupOrder.get(b.group)?.order ?? 999) || a.order - b.order,
  );
  for (const item of ordered) {
    if (roleRemoved.has(item.route) || hidden.has(item.route) || pinned.has(item.route)) {
      narrowed.push(item.route);
      continue;
    }
    let section = sections.get(item.group);
    if (!section) {
      section = { id: item.group, label: pickLabel(groupOrder.get(item.group)?.labels, input.locale), rows: [] };
      sections.set(item.group, section);
    }
    const label =
      pickLabel(doc.labels[item.route], input.locale) ??
      (item.module ? pickLabel(input.packLabels?.[item.module], input.locale) : undefined);
    section.rows.push({ route: item.route, module: item.module, ...(label ? { label } : {}) });
  }
  const list = [...sections.values()];
  return {
    sections: list,
    density: input.density ?? doc.density ?? 'normal',
    rowCount: list.reduce((n, s) => n + s.rows.length, 0),
    narrowed,
  };
}

/** Rows added and removed between two route lists. */
export function diffRoutes(before: readonly string[], after: readonly string[]): { added: string[]; removed: string[] } {
  const b = new Set(before);
  const a = new Set(after);
  return { added: after.filter((r) => !b.has(r)), removed: before.filter((r) => !a.has(r)) };
}
