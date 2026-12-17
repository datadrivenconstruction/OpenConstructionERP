// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import type { TFunction } from 'i18next';
import { hasTakeoffLink, takeoffUpdateToast } from './updateFromTakeoff';

const t = ((_k: string, o?: { defaultValue?: string; unit?: string }) =>
  (o?.defaultValue ?? '').replace('{{unit}}', o?.unit ?? '')) as unknown as TFunction;
const base = { old_quantity: '500', new_quantity: '34.84', unit: 'm2', measurement_id: 'm1' };

describe('update from takeoff', () => {
  it('is offered only on rows fed by a takeoff measurement', () => {
    expect(hasTakeoffLink({ pdf_measurement_id: 'm1' })).toBe(true);
    expect(hasTakeoffLink({ pdf_measurement_source: 'x' })).toBe(false);
    expect(hasTakeoffLink(undefined)).toBe(false);
  });
  it('reports the hand-edited figure it replaced', () => {
    const toast = takeoffUpdateToast(t, { ...base, outcome: 'changed' });
    expect(toast.type).toBe('success');
    expect(toast.message).toBe('500 → 34.84 m2');
  });
  it('never fails silently', () => {
    expect(takeoffUpdateToast(t, { ...base, outcome: 'unchanged' }).type).toBe('info');
    expect(takeoffUpdateToast(t, { ...base, outcome: 'skipped_locked' }).type).toBe('warning');
    expect(takeoffUpdateToast(t, { ...base, outcome: 'skipped_unit' }).title).toContain('m2');
  });
});
