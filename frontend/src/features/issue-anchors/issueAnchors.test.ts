import { describe, expect, it } from 'vitest';
import { parseIssueRef, sheetPinLink } from './api';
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
