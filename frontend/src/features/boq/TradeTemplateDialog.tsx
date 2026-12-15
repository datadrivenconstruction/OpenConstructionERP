// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** The trade template wizard as a dialog: pick a template, get a bill with its sections already in place. */

import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';

import { Button } from '@/shared/ui';
import { TradeTemplatePicker } from './TradeTemplatePicker';

interface TradeTemplateDialogProps {
  projectId: string;
  country?: string | null;
  onClose: () => void;
}

export function TradeTemplateDialog({ projectId, country, onClose }: TradeTemplateDialogProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const qc = useQueryClient();
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/40 p-4" role="dialog" aria-modal="true">
      <div className="max-h-[85vh] w-full max-w-3xl overflow-auto rounded-xl bg-surface-elevated p-6">
        <h2 className="mb-4 text-lg font-semibold">
          {t('boq.tools.trade_title', { defaultValue: 'Start from a trade template' })}
        </h2>
        <TradeTemplatePicker
          projectId={projectId}
          country={country}
          onCreated={(boqId) => {
            qc.invalidateQueries({ queryKey: ['boqs'] });
            onClose();
            navigate(`/boq/${boqId}`);
          }}
        />
        <div className="mt-4 flex justify-end">
          <Button variant="secondary" type="button" onClick={onClose}>
            {t('common.cancel')}
          </Button>
        </div>
      </div>
    </div>
  );
}
