// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Tests for <TriggerPanel /> - the event-trigger picker in the agent builder.
//
// Coverage:
//   1. Only triggers wired to a live event are listed; no "Coming soon" badge.
//   2. Toggling a trigger reports the new selection.
//   3. Empty state when nothing is wired.
//   4. The note says runs are for review and states the grouping and hourly cap.

import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';

import type { EventTriggerDescriptor } from '../api';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (_key: string, opts?: { defaultValue?: string } & Record<string, unknown>) => {
      if (typeof opts === 'object' && opts && 'defaultValue' in opts) {
        let dv = String(opts.defaultValue ?? '');
        for (const [k, v] of Object.entries(opts)) {
          if (k === 'defaultValue') continue;
          dv = dv.replaceAll(`{{${k}}}`, String(v));
        }
        return dv;
      }
      return _key;
    },
    i18n: { language: 'en' },
  }),
  initReactI18next: { type: '3rdParty', init: () => undefined },
}));

import { TriggerPanel } from '../components/TriggerPanel';

const TRIGGERS: EventTriggerDescriptor[] = [
  { name: 'rfi_created', label: 'When an RFI is created', description: 'RFI', available: true },
  {
    name: 'boq_position_changed',
    label: 'When a BOQ position changes',
    description: 'BOQ',
    available: true,
  },
  { name: 'not_wired', label: 'When something unwired happens', description: 'x', available: false },
];

afterEach(() => cleanup());

describe('TriggerPanel', () => {
  it('lists only live triggers and never shows a coming-soon badge', () => {
    render(<TriggerPanel triggers={TRIGGERS} selected={[]} onChange={() => undefined} />);
    expect(screen.getByText('When an RFI is created')).toBeTruthy();
    expect(screen.getByText('When a BOQ position changes')).toBeTruthy();
    expect(screen.queryByText('When something unwired happens')).toBeNull();
    expect(screen.queryByText('Coming soon')).toBeNull();
    const boxes = screen.getAllByRole('checkbox') as HTMLInputElement[];
    expect(boxes).toHaveLength(2);
    expect(boxes.every((b) => !b.disabled)).toBe(true);
  });

  it('reports the toggled selection', () => {
    const onChange = vi.fn();
    render(<TriggerPanel triggers={TRIGGERS} selected={['rfi_created']} onChange={onChange} />);
    const boxes = screen.getAllByRole('checkbox') as HTMLInputElement[];
    expect(boxes[0]!.checked).toBe(true);
    fireEvent.click(boxes[1]!);
    expect(onChange).toHaveBeenCalledWith(['rfi_created', 'boq_position_changed']);
    fireEvent.click(boxes[0]!);
    expect(onChange).toHaveBeenCalledWith([]);
  });

  it('shows the empty state when no trigger is wired', () => {
    render(<TriggerPanel triggers={[TRIGGERS[2]!]} selected={[]} onChange={() => undefined} />);
    expect(screen.getByText('No event triggers are available yet.')).toBeTruthy();
    expect(screen.queryAllByRole('checkbox')).toHaveLength(0);
  });

  it('explains review, grouping and the hourly cap', () => {
    render(<TriggerPanel triggers={TRIGGERS} selected={[]} onChange={() => undefined} />);
    expect(screen.getByText(/nothing is applied automatically/)).toBeTruthy();
    expect(screen.getByText(/at most 12 times an hour/)).toBeTruthy();
  });
});
