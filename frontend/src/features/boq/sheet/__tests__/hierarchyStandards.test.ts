import { describe, expect, it } from 'vitest';
import { levelKey, ordinalHeaderKey, standardFamily } from '../hierarchy';

describe('standardFamily', () => {
  it('reads every spelling of Uniformat as its own family', () => {
    for (const name of ['uniformat', 'Uniformat II', 'UNIFORMAT_2', 'uniformat-ii']) {
      expect(standardFamily(name)).toBe('uniformat');
    }
  });

  it('names the three Uniformat levels and its code column', () => {
    expect([0, 1, 2, 5].map((level) => levelKey('Uniformat II', level))).toEqual([
      'boq.sheet.level_uniformat_1',
      'boq.sheet.level_uniformat_2',
      'boq.sheet.level_uniformat_3',
      'boq.sheet.level_uniformat_3',
    ]);
    expect(ordinalHeaderKey('uniformat')).toBe('boq.sheet.col_ordinal_uniformat');
  });

  it('keeps the other standards where they were', () => {
    expect(['DIN 276', 'NRM 1', 'MasterFormat', 'GAEB', 'custom'].map(standardFamily)).toEqual([
      'din276',
      'nrm',
      'masterformat',
      'gaeb',
      'generic',
    ]);
  });
});
