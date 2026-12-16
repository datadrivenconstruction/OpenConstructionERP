// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { presetSectionOrder } from '../data/scale-helpers';

describe('preset scale menu order follows the project unit system', () => {
  it('imperial lists architectural, then engineering, then metric', () => {
    expect(presetSectionOrder('imperial')).toEqual(['architectural', 'engineering', 'metric']);
  });
  it('metric keeps metric first', () => {
    expect(presetSectionOrder('metric')).toEqual(['metric', 'architectural', 'engineering']);
  });
});
