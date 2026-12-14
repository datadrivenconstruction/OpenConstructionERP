// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * fourDTimeIndex — time-indexed 4D element state.
 *
 * Built once per (links, activities) pair: every element's status is a
 * piecewise-constant function of time, so it is stored as a sorted list of
 * state-change events in typed arrays. Seeking from t0 to t1 replays only
 * the events between the two cursors, so a scrub step costs O(changed
 * elements + log events) instead of O(all elements × linked activities).
 *
 * The status at any time is identical to `resolveElementStatus` (4dStatus.ts):
 * start inclusive, end inclusive, open-ended windows, and "completed" when a
 * window has ended and none is active.
 */

import { parseDate, type FourDActivity } from './4dStatus';
import { normalizeTaskType, taskTypeCode } from './fourDTaskTypes';

export const FOURD_UNLINKED = 0;
export const FOURD_NOT_STARTED = 1;
export const FOURD_IN_PROGRESS = 2;
export const FOURD_COMPLETED = 3;
export type FourDStateCode = 0 | 1 | 2 | 3;

export const FOURD_STATUS_BY_CODE = ['unlinked', 'not_started', 'in_progress', 'completed'] as const;

interface Window {
  s: number; // -Infinity when the activity has no start
  e: number; // +Infinity when the activity has no end
}

export class FourDTimeIndex {
  /** Element ids in index order. */
  readonly ids: readonly string[];
  /** Current status per element (index order). */
  readonly states: Uint8Array;
  /** Task type code per element (index order): the type of its earliest-starting linked activity. */
  readonly types: Uint8Array;
  readonly eventCount: number;

  private readonly initial: Uint8Array;
  private readonly evTime: Float64Array;
  private readonly evStrict: Uint8Array;
  private readonly evElem: Uint32Array;
  private readonly evState: Uint8Array;
  private readonly evPrev: Uint8Array;
  private readonly rowOf: Map<string, number>;
  private cursor = 0;
  private nanMode = false;
  private readonly stamp: Uint32Array;
  private epoch = 0;
  private readonly changedBuf: Uint32Array;
  private readonly beforeBuf: Uint8Array;

  constructor(
    activityLinks: ReadonlyMap<string, readonly string[]>,
    activitiesById: ReadonlyMap<string, FourDActivity>,
  ) {
    const winByAct = new Map<string, Window>();
    const typeByAct = new Map<string, number>();
    for (const [id, a] of activitiesById) {
      typeByAct.set(id, taskTypeCode(normalizeTaskType(a.task_type)));
      winByAct.set(id, {
        s: parseDate(a.start_date) ?? -Infinity,
        e: parseDate(a.end_date) ?? Infinity,
      });
    }

    const ids: string[] = [];
    const typeCodes: number[] = [];
    const initial: number[] = [];
    const times: number[] = [];
    const stricts: number[] = [];
    const elems: number[] = [];
    const nexts: number[] = [];
    const prevs: number[] = [];
    const windows: Window[] = [];
    // [time, strict, window index]; strict points apply just after `time`.
    const points: Array<[number, boolean, number]> = [];

    for (const [elId, actIds] of activityLinks) {
      if (!actIds || actIds.length === 0) continue;
      windows.length = 0;
      let first: Window | null = null;
      let typeCode = 0;
      for (const aid of actIds) {
        const w = winByAct.get(aid);
        if (!w) continue;
        windows.push(w);
        if (!first || w.s < first.s) {
          first = w;
          typeCode = typeByAct.get(aid) ?? 0;
        }
      }
      const row = ids.length;
      ids.push(elId);
      typeCodes.push(typeCode);
      if (windows.length === 0) {
        initial.push(FOURD_UNLINKED);
        continue;
      }

      // Per-window status is not_started -> in_progress -> completed. A window
      // with end < start never goes in_progress: it completes at its start,
      // as resolveActivityStatus checks `t < start` first. A sweep over the
      // sorted boundaries keeps the build O(L log L) for hub elements.
      let act = 0;
      let comp = 0;
      points.length = 0;
      for (let i = 0; i < windows.length; i++) {
        const w = windows[i]!;
        if (Number.isFinite(w.s)) {
          points.push([w.s, false, i]);
        } else act++;
        if (Number.isFinite(w.e) && w.e >= w.s) points.push([w.e, true, i]);
      }
      const status = (): FourDStateCode =>
        act > 0 ? FOURD_IN_PROGRESS : comp > 0 ? FOURD_COMPLETED : FOURD_NOT_STARTED;
      let cur = status();
      initial.push(cur);

      points.sort((p, q) => p[0] - q[0] || Number(p[1]) - Number(q[1]));
      for (let k = 0; k < points.length; ) {
        const t = points[k]![0];
        const strict = points[k]![1];
        for (; k < points.length && points[k]![0] === t && points[k]![1] === strict; k++) {
          const w = windows[points[k]![2]]!;
          if (strict) {
            act--;
            comp++;
          } else {
            if (w.e >= w.s) act++;
            else comp++;
          }
        }
        const next = status();
        if (next === cur) continue;
        times.push(t);
        stricts.push(strict ? 1 : 0);
        elems.push(row);
        nexts.push(next);
        prevs.push(cur);
        cur = next;
      }
    }

    const n = times.length;
    const order = new Uint32Array(n);
    for (let i = 0; i < n; i++) order[i] = i;
    // Same time: non-strict (applies at t == time) before strict (applies after).
    order.sort((a, b) => times[a]! - times[b]! || stricts[a]! - stricts[b]! || a - b);

    this.evTime = new Float64Array(n);
    this.evStrict = new Uint8Array(n);
    this.evElem = new Uint32Array(n);
    this.evState = new Uint8Array(n);
    this.evPrev = new Uint8Array(n);
    for (let i = 0; i < n; i++) {
      const k = order[i]!;
      this.evTime[i] = times[k]!;
      this.evStrict[i] = stricts[k]!;
      this.evElem[i] = elems[k]!;
      this.evState[i] = nexts[k]!;
      this.evPrev[i] = prevs[k]!;
    }
    this.eventCount = n;
    this.ids = ids;
    this.types = Uint8Array.from(typeCodes);
    this.initial = Uint8Array.from(initial);
    this.states = Uint8Array.from(initial);
    this.rowOf = new Map(ids.map((id, i) => [id, i]));
    this.stamp = new Uint32Array(ids.length);
    this.changedBuf = new Uint32Array(ids.length);
    this.beforeBuf = new Uint8Array(ids.length);
  }

  /** Number of events applied at time `t` (binary search, monotone predicate). */
  private appliedCount(t: number): number {
    let lo = 0;
    let hi = this.eventCount;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      const time = this.evTime[mid]!;
      const applied = time < t || (time === t && this.evStrict[mid] === 0);
      if (applied) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  }

  /**
   * Move to time `t`. Returns the element rows whose status differs from
   * the previous seek (a view into an internal buffer, valid until the next
   * call). Cost is proportional to the events crossed, not the element count.
   */
  seek(t: number): Uint32Array {
    if (Number.isNaN(t)) return this.fullSeek(null);
    if (this.nanMode) return this.fullSeek(this.appliedCount(t));
    const target = this.appliedCount(t);
    this.epoch = (this.epoch + 1) >>> 0 || 1;
    if (this.epoch === 1) this.stamp.fill(0);
    const before = this.beforeBuf;
    let count = 0;
    const touch = (row: number) => {
      if (this.stamp[row] !== this.epoch) {
        this.stamp[row] = this.epoch;
        before[row] = this.states[row]!;
        this.changedBuf[count++] = row;
      }
    };
    if (target > this.cursor) {
      for (let i = this.cursor; i < target; i++) {
        const row = this.evElem[i]!;
        touch(row);
        this.states[row] = this.evState[i]!;
      }
    } else {
      for (let i = this.cursor - 1; i >= target; i--) {
        const row = this.evElem[i]!;
        touch(row);
        this.states[row] = this.evPrev[i]!;
      }
    }
    this.cursor = target;
    // Drop rows that crossed events but ended where they started.
    let out = 0;
    for (let i = 0; i < count; i++) {
      const row = this.changedBuf[i]!;
      if (before[row] !== this.states[row]) this.changedBuf[out++] = row;
    }
    return this.changedBuf.subarray(0, out);
  }

  /** Rebuild states from scratch (NaN when `target` is null); returns changed rows. */
  private fullSeek(target: number | null): Uint32Array {
    const prev = this.states.slice();
    if (target === null) {
      for (let r = 0; r < this.states.length; r++) {
        this.states[r] = this.initial[r] === FOURD_UNLINKED ? FOURD_UNLINKED : FOURD_IN_PROGRESS;
      }
      this.nanMode = true;
    } else {
      this.states.set(this.initial);
      for (let i = 0; i < target; i++) this.states[this.evElem[i]!] = this.evState[i]!;
      this.cursor = target;
      this.nanMode = false;
    }
    let out = 0;
    for (let r = 0; r < prev.length; r++) if (prev[r] !== this.states[r]) this.changedBuf[out++] = r;
    return this.changedBuf.subarray(0, out);
  }

  /** Reset to the state before any event (t = -Infinity). */
  reset(): void {
    this.states.set(this.initial);
    this.cursor = 0;
    this.nanMode = false;
  }

  /** Status code of one element at the last seek; UNLINKED when not indexed. */
  stateOf(elementId: string): FourDStateCode {
    const row = this.rowOf.get(elementId);
    return row === undefined ? FOURD_UNLINKED : (this.states[row] as FourDStateCode);
  }
}

/** Whether the 4D colours must be repainted from scratch rather than by changed rows only. */
export function needsFull4dPaint(
  painted: { index: unknown; epoch: number; mgr: unknown; geometry: number; looks?: unknown },
  now: { index: unknown; epoch: number; mgr: unknown; geometry: number; looks?: unknown },
): boolean {
  return (
    painted.index !== now.index ||
    painted.epoch !== now.epoch ||
    painted.mgr !== now.mgr ||
    painted.geometry !== now.geometry ||
    painted.looks !== now.looks
  );
}
