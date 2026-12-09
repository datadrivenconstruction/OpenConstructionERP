// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Header buttons that open the import wizard and the export dialog. Thin mount point for the takeoff page. */

import { lazy, Suspense, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Download, Upload } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { Button } from '@/shared/ui';

const ImportWizard = lazy(() => import('./ImportWizard').then((m) => ({ default: m.ImportWizard })));
const ExportDialog = lazy(() => import('./ExportDialog').then((m) => ({ default: m.ExportDialog })));

export interface TakeoffIoMenuProps {
  projectId: string | null | undefined;
  documents?: { id: string; filename: string }[];
  currentDocumentId?: string | null;
  /** Refresh whatever lists measurements after an import or undo. */
  onChanged?: () => void;
}

export function TakeoffIoMenu({ projectId, documents, currentDocumentId, onChanged }: TakeoffIoMenuProps) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [importing, setImporting] = useState(false);
  const [exporting, setExporting] = useState(false);
  if (!projectId) return null;
  return (
    <>
      <Button variant="secondary" icon={<Upload size={16} />} onClick={() => setImporting(true)} data-testid="takeoff-import-button">
        {t('takeoff.io.import', { defaultValue: 'Import' })}
      </Button>
      <Button variant="secondary" icon={<Download size={16} />} onClick={() => setExporting(true)} data-testid="takeoff-export-button">
        {t('takeoff.io.export', { defaultValue: 'Export' })}
      </Button>
      <Suspense fallback={null}>
        {importing && (
          <ImportWizard
            open
            onClose={() => setImporting(false)}
            projectId={projectId}
            documents={documents}
            onChanged={() => {
              void qc.invalidateQueries({ queryKey: ['takeoff'] });
              void qc.invalidateQueries({ queryKey: ['quantities'] });
              onChanged?.();
            }}
          />
        )}
        {exporting && (
          <ExportDialog open onClose={() => setExporting(false)} projectId={projectId} currentDocumentId={currentDocumentId} />
        )}
      </Suspense>
    </>
  );
}
