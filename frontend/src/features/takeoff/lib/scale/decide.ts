// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Scale decision: combine independent readings of the sheet scale into
 * apply / ask / keep. Mirrors `decide_scale` in
 * `backend/app/modules/takeoff/scale_detect.py` (same rules, same tests).
 *
 * Policy: the result is only ever a suggestion. `apply` means "prefill and ask
 * for one click", never "write the scale".
 */

export const SIGNAL_KINDS = ['printed_note', 'title_block', 'dimension', 'scale_bar'] as const;
export type SignalKind = (typeof SIGNAL_KINDS)[number];

export interface ScaleSignal {
  kind: SignalKind;
  ratio: number;
  confidence: number;
  evidence?: string;
  /** Viewport id when the reading belongs to one view of the sheet. */
  region?: string;
  /** Where on the sheet (viewer units), for highlighting the evidence. */
  bbox?: [number, number, number, number];
}

export interface ScaleChoice {
  ratio: number;
  label: string;
  confidence: number;
  kinds: SignalKind[];
  evidence: string[];
  regions: string[];
}

export type DecisionKind = 'apply' | 'ask' | 'keep';
export type DecisionReason =
  | 'agree' | 'agree_over_minority' | 'single_signal' | 'low_confidence'
  | 'conflict' | 'multiple_views' | 'not_to_scale' | 'no_signals'
  | 'matches_manual' | 'manual_no_evidence' | 'conflict_with_manual';

export interface ScaleDecision {
  decision: DecisionKind;
  reason: DecisionReason;
  ratio: number | null;
  label: string | null;
  confidence: number;
  agreeing: SignalKind[];
  choices: ScaleChoice[];
  nts: boolean;
  conflictsWithHuman: boolean;
}

export const STANDARD_RATIOS = [
  1, 2, 5, 10, 20, 25, 50, 75, 100, 125, 150, 200, 250, 300, 400, 500, 750, 1000, 1250, 1500,
  2000, 2500, 5000, 10000, 12, 16, 24, 32, 48, 64, 96, 128, 192, 240, 360, 480, 600, 720, 960,
] as const;
const SNAP_TOL = 0.04;
export const AGREE_TOL = 0.04;

export function snapRatio(ratio: number): number {
  if (!(ratio > 0)) return 0;
  let best: number = STANDARD_RATIOS[0];
  let bestRel = Infinity;
  for (const r of STANDARD_RATIOS) {
    const rel = Math.abs(r - ratio) / r;
    if (rel < bestRel) {
      bestRel = rel;
      best = r;
    }
  }
  return bestRel <= SNAP_TOL ? best : Math.round(ratio);
}

export function ratiosAgree(a: number, b: number, tol = AGREE_TOL): boolean {
  if (!(a > 0) || !(b > 0)) return false;
  return Math.abs(a - b) / Math.max(a, b) <= tol;
}

function combinedConfidence(cl: ScaleSignal[]): number {
  const best = new Map<SignalKind, number>();
  for (const s of cl) best.set(s.kind, Math.max(best.get(s.kind) ?? 0, s.confidence));
  let miss = 1;
  for (const v of best.values()) miss *= 1 - Math.min(v, 0.97);
  return Math.round(Math.min(0.99, 1 - miss) * 1000) / 1000;
}

const kindsOf = (cl: ScaleSignal[]): SignalKind[] =>
  [...new Set(cl.map((x) => x.kind))].sort((a, b) => SIGNAL_KINDS.indexOf(a) - SIGNAL_KINDS.indexOf(b));

export function decideScale(
  signals: readonly ScaleSignal[],
  opts: { nts?: boolean; humanRatio?: number | null } = {},
): ScaleDecision {
  const nts = !!opts.nts;
  const valid = signals.filter(
    (s) => s.ratio > 0 && SIGNAL_KINDS.includes(s.kind) && s.confidence >= 0 && s.confidence <= 1,
  );
  const clusters: ScaleSignal[][] = [];
  for (const sig of [...valid].sort((a, b) => b.confidence - a.confidence)) {
    const hit = clusters.find((cl) => ratiosAgree(cl[0]!.ratio, sig.ratio));
    if (hit) hit.push(sig);
    else clusters.push([sig]);
  }
  const score = (cl: ScaleSignal[]): [number, number] => [kindsOf(cl).length, Math.max(...cl.map((x) => x.confidence))];
  clusters.sort((a, b) => {
    const [ka, ca] = score(a);
    const [kb, cb] = score(b);
    return kb - ka || cb - ca;
  });
  const choices: ScaleChoice[] = clusters.map((cl) => {
    const r = snapRatio(cl[0]!.ratio);
    return {
      ratio: r,
      label: `1:${r}`,
      confidence: combinedConfidence(cl),
      kinds: kindsOf(cl),
      evidence: cl.map((x) => x.evidence ?? '').filter(Boolean).slice(0, 4),
      regions: [...new Set(cl.map((x) => x.region).filter((x): x is string => !!x))].sort(),
    };
  });
  const mk = (
    decision: DecisionKind, reason: DecisionReason, top: ScaleChoice | null, extra: Partial<ScaleDecision> = {},
  ): ScaleDecision => ({
    decision, reason, ratio: null, label: null, confidence: top?.confidence ?? 0, agreeing: [],
    choices, nts, conflictsWithHuman: false, ...extra,
  });

  const human = opts.humanRatio;
  if (human && human > 0) {
    const match = choices.find((c) => ratiosAgree(c.ratio, human));
    const strongOther = choices.filter((c) => c !== match && (c.kinds.length >= 2 || c.confidence >= 0.9));
    if (match || strongOther.length === 0) {
      const r = snapRatio(human);
      return mk('keep', match ? 'matches_manual' : 'manual_no_evidence', match ?? null, {
        ratio: r, label: `1:${r}`, confidence: match?.confidence ?? 1, agreeing: match?.kinds ?? [],
      });
    }
    return mk('ask', 'conflict_with_manual', null, { confidence: 0, conflictsWithHuman: true });
  }

  if (choices.length === 0) return nts ? mk('ask', 'not_to_scale', null) : mk('keep', 'no_signals', null, { nts: false });

  const top = choices[0]!;
  const others = choices.slice(1);
  const views = new Set(choices.flatMap((c) => c.regions));
  const apply = (reason: DecisionReason) =>
    mk('apply', reason, top, { ratio: top.ratio, label: top.label, agreeing: top.kinds });
  if (views.size >= 2 && choices.length >= 2) return mk('ask', 'multiple_views', top);
  if (nts && top.kinds.length < 2) return mk('ask', 'not_to_scale', top);
  if (others.length) {
    const second = others[0]!;
    const tie = top.kinds.length === second.kinds.length && top.confidence === second.confidence;
    const close = top.kinds.length === 1 && second.kinds.length === 1 && top.confidence - second.confidence < 0.2;
    if (tie || close || top.kinds.length < 2) return mk('ask', 'conflict', top);
    return apply('agree_over_minority');
  }
  if (top.kinds.length >= 2) return apply('agree');
  if (top.confidence >= 0.85) return apply('single_signal');
  return mk('ask', 'low_confidence', top);
}
