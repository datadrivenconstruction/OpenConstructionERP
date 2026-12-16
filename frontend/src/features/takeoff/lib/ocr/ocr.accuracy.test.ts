// @vitest-environment node
// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Accuracy of the on-device reader on generated multilingual drawing sheets. Needs the pinned models
 * (`OE_OCR_MODEL_DIR=<dir>`, filled by `python -m app.modules.takeoff.ocr_models fetch`); without them the
 * suite is skipped and says so. Set `OE_OCR_REPORT=<file>` to write the measured numbers as JSON.
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { readPage } from './pipeline';
import { memorySource } from './raster';
import type { OrtBackend } from './ort-backend';
import { loadFixture, modelDir } from './__fixtures__/testing';
import { nodeBackend, score, type ExpectedLine } from './__fixtures__/harness';

const dir = modelDir();
const expected = JSON.parse(readFileSync(join(__dirname, '__fixtures__', 'expected.json'), 'utf-8')) as Record<
  string,
  { file: string; lines: ExpectedLine[]; rotated?: number }
>;

/** Language -> reader languages. Ceilings are the measured CER with headroom; a regression trips them. */
const CASES: Array<{ id: string; langs: string[]; maxCer: number }> = [
  { id: 'en', langs: ['en'], maxCer: 0.02 },
  { id: 'de', langs: ['de'], maxCer: 0.02 },
  { id: 'fr', langs: ['fr'], maxCer: 0.02 },
  { id: 'es', langs: ['es'], maxCer: 0.02 },
  { id: 'pl', langs: ['pl'], maxCer: 0.02 },
  { id: 'tr', langs: ['tr'], maxCer: 0.08 },
  { id: 'ru', langs: ['ru'], maxCer: 0.02 },
  { id: 'uk', langs: ['uk'], maxCer: 0.02 },
  { id: 'bg', langs: ['bg'], maxCer: 0.02 },
  { id: 'el', langs: ['el'], maxCer: 0.02 },
  { id: 'ar', langs: ['ar'], maxCer: 0.4 },
  { id: 'zh', langs: ['zh'], maxCer: 0.07 },
  { id: 'ja', langs: ['ja'], maxCer: 0.07 },
  { id: 'ko', langs: ['ko'], maxCer: 0.15 },
  { id: 'th', langs: ['th'], maxCer: 0.04 },
  { id: 'hi', langs: ['hi'], maxCer: 0.04 },
  { id: 'ta', langs: ['ta'], maxCer: 0.04 },
  { id: 'te', langs: ['te'], maxCer: 0.15 },
];

const report: Record<string, unknown> = {};

describe.skipIf(!dir)('on-device OCR accuracy (needs OE_OCR_MODEL_DIR)', () => {
  let backend: OrtBackend;
  beforeAll(async () => {
    backend = await nodeBackend(dir!);
  }, 60_000);
  afterAll(async () => {
    await backend?.dispose();
    if (process.env.OE_OCR_REPORT) writeFileSync(process.env.OE_OCR_REPORT, JSON.stringify(report, null, 1));
  });

  for (const c of CASES) {
    it(`reads ${c.id} within CER ${c.maxCer}`, async () => {
      const img = loadFixture(`${c.id}.png`);
      const rgba = new Uint8ClampedArray(img.width * img.height * 4);
      for (let i = 0; i < img.data.length; i++) rgba.fill(img.data[i]!, i * 4, i * 4 + 3), (rgba[i * 4 + 3] = 255);
      const page = await readPage(memorySource({ width: img.width, height: img.height, data: rgba }), backend, { langs: c.langs });
      const s = score(page.lines, expected[c.id]!.lines);
      report[c.id] = { cer: +s.cer.toFixed(4), missed: s.missed, extras: s.extras, ms: page.ms, lines: page.lines.length, worst: s.perLine.filter((p) => p.cer > 0).slice(0, 4) };
      expect(s.cer, JSON.stringify(s.perLine.filter((p) => p.cer > 0))).toBeLessThanOrEqual(c.maxCer);
      expect(s.missed).toBe(0);
    }, 120_000);
  }
});
