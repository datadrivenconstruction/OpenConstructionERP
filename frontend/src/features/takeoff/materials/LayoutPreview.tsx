// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Layout preview for roll and sheet goods: the region, the strips or units laid
 * on it, the seams, and the cut pieces. Pure SVG, theme tokens only, so it reads
 * in light and dark and scales from a phone to a wall display.
 */

import { useId, useMemo } from 'react';
import type { Pt, RollPlan, SheetPlan } from './materialsApi';
import { formatFixedDigits } from '../lib/measurement-format';

type Plan = { kind: 'rolls'; plan: RollPlan } | { kind: 'sheets'; plan: SheetPlan };

const path = (pts: Pt[]) => pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x} ${y}`).join(' ') + ' Z';

/** Viewport with 4 % padding around the region; y grows downward like the sheet. */
export function viewBoxFor(poly: Pt[]): string {
  const xs = poly.map((p) => p[0]);
  const ys = poly.map((p) => p[1]);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const pad = Math.max(x1 - x0, y1 - y0) * 0.04 || 1;
  return `${x0 - pad} ${y0 - pad} ${x1 - x0 + 2 * pad} ${y1 - y0 + 2 * pad}`;
}

export function LayoutPreview({ kind, plan, label, unit = 'm' }: Plan & { label: string; unit?: string }) {
  const clip = useId();
  const poly = plan.polygon;
  const vb = useMemo(() => viewBoxFor(poly), [poly]);
  const span = useMemo(() => Math.max(...poly.map((p) => p[0])) - Math.min(...poly.map((p) => p[0])) || 1, [poly]);
  const hair = span / 400; // keeps strokes hairline at any zoom

  if (poly.length < 3) {
    return <div className="oe-empty text-sm text-content-tertiary" data-testid="layout-empty" />;
  }
  const grid = kind === 'sheets' ? (plan as SheetPlan).grid : null;
  return (
    <svg
      viewBox={vb}
      role="img"
      aria-label={label}
      className="h-auto w-full max-h-[70vh] rounded-lg border border-border bg-surface-secondary/40"
      data-testid="layout-preview"
    >
      <defs>
        <clipPath id={clip}>
          <path d={path(poly)} />
        </clipPath>
      </defs>
      <path d={path(poly)} className="fill-surface-primary" />
      <g clipPath={`url(#${clip})`}>
        {kind === 'rolls' &&
          (plan as RollPlan).strips.map((s) => (
            <path key={s.strip} d={path(s.rect)} className={s.strip % 2 ? 'fill-oe-blue/10' : 'fill-oe-blue/25'} data-testid="roll-strip" />
          ))}
        {grid && <SheetGrid grid={grid} poly={poly} hair={hair} />}
        {kind === 'sheets' &&
          (plan as SheetPlan).cut_pieces.map((c, i) => (
            <path
              key={i}
              d={path(c.polygon)}
              className={c.source === 'offcut' ? 'fill-semantic-success/35' : 'fill-semantic-warning/35'}
              stroke="currentColor"
              strokeWidth={hair}
              data-testid="cut-piece"
            />
          ))}
      </g>
      {kind === 'rolls' && <RollAnnotations plan={plan as RollPlan} hair={hair} span={span} unit={unit} />}
      {(kind === 'sheets' ? (plan as SheetPlan).holes : []).map((h, i) => (
        <path key={i} d={path(h)} className="fill-surface-secondary stroke-content-tertiary" strokeWidth={hair} />
      ))}
      <path d={path(poly)} fill="none" className="stroke-content-primary" strokeWidth={hair * 2} />
    </svg>
  );
}

/** Joint lines as one SVG pattern in the layout frame (constant cost at any room size). */
function SheetGrid({ grid, poly, hair }: { grid: SheetPlan['grid']; poly: Pt[]; hair: number }) {
  const id = useId();
  const px = grid.width + grid.gap;
  const py = grid.height + grid.gap;
  const shift = grid.pattern === 'running' ? grid.stagger * px : 0;
  const reach = Math.max(...poly.map((p) => Math.hypot(p[0], p[1]))) * 2 + px * 4;
  const [ox, oy] = grid.origin_layout;
  return (
    <>
      <defs>
        <pattern id={id} width={px} height={py * 2} x={ox} y={oy} patternUnits="userSpaceOnUse" patternTransform={`rotate(${grid.angle_deg})`}>
          <path
            d={`M0 0H${px}M0 ${py}H${px}M0 ${py * 2}H${px}M0 0V${py}M${shift} ${py}V${py * 2}`}
            fill="none"
            className="stroke-content-tertiary"
            strokeOpacity={0.6}
            strokeWidth={hair}
          />
        </pattern>
      </defs>
      <rect x={-reach} y={-reach} width={reach * 2} height={reach * 2} fill={`url(#${id})`} data-testid="sheet-grid" />
    </>
  );
}

const fmt = (n: number) => (n >= 10 ? formatFixedDigits(n, 1) : formatFixedDigits(n, 2));
const halo = { paintOrder: 'stroke', strokeLinejoin: 'round', letterSpacing: 'normal', wordSpacing: 'normal', direction: 'ltr', unicodeBidi: 'plaintext' } as const;

/** Seams as fine lines with their lengths, roll numbers inside strips, and the width of any narrow strip. */
function RollAnnotations({ plan, hair, span, unit }: { plan: RollPlan; hair: number; span: number; unit: string }) {
  const fs = span / 42;
  const rollOf = new Map<number, number[]>();
  for (const c of plan.cut_list ?? []) rollOf.set(c.strip, [...new Set([...(rollOf.get(c.strip) ?? []), c.roll])]);
  const rad = (plan.direction_deg * Math.PI) / 180;
  const vs = plan.polygon.map(([x, y]) => -x * Math.sin(rad) + y * Math.cos(rad)); // across-strip coordinate
  const [vLo, vHi] = [Math.min(...vs), Math.max(...vs)];
  const widest = Math.max(...plan.strips.map((s) => Math.abs(s.v2 - s.v1)), 0);
  return (
    <>
      {plan.seams.map((m, i) => {
        const len = Math.hypot(m.b[0] - m.a[0], m.b[1] - m.a[1]);
        return (
          <g key={i} data-testid="roll-seam">
            <line x1={m.a[0]} y1={m.a[1]} x2={m.b[0]} y2={m.b[1]} className="stroke-content-secondary" strokeOpacity={0.75} strokeWidth={hair * 1.1} strokeDasharray={`${hair * 5} ${hair * 3}`} />
            <text x={(m.a[0] + m.b[0]) / 2} y={(m.a[1] + m.b[1]) / 2 - fs * 0.5} fontSize={fs * 0.85} textAnchor="middle" className="fill-content-secondary stroke-surface-primary" strokeWidth={fs * 0.35} style={halo} data-testid="roll-seam-label">
              {fmt(len)} {unit}
            </text>
          </g>
        );
      })}
      {plan.strips.map((s) => {
        const w = Math.max(0, Math.min(Math.max(s.v1, s.v2), vHi) - Math.max(Math.min(s.v1, s.v2), vLo)); // the part inside the room
        const vMid = (Math.max(Math.min(s.v1, s.v2), vLo) + Math.min(Math.max(s.v1, s.v2), vHi)) / 2;
        const aMid = (s.lo + s.hi) / 2;
        const cx = aMid * Math.cos(rad) - vMid * Math.sin(rad);
        const cy = aMid * Math.sin(rad) + vMid * Math.cos(rad);
        const narrow = widest > 0 && w < widest * 0.6;
        const rolls = rollOf.get(s.strip + 1) ?? [];
        return (
          <g key={s.strip} data-testid="roll-strip-label">
            <text x={cx} y={cy} fontSize={narrow ? fs * 0.8 : fs} textAnchor="middle" dominantBaseline="middle" className="fill-content-primary stroke-surface-primary" strokeWidth={fs * 0.35} style={halo}>
              {`${rolls.length ? `R${rolls.join('/')} · ` : ''}S${s.strip + 1}`}
              {narrow && (
                <tspan className="fill-semantic-warning" data-testid="roll-narrow-width">
                  {` · ${fmt(w)} ${unit}`}
                </tspan>
              )}
            </text>
          </g>
        );
      })}
    </>
  );
}
