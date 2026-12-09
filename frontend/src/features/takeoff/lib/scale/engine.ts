// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Scale intelligence for one sheet: gathers every independent reading (printed
 * notes per view, title block, dimension strings against geometry, graphic scale
 * bar) and hands them to `decideScale`. Pure given its inputs, so it is testable
 * without pdf.js.
 */
import type { VectorSheet } from '../vector/sheet';
import { detectScaleBars } from './bars';
import { decideScale, snapRatio, type ScaleDecision, type ScaleSignal } from './decide';
import { bestDimensionCluster, collectDimensionSamples } from './dimensions';
import { detectNts, effectiveRatio, parseScaleNotes } from './notes';
import { detectViewRegions, regionOfPoint, type Box, type ViewRegion } from './regions';
import { noteCandidates, type TextLine } from './text';

export interface SheetScaleInput {
  lines: readonly TextLine[];
  sheet: VectorSheet | null;
  pageWidth: number;
  pageHeight: number;
  humanRatio?: number | null;
}

export interface SheetScaleAnalysis {
  decision: ScaleDecision;
  signals: ScaleSignal[];
  regions: ViewRegion[];
}

const boxesOverlap = (a: Box, b: Box) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];

function inTitleBlock(b: Box, w: number, h: number): boolean {
  const cx = (b[0] + b[2]) / 2;
  const cy = (b[1] + b[3]) / 2;
  return cx > w * 0.72 || cy > h * 0.88;
}

export function analyzeSheetScale(input: SheetScaleInput): SheetScaleAnalysis {
  const { lines, sheet, pageWidth: W, pageHeight: H } = input;
  const regions = sheet ? detectViewRegions(sheet) : [];
  const signals: ScaleSignal[] = [];

  const seen: Array<{ ratio: number; bbox: Box; sig: ScaleSignal }> = [];
  for (const cand of noteCandidates(lines)) {
    for (const n of parseScaleNotes(cand.text)) {
      const eff = effectiveRatio(n.ratio, n.paper, W, H);
      const confidence = eff.rescaled ? 0.88 : n.keyword ? 0.95 : 0.7;
      const dup = seen.find((s) => s.ratio === eff.ratio && boxesOverlap(s.bbox, cand.bbox));
      if (dup) {
        // The same note read as a single line and as a joined caption: keep the stronger reading.
        if (confidence > dup.sig.confidence) Object.assign(dup.sig, { confidence, kind: dup.sig.kind });
        continue;
      }
      const cx = (cand.bbox[0] + cand.bbox[2]) / 2;
      const cy = (cand.bbox[1] + cand.bbox[3]) / 2;
      const region = regionOfPoint(regions, cx, cy, H);
      const title = !region && n.keyword && inTitleBlock(cand.bbox, W, H);
      const sig: ScaleSignal = {
        kind: title ? 'title_block' : 'printed_note',
        ratio: eff.ratio,
        confidence,
        evidence: eff.rescaled ? `${n.evidence} (rescaled for this paper)` : n.evidence,
        region,
        bbox: cand.bbox,
      };
      signals.push(sig);
      seen.push({ ratio: eff.ratio, bbox: cand.bbox, sig });
    }
  }

  if (sheet) {
    const samples = collectDimensionSamples(sheet, lines);
    // One cluster per view; samples outside any view form the page-level group.
    const groups = new Map<string | undefined, typeof samples>();
    for (const s of samples) {
      const r = regionOfPoint(regions, s.line.cx, s.line.cy, H);
      const g = groups.get(r);
      if (g) g.push(s);
      else groups.set(r, [s]);
    }
    for (const [region, group] of groups) {
      const cl = bestDimensionCluster(group, 3);
      if (!cl) continue;
      const n = cl.members.length;
      let conf = Math.min(0.85, 0.55 + 0.07 * (n - 3));
      if (cl.assumed) conf -= 0.08;
      if (!cl.standard) conf = Math.min(conf, 0.55);
      const eg = cl.members[0]!.line.str;
      signals.push({
        kind: 'dimension',
        ratio: cl.ratio,
        confidence: Math.round(conf * 100) / 100,
        evidence: `${n} dimension strings, e.g. "${eg}"`,
        region,
      });
    }
    for (const bar of detectScaleBars(sheet, lines)) {
      signals.push({
        kind: 'scale_bar',
        ratio: bar.ratio,
        confidence: bar.ticks ? 0.93 : 0.85,
        evidence: `scale bar ${bar.from}-${bar.to} ${bar.unit}`,
        region: regionOfPoint(regions, (bar.bbox[0] + bar.bbox[2]) / 2, (bar.bbox[1] + bar.bbox[3]) / 2, H),
        bbox: bar.bbox,
      });
    }
  }

  const nts = lines.some((l) => !!detectNts(l.str));
  const decision = decideScale(signals, { nts, humanRatio: input.humanRatio });
  return { decision, signals, regions };
}

export { snapRatio };
