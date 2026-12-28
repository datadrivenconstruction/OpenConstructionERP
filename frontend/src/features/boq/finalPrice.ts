// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Charges that are a share of the final price they are themselves part of.
 *
 * Mirrors `backend/app/modules/boq/final_price.py`, which is the authority and
 * explains the method. Used between a keystroke and the server's answer. Exact
 * integers throughout, no import, so it can be checked on its own against
 * `backend/tests/fixtures/final_price_vectors.json`.
 */

export const FINAL_PRICE = 'final_price';

/** The markup fields the solver reads. */
export interface PricedLine {
  markup_type?: string | null;
  apply_to?: string | null;
  category?: string | null;
  percentage?: number | string | null;
  is_active?: boolean;
  metadata?: Record<string, unknown> | null;
}

export interface Settlement {
  total: string;
  amounts: string[];
  /** What each charge was taken on. */
  bases: string[];
}

export function isFinalPrice(m: PricedLine): boolean {
  const type = m.markup_type || 'percentage';
  return m.is_active !== false && m.apply_to === FINAL_PRICE && (type === 'percentage' || type === 'banded');
}

/** A tax on the running total, such as VAT: added below the final price, not part of it. */
export function isTaxOnTop(m: PricedLine): boolean {
  return m.is_active !== false && m.category === 'tax' && (m.apply_to === 'cumulative' || m.apply_to === 'subtotal');
}

/** Lines inside the price first, then the charges on it, then the taxes on top. */
export function settlementOrder<T extends PricedLine>(lines: readonly T[]): T[] {
  const rank = (m: T) => (isFinalPrice(m) ? 1 : isTaxOnTop(m) ? 2 : 0);
  return [...lines].sort((a, b) => rank(a) - rank(b));
}

// ── Exact fractions ─────────────────────────────────────────────────────────

interface Frac {
  n: bigint;
  d: bigint;
}

const ZERO: Frac = { n: 0n, d: 1n };
const abs = (v: bigint) => (v < 0n ? -v : v);

function frac(n: bigint, d: bigint): Frac {
  let a = abs(n);
  let b = abs(d);
  while (b) [a, b] = [b, a % b];
  const g = a || 1n;
  return d < 0n ? { n: -n / g, d: -d / g } : { n: n / g, d: d / g };
}

const add = (a: Frac, b: Frac) => frac(a.n * b.d + b.n * a.d, a.d * b.d);
const sub = (a: Frac, b: Frac) => frac(a.n * b.d - b.n * a.d, a.d * b.d);
const mul = (a: Frac, b: Frac) => frac(a.n * b.n, a.d * b.d);
const div = (a: Frac, b: Frac) => frac(a.n * b.d, a.d * b.n);
const cmp = (a: Frac, b: Frac) => (a.n * b.d < b.n * a.d ? -1 : a.n * b.d > b.n * a.d ? 1 : 0);
const max = (a: Frac, b: Frac) => (cmp(a, b) >= 0 ? a : b);
const min = (a: Frac, b: Frac) => (cmp(a, b) <= 0 ? a : b);

/** A decimal as an exact fraction, or null when it is not a plain number. */
function parse(value: unknown): Frac | null {
  if (typeof value !== 'number' && typeof value !== 'string') return null;
  // A live sum is a float; past six decimals it carries only float noise.
  const text = typeof value === 'number' ? (Number.isFinite(value) ? value.toFixed(6) : '') : value.trim();
  const found = /^([+-]?)(\d*)(?:\.(\d*))?$/.exec(text);
  if (!found || !(found[2] || found[3])) return null;
  const digits = found[3] ?? '';
  const n = BigInt(`${found[2] ?? ''}${digits}` || '0');
  return frac(found[1] === '-' ? -n : n, 10n ** BigInt(digits.length));
}

function positive(value: unknown): Frac | null {
  const f = parse(value);
  return f && f.n > 0n ? f : null;
}

/** Nearest multiple of `step`, halves away from zero. */
function roundTo(value: Frac, step: Frac): Frac {
  const units = div(value, step);
  const whole = (2n * abs(units.n) + units.d) / (2n * units.d);
  return mul({ n: units.n < 0n ? -whole : whole, d: 1n }, step);
}

/** As decimal text; every amount here is a multiple of a decimal step, so this is exact. */
function text(value: Frac): string {
  let places = 0;
  let scale = 1n;
  while ((value.n * scale) % value.d !== 0n && places < 12) {
    places += 1;
    scale *= 10n;
  }
  const digits = abs((value.n * scale) / value.d).toString().padStart(places + 1, '0');
  const sign = value.n < 0n ? '-' : '';
  return places ? `${sign}${digits.slice(0, -places)}.${digits.slice(-places)}` : `${sign}${digits}`;
}

// ── Charges ─────────────────────────────────────────────────────────────────

interface Charge {
  bands: Array<{ top: Frac | null; rate: Frac }>;
  deduction: Frac;
  minimum: Frac;
  threshold: Frac | null;
  step: Frac | null;
}

const PERCENT: Frac = { n: 1n, d: 100n };

function chargeOf(m: PricedLine): Charge {
  const meta = m.metadata ?? {};
  let bands: Charge['bands'] = [];
  if ((m.markup_type || 'percentage') === 'percentage') {
    bands = [{ top: null, rate: mul(parse(m.percentage ?? 0) ?? ZERO, PERCENT) }];
  } else if (Array.isArray(meta.bands)) {
    for (const entry of meta.bands as unknown[]) {
      if (!entry || typeof entry !== 'object') continue;
      const row = entry as Record<string, unknown>;
      const rate = parse(row.percentage ?? 0);
      const open = row.up_to === null || row.up_to === undefined || String(row.up_to).trim() === '';
      const top = open ? null : parse(row.up_to);
      if (!rate || (!open && !top)) continue;
      bands.push({ top, rate: mul(rate, PERCENT) });
    }
    bands.sort((a, b) => (a.top === null ? (b.top === null ? 0 : 1) : b.top === null ? -1 : cmp(a.top, b.top)));
  }
  return {
    bands,
    deduction: positive(meta.base_deduction) ?? ZERO,
    minimum: positive(meta.minimum_amount) ?? ZERO,
    threshold: parse(meta.threshold_amount),
    step: positive(meta.rounding_step),
  };
}

function tariff(c: Charge, base: Frac): Frac {
  let total = ZERO;
  let lower = ZERO;
  for (const { top, rate } of c.bands) {
    const upper = top === null ? base : min(base, top);
    if (cmp(upper, lower) <= 0) continue;
    total = add(total, mul(sub(upper, lower), rate));
    lower = upper;
    if (cmp(lower, base) >= 0) break;
  }
  return total;
}

const baseOf = (c: Charge, price: Frac) => max(ZERO, sub(price, c.deduction));
const valueOf = (c: Charge, price: Frac) => max(c.minimum, tariff(c, baseOf(c, price)));

function corners(c: Charge): Frac[] {
  const out = [c.deduction];
  let paid = ZERO;
  let lower = ZERO;
  for (const { top, rate } of c.bands) {
    if (top !== null && cmp(top, lower) <= 0) continue;
    const gain = top === null ? null : mul(sub(top, lower), rate);
    if (rate.n > 0n && cmp(paid, c.minimum) < 0 && (gain === null || cmp(add(paid, gain), c.minimum) >= 0)) {
      out.push(add(add(c.deduction, lower), div(sub(c.minimum, paid), rate)));
    }
    if (top === null || gain === null) break;
    out.push(add(c.deduction, top));
    paid = add(paid, gain);
    lower = top;
  }
  return out;
}

/** The one price with `price - charges(price) === before`, or null when there need not be one. */
function solveExact(before: Frac, charges: Charge[]): Frac | null {
  const left = (price: Frac) => charges.reduce((rest, c) => sub(rest, valueOf(c, price)), price);
  const points = [ZERO, ...charges.flatMap(corners)]
    .sort(cmp)
    .filter((p, i, all) => i === 0 || cmp(p, all[i - 1]!) !== 0);
  const pieces = points.map((start, i) => {
    const end = points[i + 1] ?? add(start, { n: 1n, d: 1n });
    const at = left(start);
    return { start, at, slope: div(sub(left(end), at), sub(end, start)) };
  });
  if (pieces.some((p) => p.slope.n <= 0n)) return null;
  const piece = [...pieces].reverse().find((p) => cmp(p.at, before) <= 0);
  return piece ? add(piece.start, div(sub(before, piece.at), piece.slope)) : null;
}

/** Whether the lines on the final price leave a price to find. */
export function canSettle(lines: readonly PricedLine[]): boolean {
  const charges = lines.filter(isFinalPrice).map(chargeOf);
  if (charges.some((c) => c.bands.some((b) => b.rate.n < 0n))) return false;
  return charges.length === 0 || solveExact(ZERO, charges) !== null;
}

/**
 * Final price and the amount of each line, or null when the rates reach 100 %.
 *
 * `before` is the price without these lines, `moneyStep` the currency's smallest unit.
 */
export function settleFinalPrice(
  before: number | string,
  lines: readonly PricedLine[],
  moneyStep = '0.01',
): Settlement | null {
  if (!canSettle(lines)) return null;
  const start = parse(before) ?? ZERO;
  const step = positive(moneyStep) ?? { n: 1n, d: 100n };
  const charges = lines.map(chargeOf);
  if (start.n <= 0n || !charges.length) {
    return { total: text(start), amounts: charges.map(() => '0'), bases: charges.map(() => text(start)) };
  }

  let live = charges.map((c) => c.threshold === null);
  let exact: Frac | null = null;
  for (let pass = 0; pass <= charges.length; pass++) {
    exact = solveExact(start, charges.filter((_, i) => live[i]));
    if (!exact) return null;
    const price = exact;
    const due = charges.map((c, i) => live[i]! || cmp(baseOf(c, price), c.threshold ?? ZERO) > 0);
    if (due.every((on, i) => on === live[i])) break;
    live = due;
  }

  let price = exact!;
  for (let round = 0; round < 10_000; round++) {
    const printed = roundTo(price, step);
    const amounts = charges.map((c, i) => roundTo(live[i] ? valueOf(c, printed) : ZERO, c.step ?? step));
    const next = amounts.reduce(add, start);
    if (cmp(next, price) === 0) {
      return {
        total: text(next),
        amounts: amounts.map(text),
        bases: charges.map((c) => text(baseOf(c, printed))),
      };
    }
    price = next;
  }
  return null;
}

/** An amount to the currency's smallest unit, halves away from zero, as the server rounds it. */
export function roundMoney(value: number, moneyStep = '0.01'): number {
  return Number(text(roundTo(parse(value) ?? ZERO, positive(moneyStep) ?? { n: 1n, d: 100n })));
}

/** Minimum and rounding of a rate card on a base that is already known. */
export function cardAmount(base: number, line: PricedLine): number {
  if (!(base > 0)) return 0;
  const c = chargeOf(line);
  const value = valueOf({ ...c, deduction: ZERO }, parse(base) ?? ZERO);
  return Number(text(roundTo(value, c.step ?? { n: 1n, d: 1_000_000n })));
}
