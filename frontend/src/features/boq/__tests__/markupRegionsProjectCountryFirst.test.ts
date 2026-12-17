import { describe, expect, it } from 'vitest';
import { regionsForCountry } from '../MarkupPanel';

const regions = [
  { code: 'DACH', flag: '', standard: 'GAEB', countries: ['DE', 'AT', 'CH'] },
  { code: 'UK', flag: '', standard: 'NRM' },
  { code: 'US', flag: '', standard: 'MasterFormat/AIA' },
];

describe('regionsForCountry', () => {
  it('lists the project country template first', () => {
    expect(regionsForCountry(regions, 'us').map((r) => r.code)).toEqual(['US', 'DACH', 'UK']);
    expect(regionsForCountry(regions, 'AT').map((r) => r.code)).toEqual(['DACH', 'UK', 'US']);
  });

  it('keeps the order without a country', () => {
    expect(regionsForCountry(regions, null).map((r) => r.code)).toEqual(['DACH', 'UK', 'US']);
  });
});
