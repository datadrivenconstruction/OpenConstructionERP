// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { OP } from '../vector/extract';
import { buildVectorSheet, type VectorSheet } from '../vector/sheet';
import { parseDimensionText, bestDimensionCluster, collectDimensionSamples } from './dimensions';
import { analyzeSheetScale } from './engine';
import { detectScaleBars } from './bars';
import { detectViewRegions } from './regions';
import { buildLines, runsFromTextItems, type TextLine } from './text';
import { checkDimension, parseExpectedLength } from './verify';

const PT_PER_MM = 72 / 25.4;
const W = 2384; // A1 landscape in pt
const H = 1684;

function line(str: string, cx: number, cy: number, h = 9, angle = 0): TextLine {
  const w = str.length * h * 0.55;
  return { str, x: cx - w / 2, y: cy + h / 2, w, h, angle, bbox: [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], cx, cy };
}

class Draw {
  d: number[] = [];
  seg(x1: number, y1: number, x2: number, y2: number) {
    this.d.push(0, x1, y1, 1, x2, y2);
  }
  rect(x0: number, y0: number, x1: number, y1: number) {
    this.seg(x0, y0, x1, y0); this.seg(x1, y0, x1, y1); this.seg(x1, y1, x0, y1); this.seg(x0, y1, x0, y0);
  }
  /** Horizontal dimension line with a text gap, arrows and extension lines. */
  hdim(x: number, y: number, lenPt: number, label: string, lines: TextLine[]) {
    const mid = x + lenPt / 2;
    const gapW = label.length * 9 * 0.55 + 10;
    this.seg(x, y, mid - gapW / 2, y);
    this.seg(mid + gapW / 2, y, x + lenPt, y);
    for (const ex of [x, x + lenPt]) {
      this.seg(ex, y - 6, ex, y + 14); // extension line
      this.seg(ex - 3, y + 3, ex + 3, y - 3); // tick
    }
    lines.push(line(label, mid, y - 6));
  }
  /** Vertical dimension line with unidirectional (horizontal) text. */
  vdim(x: number, y: number, lenPt: number, label: string, lines: TextLine[]) {
    const mid = y + lenPt / 2;
    this.seg(x, y, x, mid - 8);
    this.seg(x, mid + 8, x, y + lenPt);
    for (const ey of [y, y + lenPt]) {
      this.seg(x - 6, ey, x + 14, ey);
      this.seg(x - 3, ey - 3, x + 3, ey + 3);
    }
    lines.push(line(label, x + 18, mid));
  }
  sheet(): VectorSheet {
    return buildVectorSheet([OP.constructPath], [[OP.stroke, [new Float32Array(this.d)], null]], [1, 0, 0, 1, 0, 0], { width: W, height: H });
  }
}

/** Dimensions for a drawing printed at 1:ratio, real lengths in mm. */
function dimsAt(ratio: number, reals: number[], fmt: (mm: number) => string = (v) => String(v), x0 = 200, y0 = 300) {
  const g = new Draw();
  const lines: TextLine[] = [];
  reals.forEach((mm, i) => {
    const len = (mm / ratio) * PT_PER_MM;
    g.hdim(x0, y0 + i * 40, len, fmt(mm), lines);
  });
  return { g, lines };
}

describe('parseDimensionText', () => {
  it.each([
    ['3600', 3600, 'assumed_mm'], ['3.60', 3600, 'assumed_m'], ['3,6', 3600, 'assumed_m'], ['4.25 m', 4250, 'explicit'],
    ['120 cm', 1200, 'explicit'], ['350mm', 350, 'explicit'], ["12'-6\"", 3810, 'imperial'],
    ["10'", 3048, 'imperial'], ['6"', 152.4, 'imperial'], ['8\'-3 1/2"', 2527.3, 'imperial'],
  ])('%s', (s, mm, basis) => {
    const v = parseDimensionText(s)!;
    expect(v.basis).toBe(basis);
    expect(v.mm).toBeCloseTo(mm, 0);
  });
  it.each(['', 'A-101', '1:100', 'ROOM', '7', '12.3456', "x'"])('rejects %j', (s) => expect(parseDimensionText(s)).toBeNull());
  it.each([
    ["12.5'", 3810, 'imperial'], ["3/4\"", 19.05, 'imperial'], ["1/2\"", 12.7, 'imperial'],
    ['1,250 mm', 1250, 'explicit'], ['1 250 mm', 1250, 'explicit'], ['12,500 mm', 12500, 'explicit'], ['1,5 mm', 1.5, 'explicit'],
  ])('reads %s', (s, mm, basis) => {
    const v = parseDimensionText(s)!;
    expect(v.basis).toBe(basis);
    expect(v.mm).toBeCloseTo(mm, 1);
  });
});

describe('dimension strings against geometry', () => {
  it('recovers the scale from aligned dimensions', () => {
    const { g, lines } = dimsAt(100, [3600, 5400, 2400, 7200, 1800]);
    const cl = bestDimensionCluster(collectDimensionSamples(g.sheet(), lines))!;
    expect(cl.ratio).toBe(100);
    expect(cl.members.length).toBe(5);
    expect(cl.standard).toBe(true);
  });
  it('recovers 1:50 and 1:20', () => {
    for (const r of [50, 20, 200]) {
      const { g, lines } = dimsAt(r, [3000, 4500, 6000, 7500]);
      expect(bestDimensionCluster(collectDimensionSamples(g.sheet(), lines))!.ratio).toBe(r);
    }
  });
  it('reads unidirectional text on vertical dimension lines', () => {
    const g = new Draw();
    const lines: TextLine[] = [];
    [3000, 4500, 6000].forEach((mm, i) => g.vdim(300 + i * 80, 200, (mm / 100) * PT_PER_MM, String(mm), lines));
    expect(bestDimensionCluster(collectDimensionSamples(g.sheet(), lines))!.ratio).toBe(100);
  });
  it('reads imperial feet-inches (1/4" = 1\'-0" is 1:48)', () => {
    const { g, lines } = dimsAt(48, [3048, 3810, 4572, 6096], (mm) => {
      const inch = Math.round(mm / 25.4);
      return `${Math.floor(inch / 12)}'-${inch % 12}"`;
    });
    const cl = bestDimensionCluster(collectDimensionSamples(g.sheet(), lines))!;
    expect(cl.ratio).toBe(48);
  });
  it('falls back to centimetres when millimetres give no standard scale', () => {
    // values printed in cm at 1:50 -> mm reading would give 1:5, which is standard too, so use 1:200 (-> 1:20)
    const { g, lines } = dimsAt(200, [3000, 4500, 6000, 7500], (mm) => String(mm / 10));
    const cl = bestDimensionCluster(collectDimensionSamples(g.sheet(), lines))!;
    expect(cl.standard).toBe(true);
  });
  it('ignores a number with no dimension line, and a line without terminators', () => {
    const g = new Draw();
    g.seg(200, 300, 500, 300); // bare line, no extension/ticks
    const lines = [line('3600', 350, 294), line('2400', 900, 900)];
    expect(collectDimensionSamples(g.sheet(), lines)).toHaveLength(0);
  });
  it('needs at least three agreeing samples', () => {
    const { g, lines } = dimsAt(100, [3600, 5400]);
    expect(bestDimensionCluster(collectDimensionSamples(g.sheet(), lines))).toBeNull();
  });
  it('an outlier dimension does not break the cluster', () => {
    const { g, lines } = dimsAt(100, [3600, 5400, 2400, 7200]);
    g.hdim(200, 600, 80, '9999', lines);
    expect(bestDimensionCluster(collectDimensionSamples(g.sheet(), lines))!.ratio).toBe(100);
  });
});

describe('graphic scale bar', () => {
  function bar(unitsMm: number, ratio: number, unit = 'm', withTicks = true) {
    const g = new Draw();
    const lines: TextLine[] = [];
    const per = (unitsMm / ratio) * PT_PER_MM; // 1 label unit in pt
    [0, 5, 10].forEach((v, i) => {
      const x = 1900 + v * per;
      if (withTicks) g.seg(x, 1500, x, 1512);
      lines.push(line(String(v), x, 1524, 8));
      void i;
    });
    lines.push(line(unit, 1900 + 10 * per + 18, 1524, 8));
    g.seg(1900, 1512, 1900 + 10 * per, 1512);
    return { g, lines };
  }
  it('measures a metric bar at 1:100 and 1:250', () => {
    for (const r of [100, 250]) {
      const { g, lines } = bar(1000, r);
      const [b] = detectScaleBars(g.sheet(), lines);
      expect(b!.ratio).toBeCloseTo(r, 0);
      expect(b!.ticks).toBe(true);
    }
  });
  it('works without ticks from label centres', () => {
    const { g, lines } = bar(1000, 100, 'm', false);
    const [b] = detectScaleBars(g.sheet(), lines);
    expect(b!.ticks).toBe(false);
    expect(b!.ratio).toBeCloseTo(100, 0);
  });
  it('reads feet bars', () => {
    const { g, lines } = bar(304.8, 96, 'ft');
    expect(detectScaleBars(g.sheet(), lines)[0]!.ratio).toBeCloseTo(96, 0);
  });
  it('a bar needs a unit and an even progression', () => {
    const lines = [line('0', 100, 100), line('5', 150, 100), line('10', 200, 100)];
    expect(detectScaleBars(null, lines)).toHaveLength(0);
    const uneven = [line('0', 100, 100), line('5', 150, 100), line('10', 260, 100), line('m', 290, 100)];
    expect(detectScaleBars(null, uneven)).toHaveLength(0);
  });
});

describe('view regions', () => {
  it('finds two frames and ignores the sheet border', () => {
    const g = new Draw();
    g.rect(10, 10, W - 10, H - 10);
    g.rect(100, 100, 900, 800);
    g.rect(1000, 100, 1900, 800);
    const sheet = g.sheet();
    const r = detectViewRegions(sheet);
    expect(r.map((x) => x.bbox)).toEqual([[100, 100, 900, 800], [1000, 100, 1900, 800]]);
  });
  it('merges a frame split into pieces', () => {
    const g = new Draw();
    g.seg(100, 100, 500, 100); g.seg(500, 100, 900, 100);
    g.seg(100, 800, 900, 800);
    g.seg(100, 100, 100, 400); g.seg(100, 400, 100, 800);
    g.seg(900, 100, 900, 800);
    expect(detectViewRegions(g.sheet())).toHaveLength(1);
  });
});

describe('analyzeSheetScale', () => {
  it('note + dimensions agree -> apply with both kinds', () => {
    const { g, lines } = dimsAt(100, [3600, 5400, 2400, 7200]);
    lines.push(line('SCALE 1:100', 2100, 1620, 10));
    const a = analyzeSheetScale({ lines, sheet: g.sheet(), pageWidth: W, pageHeight: H });
    expect(a.decision).toMatchObject({ decision: 'apply', reason: 'agree', ratio: 100 });
    expect(a.decision.agreeing).toEqual(['title_block', 'dimension']);
  });
  it('printed note contradicts dimensions -> ask, both offered', () => {
    const { g, lines } = dimsAt(100, [3600, 5400, 2400, 7200]);
    lines.push(line('SCALE 1:50', 2100, 1620, 10));
    const a = analyzeSheetScale({ lines, sheet: g.sheet(), pageWidth: W, pageHeight: H });
    expect(a.decision.decision).toBe('ask');
    expect(a.decision.choices.map((c) => c.ratio).sort((x, y) => x - y)).toEqual([50, 100]);
  });
  it('a reduced reprint: note says 1:100 @ A1 on an A3 page and the bar agrees', () => {
    const a3w = 1191, a3h = 842;
    const g = new Draw();
    const lines: TextLine[] = [line('1:100 @ A1', 400, 560, 8)];
    const per = (1000 / 200) * PT_PER_MM;
    [0, 5, 10].forEach((v) => {
      g.seg(100 + v * per, 500, 100 + v * per, 510);
      lines.push(line(String(v), 100 + v * per, 520, 6));
    });
    lines.push(line('m', 100 + 10 * per + 14, 520, 6));
    const sheet = buildVectorSheet([OP.constructPath], [[OP.stroke, [new Float32Array(g.d)], null]], [1, 0, 0, 1, 0, 0], { width: a3w, height: a3h });
    const a = analyzeSheetScale({ lines, sheet, pageWidth: a3w, pageHeight: a3h });
    expect(a.decision).toMatchObject({ decision: 'apply', reason: 'agree', ratio: 200 });
  });
  it('two views with different scales -> ask (multiple views)', () => {
    const g = new Draw();
    g.rect(100, 100, 900, 800);
    g.rect(1000, 100, 1900, 800);
    const lines = [line('PLAN SCALE 1:50', 500, 830, 10), line('SECTION SCALE 1:20', 1450, 830, 10)];
    const a = analyzeSheetScale({ lines, sheet: g.sheet(), pageWidth: W, pageHeight: H });
    expect(a.decision).toMatchObject({ decision: 'ask', reason: 'multiple_views' });
    expect(a.decision.choices.map((c) => c.regions[0]).sort()).toEqual(['v1', 'v2']);
  });
  it('NTS alone asks; manual calibration is kept', () => {
    const lines = [line('NOT TO SCALE', 500, 500)];
    expect(analyzeSheetScale({ lines, sheet: null, pageWidth: W, pageHeight: H }).decision.reason).toBe('not_to_scale');
    const kept = analyzeSheetScale({ lines: [line('SCALE 1:100', 500, 500)], sheet: null, pageWidth: W, pageHeight: H, humanRatio: 100 });
    expect(kept.decision).toMatchObject({ decision: 'keep', reason: 'matches_manual' });
  });
  it('slope and date text never produce a scale', () => {
    const lines = [line('ROOF SLOPE 1:20', 400, 400), line('Rev 1/10 2024', 500, 500)];
    expect(analyzeSheetScale({ lines, sheet: null, pageWidth: W, pageHeight: H }).decision.reason).toBe('no_signals');
  });
  it('joins "SCALE" over "1:50" stacked on two lines', () => {
    const lines = [line('SCALE', 500, 500, 10), line('1:50', 500, 512, 10)];
    expect(analyzeSheetScale({ lines, sheet: null, pageWidth: W, pageHeight: H }).decision.ratio).toBe(50);
  });
});

describe('text lines', () => {
  it('merges per-glyph pdf.js items into one line and respects rotation', () => {
    const vt = [1, 0, 0, -1, 0, 1000] as const;
    const items = 'SCALE 1:100'.split('').map((c, i) => ({ str: c, transform: [10, 0, 0, 10, 100 + i * 5.5, 500], width: 5.5, height: 10 }));
    const lines = buildLines(runsFromTextItems(items, vt));
    expect(lines).toHaveLength(1);
    expect(lines[0]!.str).toBe('SCALE 1:100');
    expect(lines[0]!.y).toBeCloseTo(500);
    const rot = buildLines(runsFromTextItems([{ str: '3600', transform: [0, 10, -10, 0, 50, 50], width: 22, height: 10 }], vt));
    expect(Math.abs(Math.sin(rot[0]!.angle))).toBeCloseTo(1, 1);
  });
});

describe('check a dimension', () => {
  it('reports signed percent error and the corrected scale', () => {
    const c = checkDimension(1000, 100, 10.2)!; // measured 10.00 m vs 10.2 m
    expect(c.errorPct).toBeCloseTo(-1.96, 1);
    expect(c.verdict).toBe('off'); // above the 1 % tolerance
    expect(checkDimension(1000, 100, 10.08)!.verdict).toBe('close'); // 0.79 %
    expect(c.correctedPixelsPerUnit).toBeCloseTo(1000 / 10.2, 6);
    expect(checkDimension(1000, 100, 10)!.verdict).toBe('match');
    expect(checkDimension(1000, 100, 5)!.verdict).toBe('off');
    expect(checkDimension(0, 100, 5)).toBeNull();
    expect(checkDimension(1000, 0, 5)).toBeNull();
    expect(checkDimension(1000, 100, -1)).toBeNull();
  });
  it('parses typed lengths into the calibration unit', () => {
    expect(parseExpectedLength('3.6', 'm')).toBe(3.6);
    expect(parseExpectedLength('3600 mm', 'm')).toBeCloseTo(3.6);
    expect(parseExpectedLength("12'", 'm')).toBeCloseTo(3.6576);
    expect(parseExpectedLength('3,6', 'm')).toBe(3.6);
    expect(parseExpectedLength('3600', 'm')).toBe(3600);
    expect(parseExpectedLength('', 'm')).toBeNull();
    expect(parseExpectedLength('abc', 'm')).toBeNull();
  });
});
