import { describe, expect, it } from 'vitest';
import { makeAction } from '@/features/erp-chat/actions/__tests__/fixtures';
import { flattenGroups, groupProposals, planSelection, pruneSelection, selectAllWaiting, selectOnlyVerified, stepId, tabStatuses, toggleId } from '../helpers';
import { readProvenance, safeInAppPath } from '../provenance';

const prov = (level: string, extra: Record<string, unknown> = {}) => ({ source: 'mcp', provenance: { grounding: { level, claims: [] }, ...extra } });

describe('provenance reader', () => {
  it('reads empty when absent or malformed', () => {
    expect(readProvenance({ provenance: null }).evidence).toEqual([]);
    expect(readProvenance({ provenance: { evidence: 'x', grounding: 3 } }).grounding).toBeNull();
  });
  it('a flagged claim or untraced rationale number outranks a stored verified level', () => {
    const p = readProvenance({ provenance: { grounding: { level: 'verified', claims: [{ field: 'q', value: '5', status: 'flagged' }] } } });
    expect(p.grounding?.level).toBe('flagged');
    const q = readProvenance({ provenance: { grounding: { level: 'verified', claims: [], untraced_in_rationale: ['42 m2'] } } });
    expect(q.grounding?.level).toBe('flagged');
  });
  it('drops evidence links that leave the app', () => {
    expect(safeInAppPath('https://evil.test/x')).toBeNull();
    expect(safeInAppPath('//evil.test')).toBeNull();
    expect(safeInAppPath('javascript:alert(1)')).toBeNull();
    expect(safeInAppPath('/takeoff?doc=1&page=2')).toBe('/takeoff?doc=1&page=2');
    const p = readProvenance({ provenance: { evidence: [{ kind: 'sheet_text', id: 'd1', page: 2, url: 'https://evil.test' }, { id: '' }] } });
    expect(p.evidence).toHaveLength(1);
    expect(p.evidence[0]?.url).toBeNull();
  });
});

describe('selection rules', () => {
  const a = makeAction({ id: 'a', ...prov('verified') });
  const b = makeAction({ id: 'b', ...prov('flagged') });
  const c = makeAction({ id: 'c', can_apply: false, ...prov('verified') });
  const d = makeAction({ id: 'd', status: 'applied', ...prov('verified') });
  it('select-all never includes flagged or unapprovable proposals', () => {
    expect(selectAllWaiting([a, b, c, d])).toEqual(['a']);
    expect(selectOnlyVerified([a, b, c, d])).toEqual(['a']);
  });
  it('plan separates approve, reject and flagged', () => {
    const plan = planSelection(new Set(['a', 'b', 'c', 'd']), [a, b, c, d]);
    expect(plan.approve).toEqual(['a', 'b']);
    expect(plan.reject.sort()).toEqual(['a', 'b', 'c']);
    expect(plan.flagged).toEqual(['b']);
  });
  it('prune drops decided and vanished ids', () => {
    expect([...pruneSelection(new Set(['a', 'd', 'zz']), [a, d])]).toEqual(['a']);
  });
  it('toggle does not mutate', () => {
    const s = new Set(['a']);
    expect([...toggleId(s, 'a')]).toEqual([]);
    expect([...s]).toEqual(['a']);
  });
  it('waiting tab keeps failed writes', () => {
    expect(tabStatuses('waiting')).toEqual(['proposed', 'failed']);
    expect(tabStatuses('all')).toBeUndefined();
  });
});

describe('grouping and keyboard order', () => {
  const t = (n: number) => new Date(2026, 11, 7, 10, n).toISOString();
  const items = [
    makeAction({ id: '1', project_id: 'p2', project_name: 'Zed', batch_id: 'r1', created_at: t(1) }),
    makeAction({ id: '2', project_id: 'p1', project_name: 'Alpha', batch_id: 'r1', created_at: t(2) }),
    makeAction({ id: '3', project_id: 'p1', project_name: 'Alpha', batch_id: 'r1', created_at: t(1) }),
    makeAction({ id: '4', project_id: 'p1', project_name: 'Alpha', batch_id: null, created_at: t(9) }),
  ];
  it('projects by name, runs newest first, proposals in the agent order', () => {
    const g = groupProposals(items);
    expect(g.map((x) => x.projectName)).toEqual(['Alpha', 'Zed']);
    expect(g[0]?.batches.map((b) => b.batchId)).toEqual([null, 'r1']);
    expect(flattenGroups(g)).toEqual(['4', '3', '2', '1']);
  });
  it('stepId clamps at the ends and starts at the edge without a current', () => {
    const o = ['x', 'y', 'z'];
    expect(stepId(o, null, 1)).toBe('x');
    expect(stepId(o, null, -1)).toBe('z');
    expect(stepId(o, 'z', 1)).toBe('z');
    expect(stepId(o, 'x', -1)).toBe('x');
    expect(stepId([], 'x', 1)).toBeNull();
  });
});
