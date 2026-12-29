// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** A refused save of an estimate line shows both entries and loses neither. */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { ApiError } from '@/shared/lib/api';
import type { Position } from '../api';
import { addConflict, conflictingPosition, conflictRows, PositionSaves } from '../positionConflict';
import { PositionConflictDialog } from '../PositionConflictDialog';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string, o?: { defaultValue?: string }) => o?.defaultValue ?? key }),
  initReactI18next: { type: '3rdParty', init: () => {} },
}));

afterEach(cleanup);

const line = (over: Partial<Position> = {}): Position => ({
  id: 'p1',
  boq_id: 'b1',
  parent_id: null,
  ordinal: '01.001',
  description: 'Wall',
  unit: 'm2',
  quantity: 10,
  unit_rate: 50,
  total: 500,
  classification: {},
  source: 'manual',
  confidence: null,
  validation_status: 'pending',
  sort_order: 0,
  metadata: {},
  version: 1,
  ...over,
} as Position);

const refusal = (detail: unknown, status = 409) => new ApiError(status, 'Conflict', { detail });

describe('conflictingPosition', () => {
  it('reads the stored line and its string amounts', () => {
    const stored = conflictingPosition(
      refusal({ code: 'version_conflict', current: { ...line({ version: 2 }), quantity: '12.5' } }),
    );
    expect(stored?.version).toBe(2);
    expect(stored?.quantity).toBe(12.5);
  });

  it('leaves every other refusal to the normal error path', () => {
    expect(conflictingPosition(refusal('This estimate is locked'))).toBeNull();
    expect(conflictingPosition(refusal({ code: 'version_conflict', current: line() }, 400))).toBeNull();
    expect(conflictingPosition(new Error('offline'))).toBeNull();
  });
});

describe('PositionSaves', () => {
  it('sends a quick second edit on the version the first one produced', async () => {
    const saves = new PositionSaves();
    const sent: (number | undefined)[] = [];
    const send = async (version: number | undefined) => {
      sent.push(version);
      return line({ version: (version ?? 0) + 1 });
    };
    await Promise.all([saves.run('p1', 1, send), saves.run('p1', 1, send), saves.run('p2', 7, send)]);
    expect(sent.filter((v) => v !== 7)).toEqual([1, 2]);
    expect(sent).toContain(7);
  });

  it('never skips over a save of somebody else', async () => {
    const saves = new PositionSaves();
    await saves.run('p1', 1, async () => line({ version: 2 }));
    const send = vi.fn(async () => line({ version: 4 }));
    await saves.run('p1', 3, send);
    expect(send).toHaveBeenCalledWith(3);
  });

  it('carries on after a refused save', async () => {
    const saves = new PositionSaves();
    await expect(saves.run('p1', 1, async () => Promise.reject(refusal('no')))).rejects.toThrow();
    const send = vi.fn(async () => line({ version: 3 }));
    await saves.run('p1', 2, send);
    expect(send).toHaveBeenCalledWith(2);
  });
});

describe('conflictRows', () => {
  it('lists my entry and what the other person changed in another column', () => {
    const rows = conflictRows({
      id: 'p1',
      data: { description: 'My text' },
      seen: line(),
      stored: line({ quantity: 12, version: 2 }),
    });
    expect(rows).toEqual([
      { field: 'description', mine: 'My text', stored: 'Wall' },
      { field: 'quantity', mine: '12', stored: '12' },
    ]);
  });

  it('shows custom columns and resources held in the metadata', () => {
    const rows = conflictRows({
      id: 'p1',
      data: { metadata: { custom_fields: { Supplier: 'Mine' } } },
      seen: line(),
      stored: line({
        metadata: {
          custom_fields: { Supplier: 'Theirs' },
          resources: [{ name: 'Crew', quantity: 2, unit: 'h', unit_rate: 40 }],
        },
      }),
    });
    expect(rows).toContainEqual({ field: 'Supplier', custom: true, mine: 'Mine', stored: 'Theirs' });
    expect(rows).toContainEqual({ field: 'resources', mine: '', stored: 'Crew: 2 h × 40' });
  });

  it('joins two refused edits of one line', () => {
    const first = { id: 'p1', data: { description: 'A' }, seen: line(), stored: line({ version: 2 }) };
    const second = { id: 'p1', data: { quantity: 3 }, seen: line({ version: 2 }), stored: line({ version: 3 }) };
    const [open, ...rest] = addConflict([first], second);
    expect(rest).toEqual([]);
    expect(open?.data).toEqual({ description: 'A', quantity: 3 });
    expect(open?.seen?.version).toBe(1);
    expect(open?.stored.version).toBe(3);
  });
});

describe('PositionConflictDialog', () => {
  it('shows both texts and returns the choice', () => {
    const onResolve = vi.fn();
    render(
      <PositionConflictDialog
        conflict={{
          id: 'p1',
          data: { description: 'My text' },
          seen: line(),
          stored: line({ description: 'Their text', version: 2 }),
        }}
        onResolve={onResolve}
      />,
    );
    const row = screen.getByTestId('conflict-row-description');
    expect(row.textContent).toContain('My text');
    expect(row.textContent).toContain('Their text');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onResolve).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('position-conflict-keep-mine'));
    expect(onResolve).toHaveBeenCalledWith('mine');
  });
});
