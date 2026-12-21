import { describe, expect, it } from 'vitest';

import { evmFromWire, type EVMWire } from './api';

const wire: EVMWire = {
  bac: '4573360', pv: '45734', ev: '0', ac: '1912775', sv: '-45734', cv: '-1912775',
  spi: 0, cpi: 0, eac: '4573360', etc: '2660585', vac: '0', tcpi: 1,
  time_elapsed_pct: 0, schedule_progress_pct: 0, status: 'critical', spi_capped: true,
};

describe('evmFromWire', () => {
  it('reads the decimal strings as amounts', () => {
    const evm = evmFromWire(wire);
    expect([evm.bac, evm.ac, evm.etc]).toEqual([4573360, 1912775, 2660585]);
    expect(evm.ac_available).toBe(true);
  });

  it('keeps an unavailable actual apart from a zero one', () => {
    const evm = evmFromWire({ ...wire, bac: '0', ac: null });
    expect(evm.ac).toBe(0);
    expect(evm.ac_available).toBe(false);
  });
});
