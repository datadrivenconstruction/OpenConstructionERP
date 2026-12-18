import { describe, expect, it } from 'vitest';
import { LengthIcon, PolylineIcon } from './constructionIcons';
import { MEASURE_ICON, RESOURCE_ICON, STATUS_ICON } from './conceptIcons';

const isIcon = (v: unknown) =>
  typeof v === 'function' || (typeof v === 'object' && v !== null);

describe('concept icon maps', () => {
  it.each([
    ['MEASURE_ICON', MEASURE_ICON],
    ['RESOURCE_ICON', RESOURCE_ICON],
    ['STATUS_ICON', STATUS_ICON],
  ])('%s: every key has an icon', (_name, map) => {
    expect(Object.keys(map).length).toBeGreaterThan(0);
    for (const icon of Object.values(map)) expect(isIcon(icon)).toBe(true);
  });

  it('custom icons are exported', () => {
    expect(isIcon(LengthIcon)).toBe(true);
    expect(isIcon(PolylineIcon)).toBe(true);
  });

  it('covers the statuses used by offers, tenders, change orders, contracts and chat actions', () => {
    const used = [
      'draft', 'pending', 'proposed', 'issued', 'sent', 'published', 'submitted', 'open',
      'collecting', 'bids_received', 'opened', 'evaluating', 'awarded', 'po_issued', 'accepted',
      'approved', 'applied', 'certified', 'executed', 'completed', 'paid', 'active', 'suspended',
      'closed', 'superseded', 'reverted', 'rejected', 'declined', 'terminated', 'failed',
      'expired', 'cancelled',
    ];
    for (const s of used) expect(STATUS_ICON[s], s).toBeDefined();
  });

  it('covers every resource type and measurement type', () => {
    for (const k of ['material', 'labor', 'operator', 'equipment', 'subcontractor', 'electricity', 'overhead', 'other'])
      expect(RESOURCE_ICON[k], k).toBeDefined();
    for (const k of ['distance', 'polyline', 'area', 'rectangle', 'volume', 'count'])
      expect(MEASURE_ICON[k], k).toBeDefined();
  });
});
