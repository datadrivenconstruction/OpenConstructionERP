// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The schedule reader panel is written with English fallbacks, so a key that is
// missing from a locale shows English there and no other gate notices. This reads
// the locale files as text (too large to import 45 times) and asks, for every
// takeoff_schedules key the source uses or English defines, for the key in each
// locale with a translated value and keeps its placeholders.

import { readFileSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const LOCALES = resolve(__dirname, '../locales');
const SRC = resolve(__dirname, '../../features/takeoff/schedules');
// Regional English files hold only their differences from English.
const OVERRIDE_ONLY = new Set(['en.ts', 'en-GB.ts', 'en-US.ts']);
const ROW = /^\s*"(takeoff_schedules\.[a-z_]+)":\s*"((?:[^"\\]|\\.)*)",?\s*$/gm;

function entries(file: string): Map<string, string> {
  const out = new Map<string, string>();
  const text = readFileSync(resolve(LOCALES, file), 'utf8');
  for (const m of text.matchAll(ROW)) out.set(m[1]!, m[2]!);
  return out;
}

const placeholders = (v: string) => (v.match(/\{\{\s*\w+\s*\}\}/g) ?? []).map((p) => p.replace(/\s/g, '')).sort();

const en = entries('en.ts');

describe('takeoff schedules keys', () => {
  it('every key the panel uses statically is defined in English', () => {
    const used = new Set<string>();
    for (const f of readdirSync(SRC)) {
      if (!f.endsWith('.tsx') || f.endsWith('.test.tsx')) continue;
      const src = readFileSync(resolve(SRC, f), 'utf8');
      for (const m of src.matchAll(/\bt\(\s*'(takeoff_schedules\.[a-z_]+)'/g)) used.add(m[1]!);
    }
    expect(used.size).toBeGreaterThan(40);
    expect([...used].filter((k) => !en.has(k))).toEqual([]);
  });

  it('English defines the dynamic families (sheet kinds, table kinds, column roles, quantity sources)', () => {
    for (const k of ['sheet_kind_plan', 'kind_door', 'kind_generic', 'role_mark', 'role_u_value', 'source_plan_tags', 'source_hardware_set']) {
      expect(en.has(`takeoff_schedules.${k}`), k).toBe(true);
    }
  });

  for (const file of readdirSync(LOCALES).filter((f) => f.endsWith('.ts') && !OVERRIDE_ONLY.has(f))) {
    it(`${file} has every key, translated, with its placeholders`, () => {
      const loc = entries(file);
      const missing = [...en.keys()].filter((k) => !loc.has(k));
      const english = [...en.keys()].filter((k) => loc.get(k) === en.get(k));
      const broken = [...en.keys()].filter((k) => loc.has(k) && placeholders(loc.get(k)!).join() !== placeholders(en.get(k)!).join());
      expect({ missing, broken }).toEqual({ missing: [], broken: [] });
      // Short technical words legitimately match English in some languages; a pasted copy matches nearly all.
      expect(english.length, english.join(', ')).toBeLessThanOrEqual(Math.ceil(en.size * 0.15));
    });
  }
});
