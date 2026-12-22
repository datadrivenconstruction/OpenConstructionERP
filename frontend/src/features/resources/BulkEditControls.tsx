import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/shared/ui';
import type { BulkAssignmentEdit } from './api';

type Status = NonNullable<BulkAssignmentEdit['status']>;
const STATUSES: Status[] = ['confirmed', 'in_progress', 'completed', 'cancelled'];

/** Builds the payload from the three optional fields; null when nothing is set. */
export function buildBulkEdit(
  ids: string[],
  priority: string,
  status: string,
  shiftDays: string,
): BulkAssignmentEdit | null {
  const body: BulkAssignmentEdit = { ids };
  if (priority) body.priority = Number(priority);
  if (status) body.status = status as Status;
  const shift = Number.parseInt(shiftDays, 10);
  if (Number.isFinite(shift) && shift !== 0) body.shift_days = shift;
  return body.priority === undefined && body.status === undefined && body.shift_days === undefined
    ? null
    : body;
}

export function BulkEditControls({
  ids,
  pending,
  onApply,
}: {
  ids: string[];
  pending: boolean;
  onApply: (body: BulkAssignmentEdit) => void;
}) {
  const { t } = useTranslation();
  const [priority, setPriority] = useState('');
  const [status, setStatus] = useState('');
  const [shift, setShift] = useState('');
  const body = buildBulkEdit(ids, priority, status, shift);
  const field = 'h-7 rounded border border-border-light bg-surface-primary px-1.5 text-xs';
  const keep = t('resources.bulk_edit_keep', { defaultValue: 'No change' });

  return (
    <div className="flex flex-wrap items-center gap-2" data-testid="assign-bulk-edit">
      <label className="flex items-center gap-1">
        <span className="text-content-tertiary">
          {t('resources.bulk_edit_priority', { defaultValue: 'Priority (1-5)' })}
        </span>
        <select
          className={field}
          value={priority}
          onChange={(e) => setPriority(e.target.value)}
          data-testid="assign-bulk-priority"
        >
          <option value="">{keep}</option>
          {[1, 2, 3, 4, 5].map((p) => (
            <option key={p} value={String(p)}>
              {p}
            </option>
          ))}
        </select>
      </label>
      <label className="flex items-center gap-1">
        <span className="text-content-tertiary">{t('common.status', { defaultValue: 'Status' })}</span>
        <select
          className={field}
          value={status}
          onChange={(e) => setStatus(e.target.value)}
          data-testid="assign-bulk-status"
        >
          <option value="">{keep}</option>
          {STATUSES.map((s) => (
            <option key={s} value={s}>
              {t(`resources.status_${s}`, { defaultValue: s })}
            </option>
          ))}
        </select>
      </label>
      <label className="flex items-center gap-1">
        <span className="text-content-tertiary">
          {t('resources.bulk_edit_shift_days', { defaultValue: 'Shift by days' })}
        </span>
        <input
          type="number"
          min={-3650}
          max={3650}
          step={1}
          className={`${field} w-16`}
          value={shift}
          onChange={(e) => setShift(e.target.value)}
          data-testid="assign-bulk-shift"
        />
      </label>
      <Button
        size="sm"
        variant="secondary"
        disabled={!body || pending}
        onClick={() => body && onApply(body)}
        data-testid="assign-bulk-apply"
      >
        {t('common.apply', { defaultValue: 'Apply' })}
      </Button>
    </div>
  );
}
