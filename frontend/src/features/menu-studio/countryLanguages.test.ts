// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { languagesFor, nearestShipped } from './countryLanguages';

describe('country languages', () => {
  it('orders Central Asian languages as the founder table says', () => {
    expect(languagesFor('tj')).toEqual(['en', 'ru']);
    expect(languagesFor('kg')).toEqual(['en', 'ru', 'ky']);
    expect(languagesFor('kz')).toEqual(['en', 'ru', 'kk', 'tr']);
    expect(languagesFor('uz')).toEqual(['en', 'ru', 'uz', 'tr']);
  });

  it('leads with the national language where one is shipped', () => {
    expect(languagesFor('de')[0]).toBe('de');
    expect(languagesFor('br')[0]).toBe('pt-BR');
    expect(languagesFor('ch')).toEqual(['de', 'fr', 'it', 'en']);
  });

  it('falls back to the nearest shipped locale, then English', () => {
    expect(nearestShipped('pt-AO')).toBe('pt');
    expect(nearestShipped('sr')).toBe('en');
    expect(languagesFor(null)).toEqual(['en']);
    expect(languagesFor('zz')).toEqual(['en']);
  });
});
