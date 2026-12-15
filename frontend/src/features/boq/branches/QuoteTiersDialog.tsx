// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * QuoteTiersDialog - export low, mid and high quote variants of one bill side
 * by side. Each tier is one estimate of the branch tree priced at that material
 * grade; at least two are needed. The server splits the cost per tier into main
 * and auxiliary material, labour, equipment, subcontract and site costs.
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FileSpreadsheet, FileText, Loader2, X } from 'lucide-react';
import { Button } from '@/shared/ui';
import { defaultDocumentLocale } from '@/shared/lib/documentExport';
import { useToastStore } from '@/stores/useToastStore';
import { branchApi, type BranchNode } from './branchApi';

const TIERS = ['low', 'mid', 'high'] as const;
type Tier = (typeof TIERS)[number];

const EXPORT_LOCALES: readonly string[] = [
  'ar', 'bg', 'bn', 'cs', 'da', 'de', 'el', 'en', 'es', 'et', 'fa', 'fi', 'fil', 'fr', 'he', 'hi', 'hr', 'hu', 'id',
  'it', 'ja', 'kk', 'ko', 'ky', 'nl', 'no', 'pl', 'pt', 'ro', 'ru', 'sv', 'th', 'tr', 'uk', 'ur', 'uz', 'vi', 'zh',
];

export interface QuoteTiersDialogProps {
  nodes: BranchNode[];
  currentBoqId: string;
  isOpen: boolean;
  onClose: () => void;
}

export function QuoteTiersDialog({ nodes, currentBoqId, isOpen, onClose }: QuoteTiersDialogProps) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const [pick, setPick] = useState<Record<Tier, string>>({ low: '', mid: currentBoqId, high: '' });
  const [view, setView] = useState<'summary' | 'positions'>('summary');
  const [busy, setBusy] = useState(false);

  if (!isOpen) return null;

  const chosen = TIERS.filter((k) => pick[k]);
  const ready = chosen.length >= 2 && new Set(chosen.map((k) => pick[k])).size === chosen.length;

  const download = async (format: 'xlsx' | 'pdf') => {
    if (!ready) return;
    setBusy(true);
    try {
      const tiers = Object.fromEntries(chosen.map((k) => [k, pick[k]]));
      await branchApi.exportQuoteTiers(currentBoqId, tiers, format, view, defaultDocumentLocale(EXPORT_LOCALES));
    } catch (err) {
      addToast({
        type: 'error',
        title: t('boq.branch.export_failed', { defaultValue: 'Export failed' }),
        message: err instanceof Error ? err.message : '',
      });
    } finally {
      setBusy(false);
    }
  };

  const tierLabel = (k: Tier) =>
    k === 'low'
      ? t('boq.branch.tier_low', { defaultValue: 'Low' })
      : k === 'mid'
        ? t('boq.branch.tier_mid', { defaultValue: 'Mid' })
        : t('boq.branch.tier_high', { defaultValue: 'High' });

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40" role="dialog" aria-modal="true">
      <div className="w-full max-w-md rounded-xl bg-surface-primary p-5 shadow-xl">
        <div className="mb-3 flex items-start justify-between gap-2">
          <h2 className="text-base font-semibold">
            {t('boq.branch.quote_tiers_title', { defaultValue: 'Quote tiers' })}
          </h2>
          <button type="button" onClick={onClose} aria-label={t('common.close', { defaultValue: 'Close' })}>
            <X size={16} />
          </button>
        </div>
        <p className="mb-3 text-xs text-content-secondary">
          {t('boq.branch.quote_tiers_hint', {
            defaultValue: 'Pick the estimate priced at each material grade. At least two are needed.',
          })}
        </p>
        <div className="space-y-2">
          {TIERS.map((k) => (
            <label key={k} className="block">
              <span className="mb-1 block text-2xs font-medium text-content-secondary">{tierLabel(k)}</span>
              <select
                value={pick[k]}
                onChange={(e) => setPick({ ...pick, [k]: e.target.value })}
                className="oe-select w-full"
                data-testid={`quote-tier-${k}`}
              >
                <option value="">{t('boq.branch.pick', { defaultValue: '- Select -' })}</option>
                {nodes.map((n) => (
                  <option key={n.boq_id} value={n.boq_id}>
                    {n.name}
                  </option>
                ))}
              </select>
            </label>
          ))}
          <label className="block">
            <span className="mb-1 block text-2xs font-medium text-content-secondary">
              {t('boq.branch.tier_view', { defaultValue: 'Detail' })}
            </span>
            <select
              value={view}
              onChange={(e) => setView(e.target.value as 'summary' | 'positions')}
              className="oe-select w-full"
            >
              <option value="summary">{t('boq.branch.tier_view_summary', { defaultValue: 'Cost split summary' })}</option>
              <option value="positions">{t('boq.branch.tier_view_positions', { defaultValue: 'By position' })}</option>
            </select>
          </label>
        </div>
        <div className="mt-4 flex justify-end gap-2">
          <Button size="sm" variant="secondary" disabled={!ready || busy} onClick={() => download('xlsx')} data-testid="quote-tiers-xlsx">
            {busy ? <Loader2 size={14} className="mr-1 animate-spin" /> : <FileSpreadsheet size={14} className="mr-1" />}
            XLSX
          </Button>
          <Button size="sm" variant="secondary" disabled={!ready || busy} onClick={() => download('pdf')} data-testid="quote-tiers-pdf">
            <FileText size={14} className="mr-1" />
            PDF
          </Button>
        </div>
      </div>
    </div>
  );
}
