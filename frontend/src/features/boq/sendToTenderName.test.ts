// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect } from 'vitest';
import { defaultPackageName } from './SendToTenderDialog';

const rows = [
  { id: 's1', ordinal: '01', description: 'Hardscape' },
  { id: 's2', ordinal: '02', description: 'Softscape' },
];
const fallback = (name: string) => `Tender - ${name}`;

describe('a package made from the bill is named after what it holds', () => {
  it('takes the name of the one section chosen', () => {
    expect(defaultPackageName(rows, ['s1'], 'Garden estimate', fallback)).toBe('Hardscape');
  });

  it('takes the estimate name for several sections or the whole bill', () => {
    expect(defaultPackageName(rows, ['s1', 's2'], 'Garden estimate', fallback)).toBe('Tender - Garden estimate');
    expect(defaultPackageName(rows, [], 'Garden estimate', fallback)).toBe('Tender - Garden estimate');
  });
});
