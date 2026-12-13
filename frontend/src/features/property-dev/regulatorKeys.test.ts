import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

// Every regulator card on CompliancePage resolves `regulator_desc.<code>` and
// `regulator.<code>`; a code without an English entry renders the raw key.
describe('CompliancePage regulator i18n keys', () => {
  const page = readFileSync(resolve(__dirname, 'CompliancePage.tsx'), 'utf8');
  const en = readFileSync(resolve(__dirname, '../../app/locales/en.ts'), 'utf8');
  const codes = [...page.matchAll(/code: '([A-Z0-9]+)'/g)].map((m) => m[1]!.toLowerCase());

  it('has regulator codes', () => expect(codes.length).toBeGreaterThanOrEqual(4));
  it.each(codes)('regulator_desc.%s exists in en', (code) => {
    expect(en).toContain(`"propdev.compliance.regulator_desc.${code}"`);
  });
});
