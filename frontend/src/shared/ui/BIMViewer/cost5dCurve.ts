/**
 * Pure helpers for the 5D cost overlay: pick the schedule, turn the scrub
 * cursor into an ISO date, lay the planned curve out as an SVG polyline.
 */

export interface CostCurvePoint {
  date: string;
  pv: string;
}

export interface CostCurve {
  currency: string;
  has_cost_data: boolean;
  bac: string;
  points: CostCurvePoint[];
}

export interface CurveGeometry {
  /** SVG `points` attribute of the planned curve. */
  planned: string;
  /** x of the scrub cursor (clamped to the plot). */
  cursorX: number;
  /** y for a money value in the same plot. */
  yOf: (value: number) => number;
}

const DAY_MS = 86_400_000;

/** `YYYY-MM-DD` (UTC) for a cursor timestamp - the value sent as `as_of_date`. */
export function cursorIsoDate(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10);
}

/** The schedule that owns most of the loaded activities. */
export function pickScheduleId(
  activities: readonly { schedule_id?: string | null }[],
): string | null {
  const counts = new Map<string, number>();
  for (const a of activities) {
    if (a.schedule_id) counts.set(a.schedule_id, (counts.get(a.schedule_id) ?? 0) + 1);
  }
  let best: string | null = null;
  let bestN = 0;
  for (const [id, n] of counts) {
    if (n > bestN) {
      best = id;
      bestN = n;
    }
  }
  return best;
}

export function buildCurveGeometry(
  curve: CostCurve,
  cursorDate: string,
  extraMax: number,
  width: number,
  height: number,
  mirror: boolean,
  pad = 3,
): CurveGeometry | null {
  const pts = curve.points;
  if (pts.length < 2) return null;
  const t0 = Date.parse(pts[0]!.date);
  const t1 = Date.parse(pts[pts.length - 1]!.date);
  const span = Math.max(t1 - t0, DAY_MS);
  const max = Math.max(Number(curve.bac) || 0, extraMax, ...pts.map((p) => Number(p.pv) || 0), 1);
  const innerW = width - pad * 2;
  const innerH = height - pad * 2;
  const xOf = (ms: number) => {
    const f = Math.max(0, Math.min(1, (ms - t0) / span));
    return pad + (mirror ? 1 - f : f) * innerW;
  };
  const yOf = (v: number) => pad + (1 - Math.max(0, Math.min(1, v / max))) * innerH;
  const planned = pts
    .map((p) => {
      const x = xOf(Date.parse(p.date));
      const y = yOf(Number(p.pv) || 0);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
  return { planned, cursorX: xOf(Date.parse(cursorDate)), yOf };
}
