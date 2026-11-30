import { describe, expect, it } from 'vitest';
import { bimModelPath } from './bimModelPath';

describe('bimModelPath', () => {
  it('keeps the highlight query when redirecting /bim?... to /bim/<modelId>', () => {
    expect(bimModelPath('/bim', 'm1', '?highlight=a,b')).toBe('/bim/m1?highlight=a,b');
  });
  it('adds no query when there is none', () => {
    expect(bimModelPath('/bim', 'm1', '')).toBe('/bim/m1');
    expect(bimModelPath('/projects/p/bim', 'm1', '?')).toBe('/projects/p/bim/m1');
  });
});
