import { describe, expect, it } from 'vitest';
import { fillHeight } from './useFillViewport';

describe('the editor workspace fills the viewport below the app header', () => {
  it('takes every pixel under the header on a desktop', () => {
    expect(fillHeight(56, 720, 1280)).toBe(664);
    expect(fillHeight(56, 1080, 1920)).toBe(1024);
  });

  it('leaves room for the bottom navigation on a phone', () => {
    expect(fillHeight(56, 844, 390)).toBe(724);
  });

  it('never collapses below a usable canvas', () => {
    expect(fillHeight(300, 500, 1280)).toBe(420);
  });
});
