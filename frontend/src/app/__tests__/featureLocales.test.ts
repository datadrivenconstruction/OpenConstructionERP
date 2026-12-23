import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import i18n, { changeLanguage } from '../i18n';

/**
 * A feature may keep its own strings in `features/<name>/locales/<code>.ts`
 * instead of editing the multi-megabyte shared locale files. Those files
 * overlay the shared bundle of the same language, so this asserts both halves:
 * every language has its file, and the loader makes the value win at runtime.
 */

function dir(...parts: string[]): string {
  const candidates = [resolve(process.cwd(), 'src', ...parts), resolve(process.cwd(), 'frontend/src', ...parts)];
  const found = candidates.find(existsSync);
  if (!found) throw new Error(`cannot find ${parts.join('/')}`);
  return found;
}

const codes = (folder: string) =>
  readdirSync(folder)
    .filter((f) => f.endsWith('.ts') && !f.endsWith('.test.ts'))
    .map((f) => f.slice(0, -3))
    .sort();

const EINVOICE = dir('features', 'einvoice', 'locales');
const SHARED = dir('app', 'locales');

describe('e-invoice feature locales', () => {
  it('has a file for every shared locale that names the standard versions', () => {
    expect(codes(EINVOICE)).toEqual(codes(SHARED));
  });

  it('writes ZUGFeRD 2.4 and Factur-X 1.08 in every language', () => {
    for (const code of codes(EINVOICE)) {
      const src = readFileSync(resolve(EINVOICE, `${code}.ts`), 'utf8');
      // The regional English files hold only the words that differ from en.
      if (code === 'en-GB') {
        expect(src, code).toContain('"data_paths.why.einvoice"');
        continue;
      }
      if (code === 'en-US') {
        expect(src, code).toMatch(/"howto\.finance\.tip\.2": ".*ZUGFeRD 2\.4/);
        continue;
      }
      expect(src, code).toMatch(/"einvoice\.profile\.zugferd": "ZUGFeRD 2\.4"/);
      expect(src, code).toMatch(/"einvoice\.profile\.facturx": "Factur-X 1\.08"/);
      expect(src, code).toMatch(/"data_paths\.why\.einvoice": ".*ZUGFeRD 2\.4.*Factur-X 1\.08/);
    }
  });

  it('wins over the shared bundle in English straight away', () => {
    expect(i18n.getResource('en', 'translation', 'einvoice.profile.zugferd')).toBe('ZUGFeRD 2.4');
    expect(i18n.getResource('en', 'translation', 'einvoice.profile.facturx')).toBe('Factur-X 1.08');
    expect(i18n.getResource('en', 'translation', 'howto.finance.tip.2')).toContain('GAEB X31');
  });

  it('wins over the shared bundle when another language loads', async () => {
    await changeLanguage('de');
    expect(i18n.getResource('de', 'translation', 'einvoice.profile.zugferd')).toBe('ZUGFeRD 2.4');
    expect(i18n.getResource('de', 'translation', 'data_paths.why.einvoice')).toContain('Factur-X 1.08');
    await changeLanguage('en');
  }, 60_000);
});
