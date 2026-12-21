// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import type { Topic } from '../api';
import { isOverdue } from '../issueStatus';

const topic = (due_date: string | null, topic_status = 'Open') =>
  ({ due_date, topic_status }) as unknown as Topic;

const NOON_20_DEC = Date.parse('2026-12-20T12:00:00Z');

describe('isOverdue (BCF topics)', () => {
  it('a day deadline is not overdue on the day itself', () => {
    expect(isOverdue(topic('2026-12-20T00:00:00Z'), NOON_20_DEC)).toBe(false);
    expect(isOverdue(topic('2026-12-20T00:00:00+00:00'), NOON_20_DEC)).toBe(false);
    expect(isOverdue(topic('2026-12-20'), NOON_20_DEC)).toBe(false);
  });

  it('a day deadline is overdue from the next day', () => {
    expect(isOverdue(topic('2026-12-19T00:00:00Z'), NOON_20_DEC)).toBe(true);
  });

  it('a deadline with a time of day is compared to the instant', () => {
    expect(isOverdue(topic('2026-12-20T09:00:00Z'), NOON_20_DEC)).toBe(true);
    expect(isOverdue(topic('2026-12-20T17:00:00Z'), NOON_20_DEC)).toBe(false);
  });

  it('closed or undated topics are never overdue', () => {
    expect(isOverdue(topic('2026-12-01T00:00:00Z', 'Closed'), NOON_20_DEC)).toBe(false);
    expect(isOverdue(topic(null), NOON_20_DEC)).toBe(false);
  });
});
