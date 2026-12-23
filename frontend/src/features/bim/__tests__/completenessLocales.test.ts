import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import i18n, { changeLanguage } from '@/app/i18n';

const folder = [resolve(process.cwd(), 'src/features/bim/locales'), resolve(process.cwd(), 'frontend/src/features/bim/locales')].find(
  existsSync,
)!;
const files = readdirSync(folder).filter((f) => f.endsWith('.ts'));

describe('BIM completeness feature locales', () => {
  it('every file carries the same 12 completeness keys', () => {
    expect(files.length).toBeGreaterThan(40);
    for (const f of files) {
      const keys = readFileSync(resolve(folder, f), 'utf8').match(/"bim_rules\.(tab_completeness|completeness_[a-z_]+)":/g) ?? [];
      expect(keys.length, f).toBe(12);
    }
  });

  it('overlays the shared bundle in English and German', async () => {
    expect(i18n.getResource('en', 'translation', 'bim_rules.tab_completeness')).toBe('Completeness');
    await changeLanguage('de');
    expect(i18n.getResource('de', 'translation', 'bim_rules.tab_completeness')).toBe('Vollständigkeit');
    await changeLanguage('en');
  }, 60_000);
});
