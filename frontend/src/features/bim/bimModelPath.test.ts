import { describe, expect, it } from 'vitest';
import { bimHighlightUrl, bimModelPath } from './bimModelPath';

describe('bimModelPath', () => {
  it('keeps the highlight query when redirecting /bim?... to /bim/<modelId>', () => {
    expect(bimModelPath('/bim', 'm1', '?highlight=a,b')).toBe('/bim/m1?highlight=a,b');
  });
  it('adds no query when there is none', () => {
    expect(bimModelPath('/bim', 'm1', '')).toBe('/bim/m1');
    expect(bimModelPath('/projects/p/bim', 'm1', '?')).toBe('/projects/p/bim/m1');
  });
});

describe('bimHighlightUrl', () => {
  it('is the one URL every BOQ "show in model" link opens', () => {
    expect(bimHighlightUrl('m1', ['a', 'b'])).toBe('/bim/m1?highlight=a%2Cb');
    expect(bimHighlightUrl('m1', ['a'])).toBe('/bim/m1?highlight=a');
  });
});
