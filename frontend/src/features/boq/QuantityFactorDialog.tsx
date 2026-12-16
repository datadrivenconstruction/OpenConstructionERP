// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Sets a default quantity factor for a section or the whole bill. Lines with a
 * net quantity and no factor of their own are priced with it (net x factor).
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { parseFactorInput } from './grid/quantityFactor';

export interface QuantityFactorDialogProps {
  scope: 'section' | 'boq';
  /** Section name, shown in the heading for a section default. */
  label?: string;
  value: string | null;
  onApply: (value: string | null) => void;
  onClose: () => void;
}

export function QuantityFactorDialog({ scope, label, value, onApply, onClose }: QuantityFactorDialogProps) {
  const { t } = useTranslation();
  const [text, setText] = useState(value ?? '');
  const parsed = parseFactorInput(text);
  const invalid = parsed === undefined;
  const title =
    scope === 'boq'
      ? t('boq.qty_factor_boq_default', { defaultValue: 'Default quantity factor for the bill' })
      : t('boq.qty_factor_section_default', { defaultValue: 'Default quantity factor for the section' });
  const apply = () => {
    if (invalid) return;
    onApply(parsed ?? null);
  };
  return (
    <div className="fixed inset-0 z-modal flex items-center justify-center">
      <div className="absolute inset-0 bg-black/70 backdrop-blur-lg animate-fade-in" onClick={onClose} aria-hidden="true" />
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        data-testid="qty-factor-dialog"
        className="relative z-10 w-full max-w-sm mx-4 rounded-2xl border border-border-light bg-surface-elevated shadow-xl animate-scale-in"
      >
        <div className="px-6 pt-6 pb-4">
          <h2 className="oe-section-title">{title}</h2>
          {label && <p className="mt-0.5 text-xs font-medium text-content-primary truncate">{label}</p>}
          <p className="mt-1 text-xs text-content-secondary">
            {t('boq.qty_factor_default_hint', {
              defaultValue:
                'Lines with a net quantity and no factor of their own are priced with this factor. Leave empty to remove it.',
            })}
          </p>
          <label className="mt-4 block">
            <span className="text-xs font-medium text-content-secondary">
              {t('boq.quantity_factor', { defaultValue: 'Factor' })}
            </span>
            <input
              autoFocus
              type="text"
              inputMode="decimal"
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') apply();
                if (e.key === 'Escape') onClose();
              }}
              placeholder="1.05"
              aria-invalid={invalid}
              className="oe-input mt-1 w-full font-mono"
              aria-label={t('boq.quantity_factor', { defaultValue: 'Factor' })}
            />
          </label>
          {invalid && (
            <p className="mt-1 text-xs text-semantic-error">
              {t('boq.qty_factor_range', { defaultValue: 'Enter a factor above 0 and at most 10.' })}
            </p>
          )}
        </div>
        <div className="flex gap-3 px-6 pb-6">
          <button
            type="button"
            onClick={onClose}
            className="flex-1 rounded-lg px-4 py-2.5 text-sm font-medium bg-surface-primary text-content-primary border border-border hover:bg-surface-secondary transition-all"
          >
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </button>
          <button
            type="button"
            onClick={apply}
            disabled={invalid}
            className="flex-1 rounded-lg px-4 py-2.5 text-sm font-medium text-white bg-oe-blue hover:bg-oe-blue-hover disabled:opacity-50 transition-all"
          >
            {t('common.apply', { defaultValue: 'Apply' })}
          </button>
        </div>
      </div>
    </div>
  );
}
