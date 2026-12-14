import { describe, expect, it } from 'vitest';
import { resolveElementStatus, type FourDActivity } from '../4dStatus';
import { FOURD_STATUS_BY_CODE, FourDTimeIndex, needsFull4dPaint } from '../fourDTimeIndex';

const DAY = 86_400_000;
const T0 = Date.UTC(2026, 0, 1);
const iso = (ms: number) => new Date(ms).toISOString().slice(0, 10);

function rng(seed: number) {
  let s = seed >>> 0;
  return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 2 ** 32);
}

function randomScene(seed: number, nEl: number, nAct: number) {
  const r = rng(seed);
  const acts = new Map<string, FourDActivity>();
  for (let a = 0; a < nAct; a++) {
    const s = T0 + Math.floor(r() * 60) * DAY;
    const e = s + (Math.floor(r() * 14) - 4) * DAY; // some end < start
    const kind = r();
    acts.set(`a${a}`, {
      id: `a${a}`,
      name: `A${a}`,
      start_date: kind < 0.08 ? null : iso(s),
      end_date: kind > 0.92 ? null : kind > 0.88 ? 'not-a-date' : iso(e),
    });
  }
  const links = new Map<string, string[]>();
  for (let e = 0; e < nEl; e++) {
    const k = Math.floor(r() * 4); // 0..3 links, sometimes to missing activities
    const ids: string[] = [];
    for (let i = 0; i < k; i++) ids.push(r() < 0.1 ? `missing${i}` : `a${Math.floor(r() * nAct)}`);
    links.set(`e${e}`, ids);
  }
  return { acts, links };
}

describe('FourDTimeIndex', () => {
  it('matches resolveElementStatus at random, boundary and out-of-range times, in any seek order', () => {
    for (const seed of [1, 2, 3]) {
      const { acts, links } = randomScene(seed, 400, 60);
      const index = new FourDTimeIndex(links, acts);
      const r = rng(seed * 7);
      const times: number[] = [T0 - 5 * DAY, T0 + 200 * DAY];
      for (let i = 0; i < 60; i++) {
        const d = T0 + Math.floor(r() * 75) * DAY;
        times.push(d, d - 1, d + 1, d + 0.5, d + DAY / 2);
      }
      for (let i = times.length - 1; i > 0; i--) {
        const j = Math.floor(r() * (i + 1));
        [times[i], times[j]] = [times[j]!, times[i]!];
      }
      const mismatches: string[] = [];
      for (const t of times) {
        index.seek(t);
        for (const [elId] of links) {
          const want = resolveElementStatus(elId, t, links, acts);
          // Plain compare: a per-element expect() is ~360k calls and times out under CI load.
          if (FOURD_STATUS_BY_CODE[index.stateOf(elId)] !== want) mismatches.push(`${elId}@${t}`);
        }
      }
      expect(mismatches.slice(0, 5)).toEqual([]);
    }
  });

  it('returns exactly the rows whose state changed between two seeks', () => {
    const { acts, links } = randomScene(11, 500, 80);
    const index = new FourDTimeIndex(links, acts);
    let prev = new Map(index.ids.map((id) => [id, index.stateOf(id)]));
    const r = rng(99);
    for (let i = 0; i < 60; i++) {
      const t = T0 + (r() * 80 - 5) * DAY;
      const changed = new Set(Array.from(index.seek(t), (row) => index.ids[row]!));
      for (const id of index.ids) {
        const moved = index.stateOf(id) !== prev.get(id);
        expect(changed.has(id), id).toBe(moved);
      }
      prev = new Map(index.ids.map((id) => [id, index.stateOf(id)]));
    }
  });

  it('a one-day scrub step touches only the elements of activities starting or ending that day', () => {
    const acts = new Map<string, FourDActivity>();
    const links = new Map<string, string[]>();
    for (let a = 0; a < 1000; a++) {
      acts.set(`a${a}`, { id: `a${a}`, name: '', start_date: iso(T0 + a * DAY), end_date: iso(T0 + a * DAY + 2 * DAY) });
      for (let k = 0; k < 50; k++) links.set(`e${a}_${k}`, [`a${a}`]);
    }
    const index = new FourDTimeIndex(links, acts);
    index.seek(T0 + 500 * DAY);
    // Day 501: a501 starts (50 elements), a498 ended after day 500 (50 elements).
    expect(index.seek(T0 + 501 * DAY).length).toBe(100);
    // One hour later a499 (inclusive end on day 501) completes: 50 elements.
    expect(index.seek(T0 + 501 * DAY + 3600_000).length).toBe(50);
    expect(index.seek(T0 + 501 * DAY + 7200_000).length).toBe(0);
  });

  it('keeps elements with no valid linked activity unlinked and skips empty link lists', () => {
    const acts = new Map<string, FourDActivity>([['a', { id: 'a', name: '', start_date: iso(T0), end_date: iso(T0 + DAY) }]]);
    const links = new Map<string, string[]>([['x', ['nope']], ['y', []], ['z', ['a', 'nope']]]);
    const index = new FourDTimeIndex(links, acts);
    index.seek(T0);
    expect(index.stateOf('x')).toBe(0);
    expect(index.stateOf('y')).toBe(0);
    expect(FOURD_STATUS_BY_CODE[index.stateOf('z')]).toBe('in_progress');
  });

  it('treats a window with end < start as not started until its start, like the resolver', () => {
    const acts = new Map<string, FourDActivity>([
      ['a', { id: 'a', name: '', start_date: iso(T0 + 10 * DAY), end_date: iso(T0 + 5 * DAY) }],
    ]);
    const links = new Map<string, string[]>([['x', ['a']]]);
    const index = new FourDTimeIndex(links, acts);
    for (const t of [T0, T0 + 7 * DAY, T0 + 10 * DAY, T0 + 11 * DAY]) {
      index.seek(t);
      expect(FOURD_STATUS_BY_CODE[index.stateOf('x')]).toBe(resolveElementStatus('x', t, links, acts));
    }
  });

  it('seek(NaN) matches the resolver and recovers on the next finite seek', () => {
    const { acts, links } = randomScene(5, 200, 30);
    const index = new FourDTimeIndex(links, acts);
    index.seek(T0 + 20 * DAY);
    const changed = index.seek(NaN);
    for (const id of links.keys()) {
      expect(FOURD_STATUS_BY_CODE[index.stateOf(id)]).toBe(resolveElementStatus(id, NaN, links, acts));
    }
    expect(changed.length).toBeGreaterThan(0);
    index.seek(T0 + 30 * DAY);
    for (const id of links.keys()) {
      expect(FOURD_STATUS_BY_CODE[index.stateOf(id)]).toBe(resolveElementStatus(id, T0 + 30 * DAY, links, acts));
    }
  });

  it('builds a hub element linked to thousands of activities without quadratic cost', () => {
    const acts = new Map<string, FourDActivity>();
    const ids: string[] = [];
    for (let a = 0; a < 60000; a++) {
      acts.set(`a${a}`, { id: `a${a}`, name: '', start_date: iso(T0 + (a % 300) * DAY), end_date: iso(T0 + (a % 300) * DAY + DAY) });
      ids.push(`a${a}`);
    }
    const t = performance.now();
    const index = new FourDTimeIndex(new Map([['hub', ids]]), acts);
    expect(performance.now() - t).toBeLessThan(3000);
    index.seek(T0 + 400 * DAY);
    expect(FOURD_STATUS_BY_CODE[index.stateOf('hub')]).toBe('completed');
  });

  it('handles empty index, repeated seeks and seeking before the first event after advancing', () => {
    const empty = new FourDTimeIndex(new Map(), new Map());
    expect(empty.seek(T0).length).toBe(0);
    const acts = new Map<string, FourDActivity>([
      ['a', { id: 'a', name: '', start_date: iso(T0 + 5 * DAY), end_date: iso(T0 + 8 * DAY) }],
    ]);
    const index = new FourDTimeIndex(new Map([['e', ['a']]]), acts);
    expect(index.seek(T0 + 6 * DAY).length).toBe(1);
    expect(index.seek(T0 + 6 * DAY).length).toBe(0);
    expect(index.seek(T0 + 20 * DAY).length).toBe(1);
    expect(index.seek(T0 - 10 * DAY).length).toBe(1);
    expect(FOURD_STATUS_BY_CODE[index.stateOf('e')]).toBe('not_started');
    expect(index.seek(T0 - 20 * DAY).length).toBe(0);
  });
});

describe('needsFull4dPaint', () => {
  const base = { index: {}, epoch: 3, mgr: {}, geometry: 1 };
  it('is delta-only when nothing changed', () => {
    expect(needsFull4dPaint(base, { ...base })).toBe(false);
  });
  it('goes full when geometry arrives late, colours were reset, or the index/manager changed', () => {
    expect(needsFull4dPaint(base, { ...base, geometry: 2 })).toBe(true);
    expect(needsFull4dPaint(base, { ...base, epoch: 4 })).toBe(true);
    expect(needsFull4dPaint(base, { ...base, index: {} })).toBe(true);
    expect(needsFull4dPaint(base, { ...base, mgr: {} })).toBe(true);
    expect(needsFull4dPaint(base, { ...base, looks: [] })).toBe(true);
  });
});
