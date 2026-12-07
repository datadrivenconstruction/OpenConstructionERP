import { describe, expect, it } from 'vitest';
import {
  capElements,
  displayedImage,
  fitCamera,
  groupImageMap,
  resolveVisualSources,
  snapshotSize,
  viewDirection,
  type VisualRow,
} from './positionVisual';

const sec = (id: string, parent: string | null, img: string | null = null): VisualRow => ({
  id,
  parent_id: parent,
  unit: 'section',
  quantity: 0,
  unit_rate: 0,
  image_document_id: img,
});
const line = (id: string, parent: string | null, extra: Partial<VisualRow> = {}): VisualRow => ({
  id,
  parent_id: parent,
  unit: 'm2',
  quantity: 5,
  unit_rate: 10,
  ...extra,
});

describe('groupImageMap', () => {
  const rows = [sec('S1', null, 'g1'), sec('S2', 'S1'), line('A', 'S2'), line('B', 'S1', { image_document_id: 'own' }), line('C', null)];

  it('inherits from the nearest section with an image, through empty sections', () => {
    expect(groupImageMap(rows).get('A')).toBe('g1');
  });

  it('own image wins; sections and top-level lines get nothing', () => {
    const m = groupImageMap(rows);
    expect(m.has('B')).toBe(false);
    expect(m.has('S2')).toBe(false);
    expect(m.has('C')).toBe(false);
  });

  it('nearest section overrides an outer one', () => {
    expect(groupImageMap([...rows.slice(0, 1), sec('S2', 'S1', 'g2'), line('A', 'S2')]).get('A')).toBe('g2');
  });

  it('survives a parent cycle', () => {
    expect(groupImageMap([sec('X', 'Y'), sec('Y', 'X'), line('L', 'X')]).size).toBe(0);
  });

  it('displayedImage marks inheritance and respects the toggle', () => {
    expect(displayedImage('own', 'g', true)).toEqual({ docId: 'own', inherited: false });
    expect(displayedImage(null, 'g', true)).toEqual({ docId: 'g', inherited: true });
    expect(displayedImage(null, 'g', false)).toBeNull();
  });
});

describe('resolveVisualSources', () => {
  const rows: VisualRow[] = [
    sec('S', null),
    line('A', 'S', { cad_element_ids: ['e1', 'e2'], cad_model_id: 'm1', updated_at: '2026-01-01' }),
    line('B', 'S', { cad_element_ids: ['e2', 'e3'], cad_model_id: 'm1', updated_at: '2026-02-01' }),
    line('D', 'S', {
      cad_element_ids: ['d1'],
      cad_model_id: 'm9',
      updated_at: '2026-03-01',
      metadata: { provenance: { source: 'design', design_revision_id: 'rev7', element_ids: ['d1'] } },
    }),
    line('N', null, { cad_element_ids: ['x'] }),
    line('E', null),
  ];

  it('a section unions its descendants per source, deduped, newest first', () => {
    const out = resolveVisualSources(rows, 'S', null);
    expect(out.map((s) => [s.kind, s.modelId])).toEqual([
      ['design', 'm9'],
      ['bim', 'm1'],
    ]);
    expect(out[0]!.revisionId).toBe('rev7');
    expect(out[1]!.elementIds).toEqual(['e1', 'e2', 'e3']);
  });

  it('a line without its own model uses the fallback model; none without links', () => {
    expect(resolveVisualSources(rows, 'N', 'fb')[0]).toMatchObject({ kind: 'bim', modelId: 'fb', elementIds: ['x'] });
    expect(resolveVisualSources(rows, 'N', null)).toEqual([]);
    expect(resolveVisualSources(rows, 'E', 'fb')).toEqual([]);
    expect(resolveVisualSources(rows, 'missing', 'fb')).toEqual([]);
  });

  it('caps large element sets', () => {
    const ids = Array.from({ length: 10 }, (_, i) => `e${i}`);
    expect(capElements(ids, 4)).toEqual({ ids: ids.slice(0, 4), truncated: 6 });
    expect(capElements(ids.slice(0, 3), 4).truncated).toBe(0);
  });
});

describe('fitCamera', () => {
  const dist = (a: number[], b: number[]) => Math.hypot(a[0]! - b[0]!, a[1]! - b[1]!, a[2]! - b[2]!);

  it('targets the box centre and keeps the bounding sphere inside the view', () => {
    const fit = fitCamera([0, 0, 0], [2, 2, 2], { view: 'iso', up: 'z', fovDeg: 45, aspect: 1 })!;
    expect(fit.target).toEqual([1, 1, 1]);
    const r = Math.sqrt(3);
    expect(Math.asin(r / dist(fit.position, fit.target))).toBeLessThan((22.5 * Math.PI) / 180);
    expect(fit.near).toBeLessThan(dist(fit.position, fit.target) - r);
    expect(fit.far).toBeGreaterThan(dist(fit.position, fit.target) + r);
  });

  it('iso looks down from above in either up axis; top is straight above', () => {
    expect(viewDirection('iso', 'z')[2]).toBeGreaterThan(0);
    expect(viewDirection('iso', 'y')[1]).toBeGreaterThan(0);
    expect(viewDirection('top', 'y')[1]).toBeCloseTo(1);
    expect(viewDirection('front', 'y')).toEqual([0, 0, 1]);
    const f = fitCamera([0, 0, 0], [1, 1, 1], { view: 'top', up: 'y', fovDeg: 45, aspect: 1 })!;
    expect(f.up).toEqual([0, 1, 0]);
  });

  it('a narrow viewport moves the camera further away', () => {
    const wide = fitCamera([0, 0, 0], [1, 1, 1], { view: 'iso', up: 'z', fovDeg: 45, aspect: 2 })!;
    const narrow = fitCamera([0, 0, 0], [1, 1, 1], { view: 'iso', up: 'z', fovDeg: 45, aspect: 0.5 })!;
    expect(dist(narrow.position, narrow.target)).toBeGreaterThan(dist(wide.position, wide.target));
  });

  it('rejects empty or invalid boxes', () => {
    expect(fitCamera([1, 0, 0], [0, 1, 1], { view: 'iso', up: 'z', fovDeg: 45, aspect: 1 })).toBeNull();
    expect(fitCamera([NaN, 0, 0], [1, 1, 1], { view: 'iso', up: 'z', fovDeg: 45, aspect: 1 })).toBeNull();
  });

  it('snapshotSize keeps the aspect and the cap', () => {
    expect(snapshotSize(800, 400, 1600)).toEqual({ width: 1600, height: 800 });
    expect(snapshotSize(0, 0, 1000)).toEqual({ width: 1000, height: 750 });
  });
});
