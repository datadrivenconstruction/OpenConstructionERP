// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Test harness: an onnxruntime-web backend over a local model directory, and the accuracy metric. */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { createOrtBackend, type OrtBackend, type OrtLike } from '../ort-backend';
import { modelByFile } from '../models';
import { levenshtein, sha256Hex } from './testing';
import type { OcrLine } from '../types';

export async function nodeBackend(dir: string): Promise<OrtBackend> {
  const ort = (await import('onnxruntime-web')) as unknown as OrtLike & { env: { wasm: { numThreads: number } } };
  ort.env.wasm.numThreads = 1;
  const load = async (file: string) => {
    const bytes = new Uint8Array(readFileSync(join(dir, file)));
    const pin = modelByFile(file);
    if (!pin || sha256Hex(bytes) !== pin.sha256) throw new Error(`model ${file} does not match its pin`);
    return bytes;
  };
  return createOrtBackend(ort, load);
}

export interface ExpectedLine {
  text: string;
  bbox: [number, number, number, number];
}

export interface Score {
  cer: number;
  chars: number;
  missed: number;
  extras: number;
  perLine: Array<{ expected: string; got: string; cer: number }>;
}

const norm = (s: string) => s.normalize('NFC').replace(/\s+/g, ' ').trim();

/** Character error rate of the OCR lines against the expected lines, matched by position, plus stray lines. */
export function score(lines: OcrLine[], expected: ExpectedLine[], pad = 14): Score {
  let errors = 0;
  let chars = 0;
  let missed = 0;
  const used = new Set<number>();
  const perLine: Score['perLine'] = [];
  for (const e of expected) {
    const inside = lines
      .map((l, i) => ({ l, i }))
      .filter(({ l }) => l.box.cx >= e.bbox[0] - pad && l.box.cx <= e.bbox[2] + pad && l.box.cy >= e.bbox[1] - pad && l.box.cy <= e.bbox[3] + pad);
    inside.forEach(({ i }) => used.add(i));
    inside.sort((a, b) => a.l.box.cx - b.l.box.cx);
    const got = norm(inside.map(({ l }) => l.text).join(' '));
    const want = norm(e.text);
    const d = inside.length === 0 ? want.length : levenshtein(got, want);
    if (inside.length === 0) missed++;
    errors += Math.min(d, want.length);
    chars += want.length;
    perLine.push({ expected: want, got, cer: Math.min(d, want.length) / Math.max(1, want.length) });
  }
  const extras = lines.filter((l, i) => !used.has(i) && l.text.length >= 2).length;
  return { cer: chars ? errors / chars : 0, chars, missed, extras, perLine };
}
