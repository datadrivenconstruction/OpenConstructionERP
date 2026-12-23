import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { WIZARD_MATURITY } from './wizardMaturity';

const FEATURES = join(__dirname, '..');

function wizardFiles(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) wizardFiles(full, out);
    else if (/Wizard\.tsx$/.test(name)) out.push(full);
  }
  return out;
}

describe('wizard maturity labels', () => {
  const files = wizardFiles(FEATURES);

  it('finds the wizards', () => {
    expect(files.length).toBeGreaterThanOrEqual(8);
  });

  it('every wizard renders a badge with a registered id', () => {
    const missing: string[] = [];
    for (const f of files) {
      const ids = [...readFileSync(f, 'utf8').matchAll(/<WizardMaturityBadge id="(\w+)"/g)].map((m) => m[1] ?? '');
      if (ids.length === 0 || ids.some((id) => !(id in WIZARD_MATURITY))) missing.push(f);
    }
    expect(missing).toEqual([]);
  });

  it('every registry entry is used by some wizard', () => {
    const all = files.map((f) => readFileSync(f, 'utf8')).join('\n');
    const unused = Object.keys(WIZARD_MATURITY).filter((id) => !all.includes(`<WizardMaturityBadge id="${id}"`));
    expect(unused).toEqual([]);
  });
});
