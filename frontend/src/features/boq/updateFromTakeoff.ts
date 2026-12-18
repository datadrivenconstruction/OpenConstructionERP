// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * "Update from takeoff" on a bill row: the position takes the quantity of the
 * measurement(s) linked to it, overwriting a hand-typed figure on purpose.
 */
import { useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { useQueryClient } from '@tanstack/react-query';
import type { TFunction } from 'i18next';
import { useToastStore } from '@/stores/useToastStore';
import { estimateToolsApi, type PositionSyncResult } from './estimateToolsApi';

/** A position fed by a PDF takeoff measurement carries its id in metadata. */
export function hasTakeoffLink(metadata: Record<string, unknown> | null | undefined): boolean {
  const id = metadata?.pdf_measurement_id;
  return typeof id === 'string' && id.length > 0;
}

export interface TakeoffUpdateToast {
  type: 'success' | 'info' | 'warning' | 'error';
  title: string;
  message?: string;
}

/** The toast that says what an update did, never a silent no-op. */
export function takeoffUpdateToast(
  t: TFunction,
  r: Pick<PositionSyncResult, 'outcome' | 'unit'> & Partial<PositionSyncResult>,
): TakeoffUpdateToast {
  switch (r.outcome) {
    case 'changed':
      return {
        type: 'success',
        title: t('boq.takeoff_update.done', { defaultValue: 'Quantity updated from takeoff' }),
        message: `${r.old_quantity} → ${r.new_quantity} ${r.unit}`.trim(),
      };
    case 'unchanged':
      return {
        type: 'info',
        title: t('boq.takeoff_update.unchanged', { defaultValue: 'The quantity already matches the takeoff' }),
      };
    case 'skipped_locked':
      return {
        type: 'warning',
        title: t('boq.takeoff_update.locked', { defaultValue: 'The bill is locked, the quantity was not changed' }),
      };
    case 'skipped_unit':
      return {
        type: 'error',
        title: t('boq.takeoff_update.unit', {
          defaultValue: 'The measurement cannot be stated in {{unit}}, the quantity was not changed',
          unit: r.unit,
        }),
      };
    case 'skipped_foreign':
      return {
        type: 'error',
        title: t('boq.takeoff_update.foreign', {
          defaultValue: 'The linked measurement belongs to another project, the quantity was not changed',
        }),
      };
    default:
      return {
        type: 'warning',
        title: t('boq.takeoff_update.no_value', { defaultValue: 'The linked measurement has no quantity yet' }),
      };
  }
}

/** One click "Update from takeoff": API call, bill refetch, and a toast that says what happened. */
export function useUpdateFromTakeoff(): (positionId: string) => Promise<void> {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  return useCallback(
    async (positionId: string) => {
      try {
        const result = await estimateToolsApi.updateFromTakeoff(positionId);
        addToast(takeoffUpdateToast(t, result));
        if (result.outcome === 'changed') {
          queryClient.invalidateQueries({ queryKey: ['boq'] });
          queryClient.invalidateQueries({ queryKey: ['takeoff-linked-boq'] });
        }
      } catch (err) {
        addToast({
          type: 'error',
          title: t('boq.takeoff_update.failed', { defaultValue: 'Could not update from takeoff' }),
          message: err instanceof Error ? err.message : '',
        });
      }
    },
    [addToast, queryClient, t],
  );
}
