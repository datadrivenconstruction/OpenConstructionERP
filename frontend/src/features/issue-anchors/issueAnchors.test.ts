import { describe, expect, it, vi } from 'vitest';
import { parseIssueRef, sheetPinLink } from './api';
import { attachLink, ndcToScreen, toViewerFrame } from './anchorGeometry';
import { CLOSED_COLOR, KIND_META, issueColor, isAnchorKind } from './issueKinds';
import { pinColor, pinLayer } from '../plan-room/layers';
import type { OverlayPin } from '../plan-room/api';

const pin = (over: Partial<OverlayPin>): OverlayPin =>
  ({ id: 'p1', kind: 'rfi', x: 0.5, y: 0.5, status: 'open', status_bucket: 'open', ...over }) as OverlayPin;

describe('issue anchor helpers', () => {
  it('parses kind:id references and rejects unknown kinds', () => {
    expect(parseIssueRef('ncr:abc-1')).toEqual({ kind: 'ncr', id: 'abc-1' });
    expect(parseIssueRef('foo:1')).toBeNull();
    expect(parseIssueRef('rfi:')).toBeNull();
    expect(parseIssueRef(null)).toBeNull();
  });

  it('builds a plan room deep link at the pin', () => {
    const link = sheetPinLink('rfi', 'r1', { document_id: 'd1', page: 3 });
    const params = new URLSearchParams(link.split('?')[1]);
    expect(link.startsWith('/plan-room?')).toBe(true);
    expect(params.get('doc')).toBe('d1');
    expect(params.get('page')).toBe('3');
    expect(params.get('pin')).toBe('rfi:r1');
  });

  it('colours by kind while open and grey once closed', () => {
    expect(issueColor('task', 'open')).toBe(KIND_META.task.color);
    expect(issueColor('task', 'closed')).toBe(CLOSED_COLOR);
    expect(isAnchorKind('bcf')).toBe(true);
    expect(isAnchorKind('plan')).toBe(false);
  });

  it('routes pins to layers and colours closed punch items grey', () => {
    expect(pinLayer(pin({ kind: 'plan' }))).toBe('plan');
    expect(pinLayer(pin({ kind: 'punch' }))).toBe('punch');
    expect(pinLayer(pin({ kind: 'ncr' }))).toBe('issues');
    expect(pinColor(pin({ kind: 'ncr' }))).toBe(KIND_META.ncr.color);
    expect(pinColor(pin({ kind: 'punch', status_bucket: 'closed' }))).toBe(CLOSED_COLOR);
  });
});

describe('anchored deep links and model projection', () => {
  it('opens the sheet pin, then the model viewpoint, else the fallback', async () => {
    const { anchoredDeepLink } = await import('../issues/issueSources');
    const sheet = anchoredDeepLink('ncr', 'n1', { location_anchor: { sheet: { document_id: 'd1', page: 2 } } }, '/ncr');
    expect(sheet).toBe('/plan-room?doc=d1&page=2&pin=ncr%3An1');
    const model = anchoredDeepLink('bcf', 'b1', { metadata: { location_anchor: { model: { bim_model_id: 'm1' } } } }, '/clash');
    expect(model).toBe('/bim/m1?issue=bcf%3Ab1');
    expect(anchoredDeepLink('punch', 'p1', { document_id: 'd2', page: 1, location_x: 0.2 }, '/punchlist')).toContain(
      'pin=punch%3Ap1',
    );
    expect(anchoredDeepLink('punch', 'p2', { document_id: 'd2' }, '/punchlist')).toBe('/punchlist');
  });

  it('maps Z-up model points into the viewer frame and NDC to pixels', async () => {
    expect(toViewerFrame({ x: 1, y: 2, z: 3 })).toEqual({ x: 1, y: 3, z: -2 });
    expect(ndcToScreen({ x: 0, y: 0, z: 0.5 }, 200, 100)).toEqual({ x: 100, y: 50 });
    expect(ndcToScreen({ x: 0, y: 0, z: 1.5 }, 200, 100)).toBeNull();
  });
});

describe('pinning an existing record', () => {
  it('builds the plan room attach link', async () => {
    expect(attachLink('ncr', 'n9')).toBe('/plan-room?attach=ncr%3An9');
    expect(attachLink('task', 't1', 'd7')).toBe('/plan-room?attach=task%3At1&doc=d7');
  });

  it('searches candidates with kinds and a trimmed query', async () => {
    const api = await import('@/shared/lib/api');
    const spy = vi.spyOn(api, 'apiGet').mockResolvedValue({ items: [] });
    const { searchRecords } = await import('./api');
    await searchRecords('p1', { kinds: ['rfi', 'ncr'], q: '  slab ' });
    expect(spy).toHaveBeenCalledWith('/v1/issue-anchors/projects/p1/records?kinds=rfi%2Cncr&q=slab');
    await searchRecords('p1');
    expect(spy).toHaveBeenLastCalledWith('/v1/issue-anchors/projects/p1/records');
    spy.mockRestore();
  });
});

describe('interface register records can be pinned', () => {
  it('knows the interface kind, with its label and attach link', () => {
    expect(isAnchorKind('interface')).toBe(true);
    expect(KIND_META.interface.defaultLabel).toBe('Interface');
    expect(attachLink('interface', 'i-1')).toBe('/plan-room?attach=interface%3Ai-1');
  });
});
