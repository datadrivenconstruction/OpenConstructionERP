// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { docRoutes } from './composeMenu';
import { addRoute, docFromDraft, draftFromDoc, draftFromRoutes, dropRoute, moveGroup, moveRoute, removeRoute, renameRoute } from './menuDraft';

describe('menu draft edits', () => {
  const base = draftFromRoutes(['/', '/projects', '/boq', '/templates', '/schedule']);

  it('adds a row at the end of its section and never removes core rows', () => {
    const next = addRoute(base, '/rom-estimate');
    expect(next.routes.indexOf('/rom-estimate')).toBe(next.routes.indexOf('/templates') + 1);
    expect(removeRoute(base, '/').routes).toContain('/');
    expect(removeRoute(base, '/boq').routes).not.toContain('/boq');
  });

  it('moves rows inside their section only, and sections as a whole', () => {
    expect(moveRoute(base, '/templates', -1).routes.slice(2, 4)).toEqual(['/templates', '/boq']);
    expect(dropRoute(base, '/boq', '/projects')).toBe(base);
    const moved = moveGroup(base, 'grp_scheduling', -2);
    expect(docRoutes(docFromDraft(moved))[0]).toBe('/schedule');
  });

  it('renames per locale, caps at 40 characters and resets', () => {
    const named = renameRoute(base, '/boq', 'de', 'L'.repeat(50));
    expect(named.names['/boq']?.de).toHaveLength(40);
    expect(renameRoute(named, '/boq', 'de', null).names['/boq']).toBeUndefined();
  });

  it('round-trips through oe.menu/1 with role views as removals only', () => {
    const draft = { ...base, roles: { estimator: ['/schedule'] } };
    const doc = docFromDraft(draft);
    expect(doc.roles.estimator).toEqual({ add: [], remove: ['/schedule'] });
    expect(draftFromDoc(doc).routes).toEqual(draft.routes);
  });
});
