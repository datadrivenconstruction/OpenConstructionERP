// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Layout preview for roll and sheet goods: the region, the strips or units laid
 * on it, the seams, and the cut pieces. Pure SVG, theme tokens only, so it reads
 * in light and dark and scales from a phone to a wall display.
 */

import { useId, useMemo } from 'react';
import type { Pt, RollPlan, SheetPlan } from './materialsApi';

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

export function LayoutPreview({ kind, plan, label }: Plan & { label: string }) {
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
            <path
              key={`${s.strip}-${s.rect[0]?.[0]}`}
              d={path(s.rect)}
              className={s.strip % 2 ? 'fill-oe-blue/15' : 'fill-oe-blue/30'}
              data-testid="roll-strip"
            />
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
      {kind === 'rolls' &&
        (plan as RollPlan).seams.map((m, i) => (
          <line
            key={i}
            x1={m.a[0]}
            y1={m.a[1]}
            x2={m.b[0]}
            y2={m.b[1]}
            className="stroke-semantic-error"
            strokeWidth={hair * 2.5}
            strokeDasharray={`${hair * 8} ${hair * 5}`}
            data-testid="roll-seam"
          />
        ))}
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
