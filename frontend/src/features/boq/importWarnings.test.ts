// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect } from 'vitest';
import { importWarningLines } from './importWarnings';
import en from '@/app/locales/en';
import de from '@/app/locales/de';

function tFrom(table: Record<string, string>) {
  return (key: string, opts?: Record<string, unknown>) => {
    const template = table[key] ?? String(opts?.defaultValue ?? key);
    return template.replace(/{{(\w+)}}/g, (_, name: string) => String(opts?.[name] ?? ''));
  };
}

describe('importWarningLines', () => {
  it('words the costs ambiguity warning with its count and examples', () => {
    const lines = importWarningLines(
      { warnings: [{ code: 'ambiguous_rate_separator', count: 3, examples: ['1.234', '2.500'] }] },
      tFrom(en.translation),
    );
    expect(lines).toEqual([
      '3 rates such as 1.234, 2.500 were read with a decimal point: nothing in the rate column shows whether a dot separates thousands. Check them',
    ]);
  });

  it('lists zero and negative quantities of a model', () => {
    const lines = importWarningLines(
      {
        quantity_warnings: [
          { set: 'Qto_WallBaseQuantities', quantity: 'NetVolume', reason: 'zero' },
          { set: 'Qto_SlabBaseQuantities', quantity: 'NetArea', reason: 'negative' },
        ],
      },
      tFrom(de.translation),
    );
    expect(lines).toHaveLength(2);
    expect(lines[0]).toContain('NetVolume');
    expect(lines[1]).toContain('NetArea');
    expect(lines[0]).not.toBe(lines[1]);
  });

  it('leaves info notes out and counts what it cuts off', () => {
    const warnings = [
      { severity: 'info', message: 'Unit rate is zero' },
      ...Array.from({ length: 7 }, (_, i) => ({ severity: 'warning', message: `w${i}` })),
    ];
    const lines = importWarningLines({ warnings }, tFrom({}));
    expect(lines).toHaveLength(6);
    expect(lines[0]).toBe('w0');
    expect(lines[5]).toBe('and 2 more');
  });
});
