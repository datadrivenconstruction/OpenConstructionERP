import { describe, expect, it } from 'vitest';
import { parseLengthInput } from '../data/length-input';

const FT = 0.3048;
const IN = 0.0254;

describe('parseLengthInput notations a calibration dialog is given', () => {
  it.each([
    ['5 ft 6 in', 5 * FT + 6 * IN],
    ['5ft 6 1/2in', 5 * FT + 6.5 * IN],
    ['3/4"', 0.75 * IN],
    ['1/2 in', 0.5 * IN],
    ['1,250 mm', 1.25],
    ['12,500 mm', 12.5],
    ['1,5 mm', 0.0015],
    ['1,5 m', 1.5],
  ])('%s', (text, metres) => {
    expect(parseLengthInput(text)).toBeCloseTo(metres, 9);
  });
});
