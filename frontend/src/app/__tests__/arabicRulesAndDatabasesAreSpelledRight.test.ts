// The Arabic word for "databases" and "rules" shipped as a misspelling.
//
// "قواعس" is not an Arabic word: the final letter of "قواعد" (databases,
// rules) was swapped. It appeared in 15 values, including the settings
// section title users reported. Every coverage gate saw a non-empty Arabic
// string, so only a named check can keep it out.
//
// Run:  npx vitest run src/app/__tests__/arabicRulesAndDatabasesAreSpelledRight.test.ts
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const AR = readFileSync(join(__dirname, '..', 'locales', 'ar.ts'), 'utf8');

describe('Arabic locale spelling', () => {
  it('has no "قواعس"', () => {
    expect(AR.includes('قواعس')).toBe(false);
  });

  it('spells the settings databases title correctly', () => {
    expect(AR).toContain('"settings.databases_title": "قواعد البيانات والموارد"');
  });
});
