// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { isOverdue } from '../ClashDetectionPage';

const today = new Date(2026, 11, 20, 9, 0, 0);

describe('isOverdue', () => {
  it('flags an open clash whose due day has passed', () => {
    expect(isOverdue('2026-12-19', 'active', today)).toBe(true);
    expect(isOverdue('2026-12-19', 'new', today)).toBe(true);
  });

  it('does not flag a clash due today or later', () => {
    expect(isOverdue('2026-12-20', 'active', today)).toBe(false);
    expect(isOverdue('2027-01-05', 'reviewed', today)).toBe(false);
  });

  it('never flags a clash that is already closed', () => {
    for (const status of ['approved', 'resolved', 'ignored']) {
      expect(isOverdue('2026-12-01', status, today)).toBe(false);
    }
  });

  it('ignores an empty due date', () => {
    expect(isOverdue(null, 'active', today)).toBe(false);
    expect(isOverdue('', 'active', today)).toBe(false);
  });
});
