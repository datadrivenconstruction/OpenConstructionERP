import { describe, it, expect } from 'vitest';
import { buildPreviewCsv } from './helpers';

const pos = (over = {}) => ({
  group_id: 'g1', group_key: 'k', section_path: ['A', 'B'], description: 'Wall, "brick"',
  unit: 'm2', quantity: 12.5, unit_rate: '10.00', currency: 'EUR', line_total: '125.00',
  confidence: 0.9, confidence_band: 'high', resources: [], confirmed: true, ...over,
});

describe('buildPreviewCsv', () => {
  it('writes BOM, header and quoted rows', () => {
    const csv = buildPreviewCsv([pos()] as never);
    expect(csv.startsWith('\uFEFFsection,description')).toBe(true);
    expect(csv.split('\r\n')[1]).toBe('A / B,"Wall, ""brick""",m2,12.5,10.00,EUR,125.00,0.9');
  });
  it('leaves null confidence empty', () => {
    expect(buildPreviewCsv([pos({ confidence: null })] as never).endsWith(',125.00,')).toBe(true);
  });
});
