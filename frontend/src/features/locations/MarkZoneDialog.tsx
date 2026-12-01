// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Record progress for the zones lassoed on the plan, or for the elements selected in the model.
 *
 * Each target zone gets its own reading; the server rolls the touched BOQ positions up from their
 * zones, so the project S-curve stays consistent. Photos are uploaded to the gallery first and passed
 * as evidence; they take the zone as their location.
 */

import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useQueryClient } from '@tanstack/react-query';

import { Button, Input, WideModal } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';
import { uploadPhoto } from '@/features/documents/api';
import { getQuantityVariance } from '@/features/progress/api';
import { markZoneProgress } from './api';
import { monthLabel } from './zoneMath';

export interface MarkZoneDialogProps {
  open: boolean;
  onClose: () => void;
  projectId: string;
  locationIds?: string[];
  elementIds?: string[];
}

export function MarkZoneDialog({ open, onClose, projectId, locationIds = [], elementIds = [] }: MarkZoneDialogProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const [period, setPeriod] = useState(monthLabel);
  const [percent, setPercent] = useState('');
  const [quantity, setQuantity] = useState('');
  const [positionId, setPositionId] = useState('');
  const [workPackage, setWorkPackage] = useState('');
  const [notes, setNotes] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const [saving, setSaving] = useState(false);

  const variance = useQuery({
    queryKey: ['progress', 'quantity-variance', projectId],
    queryFn: () => getQuantityVariance(projectId),
    enabled: open && !!projectId,
    retry: false,
    staleTime: 30_000,
  });
  const positions = variance.data?.positions ?? [];

  useEffect(() => {
    if (!open) return;
    setPeriod(monthLabel());
    setPercent('');
    setQuantity('');
    setPositionId('');
    setWorkPackage('');
    setNotes('');
    setFiles([]);
    setSaving(false);
  }, [open]);

  const pct = Number(percent);
  const pctValid = percent.trim() !== '' && Number.isFinite(pct) && pct >= 0 && pct <= 100;
  const qtyValid = quantity.trim() === '' || (Number.isFinite(Number(quantity)) && Number(quantity) >= 0);
  const canSave = pctValid && qtyValid && period.trim().length > 0 && !saving;

  const save = async () => {
    if (!canSave) return;
    setSaving(true);
    try {
      const photos = await Promise.all(
        files.map((f) => uploadPhoto(projectId, f, { category: 'progress', caption: notes.trim() || undefined })),
      );
      const res = await markZoneProgress({
        project_id: projectId,
        period_label: period.trim(),
        percent_complete: pct,
        quantity_done: quantity.trim() || null,
        boq_position_id: positionId || null,
        work_package: workPackage.trim() || null,
        notes: notes.trim() || null,
        location_ids: locationIds,
        element_ids: elementIds,
        photo_ids: photos.map((p) => p.id),
      });
      await queryClient.invalidateQueries({ queryKey: ['progress'] });
      addToast({
        type: res.validation_warnings.length ? 'warning' : 'success',
        title: t('locations.mark_saved', {
          defaultValue: 'Progress recorded for {{count}} zones',
          count: res.entries.length,
        }),
        message: [
          ...res.validation_warnings.map((w) => w.message ?? ''),
          res.unmapped_elements
            ? t('locations.mark_unmapped', {
                defaultValue: '{{count}} selected elements are not in any zone and were skipped.',
                count: res.unmapped_elements,
              })
            : '',
        ]
          .filter(Boolean)
          .join(' '),
      });
      onClose();
    } catch (err) {
      addToast({
        type: 'error',
        title: t('locations.mark_failed', { defaultValue: 'Could not record progress' }),
        message: err instanceof Error ? err.message : '',
      });
    } finally {
      setSaving(false);
    }
  };

  const target = elementIds.length
    ? t('locations.mark_target_elements', { defaultValue: '{{count}} selected elements', count: elementIds.length })
    : t('locations.mark_target_zones', { defaultValue: '{{count}} zones', count: locationIds.length });

  return (
    <WideModal
      open={open}
      onClose={onClose}
      size="md"
      title={t('locations.mark_title', { defaultValue: 'Record progress by zone' })}
      subtitle={target}
      busy={saving}
    >
      <div className="flex flex-col gap-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div className="flex flex-col gap-1.5">
            <label htmlFor="zm-period" className="oe-label">
              {t('progress.record_period', { defaultValue: 'Period' })}
            </label>
            <Input id="zm-period" value={period} maxLength={20} onChange={(e) => setPeriod(e.target.value)} />
          </div>
          <div className="flex flex-col gap-1.5">
            <label htmlFor="zm-pct" className="oe-label">
              {t('progress.record_percent', { defaultValue: 'Percent complete' })}
            </label>
            <Input
              id="zm-pct"
              type="number"
              min={0}
              max={100}
              step="0.1"
              value={percent}
              onChange={(e) => setPercent(e.target.value)}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <label htmlFor="zm-qty" className="oe-label">
              {t('locations.mark_quantity', { defaultValue: 'Quantity done (optional)' })}
            </label>
            <Input
              id="zm-qty"
              type="number"
              min={0}
              step="any"
              value={quantity}
              onChange={(e) => setQuantity(e.target.value)}
            />
          </div>
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="flex flex-col gap-1.5">
            <label htmlFor="zm-pos" className="oe-label">
              {t('locations.mark_position', { defaultValue: 'BOQ position (optional)' })}
            </label>
            <select
              id="zm-pos"
              className="oe-select w-full"
              value={positionId}
              onChange={(e) => setPositionId(e.target.value)}
            >
              <option value="">
                {elementIds.length
                  ? t('locations.mark_position_linked', { defaultValue: 'Positions linked to the elements' })
                  : t('locations.mark_position_none', { defaultValue: 'The zone as a whole' })}
              </option>
              {positions.map((p) => (
                <option key={p.boq_position_id} value={p.boq_position_id}>
                  {`${p.ordinal ?? ''} ${p.description ?? ''}`.trim()}
                </option>
              ))}
            </select>
          </div>
          <div className="flex flex-col gap-1.5">
            <label htmlFor="zm-wp" className="oe-label">
              {t('locations.mark_work_package', { defaultValue: 'Work package (optional)' })}
            </label>
            <Input id="zm-wp" maxLength={64} value={workPackage} onChange={(e) => setWorkPackage(e.target.value)} />
          </div>
        </div>
        <div className="flex flex-col gap-1.5">
          <label htmlFor="zm-notes" className="oe-label">
            {t('progress.record_notes', { defaultValue: 'Notes (optional)' })}
          </label>
          <textarea
            id="zm-notes"
            rows={2}
            maxLength={2000}
            className="oe-textarea"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <label htmlFor="zm-photos" className="oe-label">
            {t('locations.mark_photos', { defaultValue: 'Photo evidence' })}
          </label>
          <input
            id="zm-photos"
            type="file"
            accept="image/*"
            multiple
            className="text-xs text-content-secondary"
            onChange={(e) => setFiles(Array.from(e.target.files ?? []).slice(0, 20))}
          />
          <p className="text-2xs text-content-tertiary">
            {t('locations.mark_photos_hint', {
              defaultValue: 'Photos are saved to the project gallery with the zone as their location.',
            })}
          </p>
        </div>
        <div className="flex justify-end gap-2 border-t border-border-light pt-3">
          <Button type="button" variant="secondary" size="sm" onClick={onClose} disabled={saving}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button type="button" size="sm" onClick={() => void save()} disabled={!canSave}>
            {t('progress.record_save', { defaultValue: 'Record progress' })}
          </Button>
        </div>
      </div>
    </WideModal>
  );
}
