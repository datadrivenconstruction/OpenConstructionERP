// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** The two sheets of a seam in takeoff space: outlines, the seam line, matched and unmatched linework. */

import { useMemo } from 'react';
import type { Pt, SeamCheck, StitchResult, StitchSheetIn } from './materialsApi';

type Pose = StitchResult['poses'][string];

export function applyPose(p: Pose, [x, y]: Pt): Pt {
  const c = Math.cos((p.theta_deg * Math.PI) / 180);
  const s = Math.sin((p.theta_deg * Math.PI) / 180);
  return [p.scale * (c * x - s * y) + p.tx, p.scale * (s * x + c * y) + p.ty];
}

export function outline(sheet: StitchSheetIn, pose: Pose): Pt[] {
  return ([[0, 0], [sheet.width, 0], [sheet.width, sheet.height], [0, sheet.height]] as Pt[]).map((p) => applyPose(pose, p));
}

const d = (pts: Pt[]) => pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x} ${y}`).join(' ') + ' Z';

export function SeamPreview({ sheets, poses, check, label }: { sheets: StitchSheetIn[]; poses: StitchResult['poses']; check: SeamCheck; label: string }) {
  const shapes = useMemo(
    () => [check.a, check.b].map((id) => ({ id, pts: sheets.find((s) => s.id === id) && poses[id] ? outline(sheets.find((s) => s.id === id)!, poses[id]) : [] })),
    [sheets, poses, check.a, check.b],
  );
  const all = shapes.flatMap((s) => s.pts);
  if (all.length === 0) return null;
  const xs = all.map((p) => p[0]);
  const ys = all.map((p) => p[1]);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const span = Math.max(x1 - x0, y1 - y0) || 1;
  const pad = span * 0.05;
  const hair = span / 500;
  const dot = span / 90;
  const bad = check.status !== 'verified';
  return (
    <svg viewBox={`${x0 - pad} ${y0 - pad} ${x1 - x0 + 2 * pad} ${y1 - y0 + 2 * pad}`} role="img" aria-label={label} className="max-h-72 w-full rounded-lg border border-border bg-surface-secondary/40" data-testid="seam-preview">
      {shapes.map((s, i) => (
        <path key={s.id} d={d(s.pts)} className={i === 0 ? 'fill-oe-blue/10 stroke-oe-blue' : 'fill-semantic-success/10 stroke-semantic-success'} strokeWidth={hair * 2} />
      ))}
      {check.seam.length === 2 && (
        <line x1={check.seam[0]![0]} y1={check.seam[0]![1]} x2={check.seam[1]![0]} y2={check.seam[1]![1]} className={bad ? 'stroke-semantic-warning' : 'stroke-content-primary'} strokeWidth={hair * 3} strokeDasharray={`${hair * 10} ${hair * 6}`} />
      )}
      {check.pairs.map((p, i) => (
        <g key={i} data-testid="seam-pair">
          <line x1={p.a[0]} y1={p.a[1]} x2={p.b[0]} y2={p.b[1]} className="stroke-semantic-success" strokeWidth={hair * 2} />
          <circle cx={p.a[0]} cy={p.a[1]} r={dot} className="fill-semantic-success" />
        </g>
      ))}
      {check.unmatched.map((u, i) => (
        <circle key={i} cx={u.at[0]} cy={u.at[1]} r={dot} className="fill-semantic-error" data-testid="seam-unmatched" />
      ))}
    </svg>
  );
}
