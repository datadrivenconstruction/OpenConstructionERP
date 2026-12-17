// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect } from 'vitest';
import i18n from 'i18next';
import { imputedLabel } from '../LevelingMatrix';

const t = ((key: string, opts?: Record<string, unknown> | string) => {
  const o = typeof opts === 'string' ? { defaultValue: opts } : opts ?? {};
  return String(o.defaultValue ?? key).replace('{{count}}', String(o.count ?? ''));
}) as unknown as typeof i18n.t;

describe('an imputed levelling cell says where its rate came from', () => {
  it('names the median and how many bids it was taken over', () => {
    expect(imputedLabel({ imputed_rule: 'median_of_bids', imputed_from: 2 }, t)).toBe('Imputed: median of 2 bids');
  });

  it('names the estimate rate when no other bid priced the line', () => {
    expect(imputedLabel({ imputed_rule: 'reference_rate', imputed_from: 0 }, t)).toBe('Imputed: estimate rate');
  });

  it('keeps the plain mark for a server that states no rule', () => {
    expect(imputedLabel({}, t)).toBe('Imputed');
  });
});
