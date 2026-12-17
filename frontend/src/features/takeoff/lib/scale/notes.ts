// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Printed scale-note parser (client side).
 *
 * Mirrors `backend/app/modules/takeoff/scale_detect.py`; both are exercised by
 * the same fixture (`backend/tests/unit/data/scale_notes_matrix.json`) so the
 * two cannot drift. The client needs its own copy because notes must be tied to
 * a position on the sheet (view / title block), which the stored text is not.
 */

export interface ParsedScaleNote {
  /** N of a 1:N paper scale. */
  ratio: number;
  evidence: string;
  /** Character offset of the match in the input. */
  index: number;
  source: 'ratio' | 'imperial' | 'metric';
  keyword: boolean;
  /** Paper size the note was printed for ("A1"), if stated. */
  paper?: string;
}

const MIN_RATIO = 1;
const MAX_RATIO = 10_000;
const KEYWORD_WINDOW = 24;

const SCALE_WORDS = new Set([
  'scale', 'scaled', 'sc', 'scl', 'ech', 'echelle', 'échelle', 'escala', 'massstab', 'maßstab',
  'mst', 'masstab', 'schaal', 'skala', 'масштаб', 'm',
]);
const SCALE_SUBSTRINGS = ['scale', 'échelle', 'echelle', 'massstab', 'maßstab', 'escala', 'schaal', 'skala', 'масштаб'];
const NOT_SCALE_WORDS = new Set([
  'slope', 'fall', 'falls', 'gradient', 'pitch', 'grade', 'ramp', 'incline',
  'gefalle', 'gefälle', 'neigung', 'pente', 'pendiente', 'pendenza', 'уклон',
]);
const NOT_SCALE_AFTER = /^\s*(?:year|yr|yrs|jahr|ans|años|лет|slope|fall|gradient)/i;

const RATIO_RE = /(?<![\d.])(\d{1,3})\s*[:\uff1a]\s*(\d{1,3}(?:[ \u00a0]\d{3})*|\d{1,6})(?![\d.])/g;
const SLASH_RE = /(?<![\d./])1\s*\/\s*(\d{2,5})(?![\d/.])/g;
const EQUALS_RE = /(?<![\d.])1\s*=\s*(\d{1,5})(?!(?:[\d.'"\u2032\u2033]|\s*(?:mm|cm|m|km|in|ft)\b))/gi;
const UNIT_MM: Record<string, number> = { mm: 1, cm: 10, m: 1000, km: 1_000_000 };
const METRIC_EQ_RE =
  /(?<![\d.,])(\d+(?:[.,]\d+)?)\s*(mm|cm|m)\s*=\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m|km)\b/gi;
const IMPERIAL_RE =
  /(?<![\d.])(\d+(?:\s+\d+)?(?:\s*\/\s*\d+)?)\s*("|''|\u2033|\u201d|in\b\.?|inch\b\.?|inches\b\.?)\s*(?:=|[!\ufffd](?=\s*\d+(?:\.\d+)?\s*(?:'|\u2019|\u2018|\u2032)))\s*(?:(\d+(?:\.\d+)?)\s*(?:'|\u2019|\u2018|ft\b|foot\b|feet\b|\u2032))?(?:\s*[-\u2013]?\s*(\d+(?:\.\d+)?)\s*(?:"|''|\u2033|\u201d)?)?/gi;

export const PAPER_MM: Readonly<Record<string, readonly [number, number]>> = {
  A0: [841, 1189], A1: [594, 841], A2: [420, 594], A3: [297, 420], A4: [210, 297],
  'ARCH A': [229, 305], 'ARCH B': [305, 457], 'ARCH C': [457, 610], 'ARCH D': [610, 914], 'ARCH E': [914, 1219],
  'ANSI A': [216, 279], 'ANSI B': [279, 432], 'ANSI C': [432, 559], 'ANSI D': [559, 864], 'ANSI E': [864, 1118],
};
const PAPER_AFTER = /^\s*[([@]\s*(?:at\s+|bei\s+|en\s+|paper\s+)?(A[0-4]|(?:ARCH|ANSI)\s?[A-E])\b/i;
const PAPER_AFTER_AT = /^\s*(?:at|bei)\s+(A[0-4]|(?:ARCH|ANSI)\s?[A-E])\b/i;

const NTS_RE =
  /(?<![A-Za-z])(?:n\.?\s?t\.?\s?s\.?|not\s+to\s+scale|no\s+scale|nicht\s+ma(?:ss|ß)stäblich|nicht\s+ma(?:ss|ß)stabsgetreu|sin\s+escala|sans\s+échelle|hors\s+échelle|senza\s+scala|geen\s+schaal|bez\s+skali|без\s+масштаба|масштаба\s+не\s+соблюдается)(?![A-Za-z])/i;
const VARIES_RE =
  /(?<![A-Za-z])(?:as\s+shown|scales?\s+as\s+noted|various\s+scales|varies|verschiedene\s+ma(?:ss|ß)stäbe)(?![A-Za-z])/i;

export function detectNts(text: string): string | null {
  const m = NTS_RE.exec(text || '');
  return m ? m[0].trim() : null;
}
export function detectVaries(text: string): string | null {
  const m = VARIES_RE.exec(text || '');
  return m ? m[0].trim() : null;
}

function wordBefore(text: string, start: number): string {
  let i = start;
  while (i > 0 && ' \t:\uff1a=.-\u00a0'.includes(text[i - 1]!)) i--;
  const end = i;
  while (i > 0 && (/\p{L}/u.test(text[i - 1]!))) i--;
  return text.slice(i, end).toLowerCase();
}

function keywordBefore(text: string, start: number): boolean {
  if (SCALE_WORDS.has(wordBefore(text, start))) return true;
  const w = text.slice(Math.max(0, start - KEYWORD_WINDOW), start).toLowerCase();
  return SCALE_SUBSTRINGS.some((k) => w.includes(k));
}

function isGradient(text: string, start: number, end: number): boolean {
  if (NOT_SCALE_WORDS.has(wordBefore(text, start))) return true;
  const w = text.slice(Math.max(0, start - KEYWORD_WINDOW), start).toLowerCase();
  if (['slope', 'gradient', 'gefälle', 'pendiente'].some((k) => w.includes(k))) return true;
  return NOT_SCALE_AFTER.test(text.slice(end, end + 12));
}

function paperAfter(text: string, end: number): string | undefined {
  const tail = text.slice(end, end + 24);
  const m = PAPER_AFTER.exec(tail) ?? PAPER_AFTER_AT.exec(tail);
  if (!m) return undefined;
  const raw = m[1]!.toUpperCase().replace(/\s+/g, '');
  return raw.startsWith('ARCH') ? `ARCH ${raw.slice(4)}` : raw.startsWith('ANSI') ? `ANSI ${raw.slice(4)}` : raw;
}

const plausible = (r: number) => r >= MIN_RATIO && r <= MAX_RATIO;
const groupInt = (s: string): number | null => {
  const c = s.replace(/[\u00a0 ]/g, '');
  return /^\d+$/.test(c) ? Number(c) : null;
};

function parseLeftInches(l: string): number | null {
  const t = l.trim();
  if (t.includes('/')) {
    const slash = t.lastIndexOf('/');
    const den = Number(t.slice(slash + 1).trim());
    const head = t.slice(0, slash).trim().split(/\s+/);
    if (!(den > 0) || head.length > 2 || head.some((h) => !/^\d+$/.test(h))) return null;
    const whole = head.length === 2 ? Number(head[0]) : 0;
    const num = Number(head[head.length - 1]);
    return whole + num / den;
  }
  return /^\d+$/.test(t) ? Number(t) : null;
}

/** Display form of a printed note: symbol-font "=" (read as "!" or U+FFFD) and split feet marks repaired. */
export function tidyEvidence(raw: string): string {
  return raw
    .trim()
    .replace(/\s*[!\ufffd]\s*/g, ' = ')
    .replace(/(['\u2032])\s*-\s*/g, '$1-')
    .replace(/\s{2,}/g, ' ');
}

export function parseScaleNotes(text: string): ParsedScaleNote[] {
  const out: ParsedScaleNote[] = [];
  if (!text) return out;

  for (const m of text.matchAll(RATIO_RE)) {
    const left = groupInt(m[1]!);
    const right = groupInt(m[2]!);
    const idx = m.index!;
    if (left !== 1 || right === null || !plausible(right)) continue;
    if (isGradient(text, idx, idx + m[0].length)) continue;
    out.push({
      ratio: right, evidence: m[0].trim(), index: idx, source: 'ratio',
      keyword: keywordBefore(text, idx), paper: paperAfter(text, idx + m[0].length),
    });
  }
  for (const re of [SLASH_RE, EQUALS_RE]) {
    for (const m of text.matchAll(re)) {
      const right = Number(m[1]);
      const idx = m.index!;
      if (!plausible(right) || right < 2) continue;
      if (!keywordBefore(text, idx) || isGradient(text, idx, idx + m[0].length)) continue;
      out.push({
        ratio: right, evidence: m[0].trim(), index: idx, source: 'ratio', keyword: true,
        paper: paperAfter(text, idx + m[0].length),
      });
    }
  }
  for (const m of text.matchAll(METRIC_EQ_RE)) {
    const paper = Number(m[1]!.replace(',', '.')) * UNIT_MM[m[2]!.toLowerCase()]!;
    const real = Number(m[3]!.replace(',', '.')) * UNIT_MM[m[4]!.toLowerCase()]!;
    if (!(paper > 0) || !(real > 0)) continue;
    const ratio = Math.round(real / paper);
    if (!plausible(ratio) || ratio < 2) continue;
    out.push({ ratio, evidence: m[0].trim(), index: m.index!, source: 'metric', keyword: true, paper: paperAfter(text, m.index! + m[0].length) });
  }
  for (const m of text.matchAll(IMPERIAL_RE)) {
    const rf = m[3];
    const ri = m[4];
    if (rf === undefined && ri === undefined) continue;
    const paperIn = parseLeftInches(m[1]!);
    if (paperIn === null || !(paperIn > 0)) continue;
    const realIn = (rf ? Number(rf) * 12 : 0) + (ri ? Number(ri) : 0);
    if (!(realIn > 0)) continue;
    const ratio = Math.round(realIn / paperIn);
    if (!plausible(ratio)) continue;
    out.push({
      ratio, evidence: tidyEvidence(m[0]), index: m.index!, source: 'imperial', keyword: true,
      paper: paperAfter(text, m.index! + m[0].length),
    });
  }
  // Same ratio + paper at one position is one note (e.g. ratio and equals forms).
  const seen = new Set<string>();
  return out.filter((n) => {
    const k = `${n.ratio}|${n.paper ?? ''}|${n.source}`;
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
}

/**
 * Ratio that is true for the page as stored when the note names a paper size:
 * "1:100 @ A1" on an A3 export is really 1:200.
 */
export function effectiveRatio(
  ratio: number,
  paper: string | undefined,
  pageWidthPt: number,
  pageHeightPt: number,
): { ratio: number; rescaled: boolean } {
  const dims = paper ? PAPER_MM[paper.toUpperCase()] : undefined;
  if (!dims || !(pageWidthPt > 0) || !(pageHeightPt > 0)) return { ratio, rescaled: false };
  const pageLongMm = (Math.max(pageWidthPt, pageHeightPt) * 25.4) / 72;
  const paperLongMm = Math.max(dims[0], dims[1]);
  if (Math.abs(pageLongMm - paperLongMm) / paperLongMm <= 0.04) return { ratio, rescaled: false };
  return { ratio: Math.round((ratio * paperLongMm) / pageLongMm), rescaled: true };
}
