// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/shared/ui';
import { WideModal } from '@/shared/ui/WideModal';
import { InvoiceCategorySelect, InvoiceDocuments } from '@/features/finance/InvoiceClassification';

export interface PoInvoiceDetails {
  category: string | null;
  document_ids: string[];
}

/** Record the supplier's invoice against a purchase order: what it bills for and its scanned copy. */
export function PoInvoiceDialog({
  open,
  projectId,
  poNumber,
  busy,
  onClose,
  onConfirm,
}: {
  open: boolean;
  projectId: string;
  poNumber: string;
  busy: boolean;
  onClose: () => void;
  onConfirm: (details: PoInvoiceDetails) => void;
}) {
  const { t } = useTranslation();
  const [category, setCategory] = useState('');
  const [documentIds, setDocumentIds] = useState<string[]>([]);
  return (
    <WideModal
      open={open}
      onClose={onClose}
      busy={busy}
      size="md"
      testId="po-invoice-dialog"
      title={t('procurement.invoice_dialog_title', { defaultValue: 'Record invoice for {{po}}', po: poNumber })}
      footer={
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button
            variant="primary"
            disabled={busy}
            onClick={() => onConfirm({ category: category || null, document_ids: documentIds })}
          >
            {t('procurement.invoice_dialog_confirm', { defaultValue: 'Create invoice' })}
          </Button>
        </div>
      }
    >
      <div className="space-y-4">
        <div>
          <label className="mb-1 block text-xs font-medium text-content-secondary">
            {t('finance.category.label', { defaultValue: 'Category' })}
          </label>
          <InvoiceCategorySelect value={category} onChange={setCategory} />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-content-secondary">
            {t('finance.documents.label', { defaultValue: 'Invoice document' })}
          </label>
          <InvoiceDocuments projectId={projectId} value={documentIds} onChange={setDocumentIds} />
        </div>
      </div>
    </WideModal>
  );
}
