// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import i18next from 'i18next';
import { describe, expect, it } from 'vitest';

/** The logic-review counts ("1 element pair", "1 day") agree with their number per language. */
const DIR = resolve(__dirname, '..', 'locales');

function alone(code: string) {
  const src = readFileSync(resolve(DIR, `${code}.ts`), 'utf8');
  const start = src.indexOf('{', src.indexOf('const resource'));
  const end = src.lastIndexOf('} as ');
  const translation = (new Function(`return ${src.slice(start, end + 1)}`)() as {
    translation: Record<string, string>;
  }).translation;
  const instance = i18next.createInstance();
  void instance.init({
    lng: code,
    fallbackLng: false,
    keySeparator: false,
    nsSeparator: false,
    resources: { [code]: { translation } },
    initAsync: false,
  });
  return instance;
}

const cache = new Map<string, ReturnType<typeof alone>>();
const at = (code: string, key: string, count: number) =>
  (cache.get(code) ?? cache.set(code, alone(code)).get(code)!).t(key, { count, days: count, finish: 'F' });

describe('logic review counts', () => {
  it('English and German use the singular for one', () => {
    expect(at('en', 'schedule.logic_review.pairs', 1)).toBe('1 element pair.');
    expect(at('en', 'schedule.logic_review.pairs', 2)).toBe('2 element pairs.');
    expect(at('en', 'schedule.logic_review.clean_hint', 1)).toMatch(/^1 linked element checked/);
    expect(at('en', 'schedule.logic_review.conflict_detail', 1)).toMatch(/^Starts 1 day before/);
    expect(at('de', 'schedule.logic_review.pairs', 1)).toBe('1 Elementpaar.');
    expect(at('de', 'schedule.logic_review.conflict_detail', 1)).toMatch(/^Beginnt 1 Tag,/);
  });

  it('Polish and Czech pick the few and many forms', () => {
    expect(at('pl', 'schedule.logic_review.pairs', 1)).toBe('1 para elementów.');
    expect(at('pl', 'schedule.logic_review.pairs', 2)).toBe('2 pary elementów.');
    expect(at('pl', 'schedule.logic_review.pairs', 5)).toBe('5 par elementów.');
    expect(at('cs', 'schedule.logic_review.pairs', 3)).toBe('3 dvojice prvků.');
    expect(at('cs', 'schedule.logic_review.pairs', 5)).toBe('5 dvojic prvků.');
  });

  it('every converted key resolves in its own language at every count', () => {
    for (const code of ['en', 'en-GB', 'de', 'fr', 'es', 'it', 'pt', 'pl', 'cs']) {
      for (const key of ['pairs', 'clean_hint', 'conflict_detail']) {
        for (const count of [0, 1, 2, 5, 21, 1.5, 1000000]) {
          const out = at(code, `schedule.logic_review.${key}`, count);
          expect(out, `${code} ${key} @ ${count}`).not.toContain('schedule.logic_review');
          expect(out).not.toContain('{{');
        }
      }
    }
  });
});
