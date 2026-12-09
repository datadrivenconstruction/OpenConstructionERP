// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The 4D Gantt strip's labels must exist, translated, in every locale file.

import { readFileSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const DIR = resolve(__dirname, '../locales');
const OVERRIDE_ONLY = new Set(['en-GB.ts', 'en-US.ts']);
const KEYS = [
  'bim.4d_gantt_label',
  'bim.4d_gantt_fit',
  'bim.4d_status_not_started',
  'bim.4d_status_in_progress',
  'bim.4d_status_completed',
];

function value(src: string, key: string): string | null {
  const start = src.indexOf(`"${key}": "`);
  if (start < 0) return null;
  const end = src.indexOf('\n', start);
  const line = src.slice(start, end < 0 ? undefined : end);
  return line.slice(key.length + 5).replace(/",?\r?$/, '');
}

describe('4D Gantt keys', () => {
  const en = readFileSync(resolve(DIR, 'en.ts'), 'utf8');
  for (const file of readdirSync(DIR).filter((f) => f.endsWith('.ts') && !OVERRIDE_ONLY.has(f))) {
    it(`${file} carries every key${file === 'en.ts' ? '' : ', translated'}`, () => {
      const src = readFileSync(resolve(DIR, file), 'utf8');
      for (const k of KEYS) {
        const v = value(src, k);
        expect(v, `${file} ${k}`).toBeTruthy();
        if (file !== 'en.ts') expect(v, `${file} ${k} is still English`).not.toBe(value(en, k));
      }
    });
  }
});
