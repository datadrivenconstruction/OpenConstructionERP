// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The working copy Menu Studio edits, and its round trip to `oe.menu/1`.

import { CATALOG_ROWS, CORE_ROUTES, catalogRow, docFromRoutes, docRoutes, type Density, type MenuDoc } from './composeMenu';

export interface MenuDraft {
  routes: string[];
  groupOrder: string[];
  /** Custom names: {route: {locale: name}}. */
  names: Record<string, Record<string, string>>;
  density: Density;
  /** Role views: rows each role does not see. */
  roles: Record<string, string[]>;
}

export function draftFromRoutes(routes: readonly string[], density: Density = 'normal'): MenuDraft {
  const ordered = orderByCatalogue(routes);
  return { routes: ordered, groupOrder: groupsOf(ordered), names: {}, density, roles: {} };
}

export function draftFromDoc(doc: MenuDoc): MenuDraft {
  const routes = docRoutes(doc);
  return {
    routes,
    groupOrder: [...doc.groups].sort((a, b) => a.order - b.order).map((g) => g.id),
    names: { ...doc.labels },
    density: doc.density,
    roles: Object.fromEntries(Object.entries(doc.roles).map(([r, o]) => [r, [...o.remove]])),
  };
}

export function docFromDraft(draft: MenuDraft, areas: string[] = []): MenuDoc {
  return docFromRoutes(draft.routes, {
    density: draft.density,
    labels: draft.names,
    groupOrder: draft.groupOrder,
    areas,
    roles: Object.fromEntries(Object.entries(draft.roles).map(([r, remove]) => [r, { add: [], remove }])),
  });
}

function groupsOf(routes: readonly string[]): string[] {
  return [...new Set(routes.map((r) => catalogRow(r)?.group).filter((g): g is string => !!g))];
}

/** Routes in catalogue order (sections and rows as the full menu lists them). */
export function orderByCatalogue(routes: readonly string[]): string[] {
  const set = new Set(routes);
  return CATALOG_ROWS.filter((r) => set.has(r.route)).map((r) => r.route);
}

/** Add a row: it lands at the end of its section (or a new section in catalogue place). */
export function addRoute(draft: MenuDraft, route: string): MenuDraft {
  if (draft.routes.includes(route)) return draft;
  const group = catalogRow(route)?.group;
  const routes = [...draft.routes];
  const lastInGroup = routes.map((r) => catalogRow(r)?.group).lastIndexOf(group);
  if (lastInGroup >= 0) routes.splice(lastInGroup + 1, 0, route);
  else routes.push(route);
  const groupOrder = group && !draft.groupOrder.includes(group) ? insertGroup(draft.groupOrder, group) : draft.groupOrder;
  return { ...draft, routes, groupOrder };
}

function insertGroup(order: readonly string[], group: string): string[] {
  const catalogue = [...new Set(CATALOG_ROWS.map((r) => r.group))];
  const at = catalogue.indexOf(group);
  const next = [...order];
  const idx = next.findIndex((g) => catalogue.indexOf(g) > at);
  next.splice(idx === -1 ? next.length : idx, 0, group);
  return next;
}

/** Remove a row; core rows stay. */
export function removeRoute(draft: MenuDraft, route: string): MenuDraft {
  if (CORE_ROUTES.includes(route)) return draft;
  return { ...draft, routes: draft.routes.filter((r) => r !== route) };
}

/** Move a row inside its section by `delta` places. */
export function moveRoute(draft: MenuDraft, route: string, delta: number): MenuDraft {
  const group = catalogRow(route)?.group;
  const peers = draft.routes.filter((r) => catalogRow(r)?.group === group);
  const i = peers.indexOf(route);
  const j = Math.min(peers.length - 1, Math.max(0, i + delta));
  if (i === j || i < 0) return draft;
  return dropRoute(draft, route, delta > 0 ? (peers[j + 1] ?? null) : peers[j]!);
}

/** Place `route` before `before` (null = end of its section); rows stay in their own section. */
export function dropRoute(draft: MenuDraft, route: string, before: string | null): MenuDraft {
  const group = catalogRow(route)?.group;
  if (before && catalogRow(before)?.group !== group) return draft;
  const rest = draft.routes.filter((r) => r !== route);
  let at: number;
  if (before) at = rest.indexOf(before);
  else at = rest.map((r) => catalogRow(r)?.group).lastIndexOf(group) + 1;
  rest.splice(at < 0 ? rest.length : at, 0, route);
  return { ...draft, routes: rest };
}

export function moveGroup(draft: MenuDraft, groupId: string, delta: number): MenuDraft {
  const order = [...draft.groupOrder];
  const i = order.indexOf(groupId);
  const j = Math.min(order.length - 1, Math.max(0, i + delta));
  if (i < 0 || i === j) return draft;
  order.splice(j, 0, ...order.splice(i, 1));
  return { ...draft, groupOrder: order };
}

export function renameRoute(draft: MenuDraft, route: string, locale: string, name: string | null): MenuDraft {
  const per = { ...(draft.names[route] ?? {}) };
  if (name) per[locale] = name.slice(0, 40);
  else delete per[locale];
  const names = { ...draft.names };
  if (Object.keys(per).length) names[route] = per;
  else delete names[route];
  return { ...draft, names };
}

/** Names for one locale (language part matched too). */
export function namesFor(draft: MenuDraft, locale: string): Record<string, string> {
  const base = locale.split('-')[0]!;
  const out: Record<string, string> = {};
  for (const [route, per] of Object.entries(draft.names)) {
    const v = per[locale] ?? per[base];
    if (v) out[route] = v;
  }
  return out;
}
