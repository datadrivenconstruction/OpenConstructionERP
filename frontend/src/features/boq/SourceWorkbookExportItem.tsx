import { useQuery } from '@tanstack/react-query';
import { FileSpreadsheet } from 'lucide-react';
import { apiGet } from '@/shared/lib/api';

/**
 * The "Client workbook, priced" export entry. It only has something to fill when the bill was
 * imported from an Excel workbook, so otherwise it shows disabled with the reason instead of
 * leading to a not-found error.
 */
export function SourceWorkbookExportItem({ t, boqId, onExport }: { t: (key: string, options?: Record<string, string | number>) => string; boqId: string; onExport: () => void }) {
  const { data } = useQuery({
    queryKey: ['boq', boqId, 'source-workbook-available'],
    queryFn: () => apiGet<{ available: boolean }>(`/v1/boq/boqs/${boqId}/export/source-workbook/available/`),
    staleTime: 60_000,
  });
  const available = data?.available === true;
  const reason = t('boq.export_source_xlsx_unavailable', {
    defaultValue: 'Only for a bill imported from an Excel workbook.',
  });
  return (
    <button
      role="menuitem"
      onClick={available ? onExport : undefined}
      disabled={!available}
      aria-disabled={!available}
      title={available ? undefined : reason}
      data-testid="boq-export-source-xlsx"
      className="flex w-full items-start gap-2 px-3 py-2.5 text-left text-sm text-content-primary hover:bg-surface-secondary transition-colors disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:bg-transparent"
    >
      <FileSpreadsheet size={16} className="mt-0.5 shrink-0 text-content-tertiary" />
      <span className="min-w-0">
        {t('boq.export_format_source_xlsx', { defaultValue: 'Client workbook, priced (.xlsx)' })}
        {!available && data !== undefined && <span className="block text-xs text-content-tertiary">{reason}</span>}
      </span>
    </button>
  );
}
