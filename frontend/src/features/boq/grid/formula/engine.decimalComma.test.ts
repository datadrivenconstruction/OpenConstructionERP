import { describe, expect, it } from 'vitest';
import { evaluateFormula, normaliseFormula } from './engine';

describe('decimal comma in quantity formulas', () => {
  it('reads a decimal comma inside plain parentheses', () => {
    expect(evaluateFormula('=(2,5+1)*2')).toBe(7);
    expect(evaluateFormula('=12,5 * (3,5 + 1)')).toBe(56.25);
  });

  it('keeps the argument separator of a function call', () => {
    expect(evaluateFormula('=max(2,5)')).toBe(5);
    expect(evaluateFormula('=min(2,5)+(1,5*2)')).toBe(5);
  });

  it('leaves commas inside quotes alone', () => {
    expect(normaliseFormula('=if(1>0,"a,b",2)')).toBe('=if(1>0,"a,b",2)');
  });

  it('still reads a bare decimal comma', () => {
    expect(evaluateFormula('=2,5*3')).toBe(7.5);
  });
});
