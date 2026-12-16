// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { resolveWorkspace } from '@/app/layout/workspaces';
import { composeMenu, docFromRoutes } from './composeMenu';
import { workspaceFromComposed } from './useCompanyMenuView';

describe('company menu as the sidebar workspace', () => {
  it('keeps order, sections and the custom names the sidebar draws', () => {
    const doc = docFromRoutes(['/', '/projects', '/boq', '/schedule'], {
      labels: { '/boq': { de: 'LV' } },
      groupOrder: ['grp_overview', 'grp_scheduling', 'grp_estimating'],
    });
    const ws = workspaceFromComposed(composeMenu({ doc, locale: 'de' })!);
    const items = resolveWorkspace(ws);
    expect(items.map((i) => i.to)).toEqual(['/', '/projects', '/schedule', '/boq']);
    expect(items.find((i) => i.to === '/boq')?.label).toBe('LV');
    expect(items.find((i) => i.to === '/schedule')?.label).toBeUndefined();
    expect(ws.sections?.map((s) => s.id)).toEqual(['grp_overview', 'grp_scheduling', 'grp_estimating']);
  });
});
