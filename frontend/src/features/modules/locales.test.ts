import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import i18n, { changeLanguage } from '../../app/i18n';

const KEYS = ['stable', 'beta', 'experimental', 'filter_label'].map((k) => `modules.maturity.${k}`);

function dir(...parts: string[]): string {
  const found = [resolve(process.cwd(), 'src', ...parts), resolve(process.cwd(), 'frontend/src', ...parts)].find(
    existsSync,
  );
  if (!found) throw new Error(`cannot find ${parts.join('/')}`);
  return found;
}

const codes = (folder: string) =>
  readdirSync(folder)
    .filter((f) => f.endsWith('.ts') && !f.endsWith('.test.ts'))
    .map((f) => f.slice(0, -3))
    .sort();

const OWN = dir('features', 'modules', 'locales');
const SHARED = dir('app', 'locales');

describe('module maturity feature locales', () => {
  it('has a file for every shared locale that spells its own words', () => {
    // The English variants inherit the labels from en.
    const expected = codes(SHARED).filter((c) => c !== 'en-US' && c !== 'en-GB');
    expect(codes(OWN)).toEqual(expected);
  });

  it('defines every label in every language', () => {
    for (const code of codes(OWN)) {
      const src = readFileSync(resolve(OWN, `${code}.ts`), 'utf8');
      for (const key of KEYS) expect(src, `${code} ${key}`).toContain(`"${key}": "`);
    }
  });

  it('serves the overlay at runtime', async () => {
    await changeLanguage('de');
    expect(i18n.t('modules.maturity.stable')).toBe('Stabil');
    await changeLanguage('en');
    expect(i18n.t('modules.maturity.stable')).toBe('Stable');
  });
});
