// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Design revision scope diff: which element keys were added, removed or changed
// between two model versions and how many links each activity would carry over.

import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { GitCompare } from 'lucide-react';

import { Badge, Button } from '@/shared/ui';
import { getErrorMessage } from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import { relinkApi, type CarryResponse } from './relinkApi';

export interface CarryModelOption {
  id: string;
  name: string;
}

interface ModelCarryPanelProps {
  scheduleId: string;
  models: CarryModelOption[];
  canEdit?: boolean;
}

const KEY_SAMPLE = 8;

function KeyList({ label, keys, total, tone }: { label: string; keys: string[]; total: number; tone: 'success' | 'error' | 'warning' }) {
  const { t } = useTranslation();
  return (
    <div className="min-w-0 flex-1" data-testid={`carry-scope-${tone}`}>
      <div className="mb-1 flex items-center gap-1.5 text-xs font-semibold text-content-secondary">
        {label} <Badge variant={tone}>{total}</Badge>
      </div>
      <ul className="space-y-0.5 text-2xs text-content-tertiary">
        {keys.slice(0, KEY_SAMPLE).map((k) => (
          <li key={k} className="truncate font-mono">{k}</li>
        ))}
        {total > KEY_SAMPLE && (
          <li>{t('schedule.carry.more', { defaultValue: '+{{n}} more', n: total - KEY_SAMPLE })}</li>
        )}
      </ul>
    </div>
  );
}

export function ModelCarryPanel({ scheduleId, models, canEdit = true }: ModelCarryPanelProps) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const queryClient = useQueryClient();
  const [fromId, setFromId] = useState(models[1]?.id ?? '');
  const [toId, setToId] = useState(models[0]?.id ?? '');
  const [result, setResult] = useState<CarryResponse | null>(null);

  const fail = (err: unknown) =>
    addToast({ type: 'error', title: t('common.error', { defaultValue: 'Error' }), message: getErrorMessage(err) });
  const preview = useMutation({
    mutationFn: () => relinkApi.previewCarry(scheduleId, fromId, toId),
    onSuccess: setResult,
    onError: fail,
  });
  const apply = useMutation({
    mutationFn: () => relinkApi.applyCarry(scheduleId, fromId, toId),
    onSuccess: (res) => {
      setResult(res);
      queryClient.invalidateQueries({ queryKey: ['gantt', scheduleId] });
      queryClient.invalidateQueries({ queryKey: ['schedule', scheduleId] });
      addToast({
        type: 'success',
        title: t('schedule.carry.applied', {
          defaultValue: '{{n}} links carried to the new model',
          n: res.carried_total,
        }),
      });
    },
    onError: fail,
  });

  if (models.length < 2) return null;
  const same = fromId === toId || !fromId || !toId;
  const select = 'rounded-lg border border-border-light bg-surface-primary px-2 py-1 text-sm';
  const changedInputs = () => setResult(null);

  return (
    <div data-testid="model-carry-panel" className="mt-4 space-y-3 rounded-xl border border-border-light p-3">
      <div className="flex items-center gap-2">
        <GitCompare size={16} className="text-content-secondary" />
        <h3 className="oe-card-title">{t('schedule.carry.title', { defaultValue: 'Design revision: carry links' })}</h3>
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-2xs font-semibold uppercase text-content-tertiary">
          {t('schedule.carry.from', { defaultValue: 'From model' })}
          <select aria-label={t('schedule.carry.from', { defaultValue: 'From model' })} className={`${select} mt-1 block`} value={fromId}
            onChange={(e) => { setFromId(e.target.value); changedInputs(); }}>
            {models.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
          </select>
        </label>
        <label className="text-2xs font-semibold uppercase text-content-tertiary">
          {t('schedule.carry.to', { defaultValue: 'To model' })}
          <select aria-label={t('schedule.carry.to', { defaultValue: 'To model' })} className={`${select} mt-1 block`} value={toId}
            onChange={(e) => { setToId(e.target.value); changedInputs(); }}>
            {models.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
          </select>
        </label>
        <Button variant="secondary" size="sm" disabled={same} loading={preview.isPending} onClick={() => preview.mutate()}>
          {t('schedule.carry.preview', { defaultValue: 'Compare' })}
        </Button>
      </div>

      {result && (
        <div className="space-y-3">
          <div className="flex flex-col gap-3 sm:flex-row">
            <KeyList label={t('schedule.carry.added', { defaultValue: 'Added' })} keys={result.scope.added} total={result.scope.added_count} tone="success" />
            <KeyList label={t('schedule.carry.removed', { defaultValue: 'Removed' })} keys={result.scope.removed} total={result.scope.removed_count} tone="error" />
            <KeyList label={t('schedule.carry.changed', { defaultValue: 'Changed' })} keys={result.scope.changed} total={result.scope.changed_count} tone="warning" />
          </div>
          {result.activities.length === 0 ? (
            <p className="text-xs text-content-tertiary">
              {t('schedule.carry.no_activities', { defaultValue: 'No activity has links to carry.' })}
            </p>
          ) : (
            <table className="w-full text-xs" data-testid="carry-activities">
              <thead>
                <tr className="text-left text-content-tertiary">
                  <th>{t('schedule.carry.activity', { defaultValue: 'Activity' })}</th>
                  <th className="text-right">{t('schedule.carry.carried', { defaultValue: 'Carried' })}</th>
                  <th className="text-right">{t('schedule.carry.dropped', { defaultValue: 'Dropped' })}</th>
                </tr>
              </thead>
              <tbody>
                {result.activities.map((a) => (
                  <tr key={a.activity_id}>
                    <td>{a.activity_name}</td>
                    <td className="text-right tabular-nums">{a.carried}</td>
                    <td className="text-right tabular-nums">{a.removed_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {canEdit && !result.applied && (
            <Button variant="primary" size="sm" loading={apply.isPending} onClick={() => apply.mutate()}>
              {t('schedule.carry.apply', { defaultValue: 'Carry links' })}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}
