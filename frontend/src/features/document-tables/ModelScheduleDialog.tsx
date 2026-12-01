// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Quantity schedule of a BIM model: element quantities summed by category
 * into the same tables a document yields, with the same export, round trip
 * and push. Opened from the BIM page for the active model, or from the
 * Tables tab of a document with a model picker.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { WideModal } from '@/shared/ui';
import { fetchBIMModels } from '@/features/bim/api';
import { DocumentTablesPanel } from './DocumentTablesPanel';

interface Props {
  projectId: string;
  /** The model to schedule; left out, the dialog lets the user pick one. */
  modelId?: string | null;
  modelName?: string;
  onClose: () => void;
}

export function ModelScheduleDialog({ projectId, modelId, modelName, onClose }: Props) {
  const { t } = useTranslation();
  const [picked, setPicked] = useState<string>(modelId ?? '');
  const models = useQuery({
    queryKey: ['bim-models', projectId],
    queryFn: () => fetchBIMModels(projectId),
    enabled: !modelId && !!projectId,
  });
  const name = modelName ?? models.data?.items.find((m) => m.id === picked)?.name;

  return (
    <WideModal
      open
      onClose={onClose}
      size="xl"
      title={t('document_tables.model_title', { defaultValue: 'Model quantity schedule' })}
      subtitle={name}
    >
      <div className="space-y-4">
        {!modelId && (
          <select
            className="rounded border border-border-light bg-surface-primary px-2 py-1 text-sm"
            value={picked}
            aria-label={t('document_tables.pick_model', { defaultValue: 'Choose a model' })}
            onChange={(e) => setPicked(e.target.value)}
          >
            <option value="">{t('document_tables.pick_model', { defaultValue: 'Choose a model' })}</option>
            {(models.data?.items ?? []).map((m) => (
              <option key={m.id} value={m.id}>
                {m.name}
              </option>
            ))}
          </select>
        )}
        {picked && <DocumentTablesPanel key={picked} projectId={projectId} modelId={picked} />}
      </div>
    </WideModal>
  );
}
