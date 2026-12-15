// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Per-position switch between a unit price (a quote, one figure) and a resource
 * build-up (labour, equipment and material rows). Switching to a unit price asks for
 * the quoted rate; the build-up stays parked on the position and comes back on the
 * way back.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { Button } from '@/shared/ui';
import { estimateToolsApi, type PricingMode, type PricingModeResult } from './estimateToolsApi';

interface PricingModeSwitchProps {
  positionId: string;
  mode: PricingMode | null;
  unitRate: string;
  /** False when no resource row prices the line; the build-up choice is then disabled. */
  hasResources: boolean;
  onChanged?: (result: PricingModeResult) => void;
}

export function PricingModeSwitch({ positionId, mode, unitRate, hasResources, onChanged }: PricingModeSwitchProps) {
  const { t } = useTranslation();
  const [rate, setRate] = useState(unitRate);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  const effective: PricingMode = mode ?? (hasResources ? 'resource_buildup' : 'unit_price');

  const choose = async (next: PricingMode) => {
    if (busy || next === effective) return;
    setBusy(true);
    setFailed(false);
    try {
      const result = await estimateToolsApi.setPricingMode(
        positionId,
        next === 'unit_price' ? { mode: next, unit_rate: rate } : { mode: next },
      );
      onChanged?.(result);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-2" data-testid="pricing-mode-switch">
      <div role="radiogroup" aria-label={t('boq.tools.pricing_mode', { defaultValue: 'Pricing' })} className="flex gap-1">
        <Button
          type="button"
          size="sm"
          role="radio"
          aria-checked={effective === 'unit_price'}
          variant={effective === 'unit_price' ? 'primary' : 'ghost'}
          disabled={busy}
          onClick={() => choose('unit_price')}
        >
          {t('boq.tools.pricing_unit_price', { defaultValue: 'Unit price' })}
        </Button>
        <Button
          type="button"
          size="sm"
          role="radio"
          aria-checked={effective === 'resource_buildup'}
          variant={effective === 'resource_buildup' ? 'primary' : 'ghost'}
          disabled={busy || !hasResources}
          title={
            hasResources
              ? undefined
              : t('boq.tools.pricing_need_resources', { defaultValue: 'Add resource rows to build up this price' })
          }
          onClick={() => choose('resource_buildup')}
        >
          {t('boq.tools.pricing_resource_buildup', { defaultValue: 'Resource build-up' })}
        </Button>
      </div>
      {effective === 'unit_price' && (
        <label className="flex items-center gap-2 text-sm">
          <span>{t('boq.tools.pricing_quoted_rate', { defaultValue: 'Quoted unit price' })}</span>
          <input
            className="oe-input w-28"
            inputMode="decimal"
            value={rate}
            data-testid="pricing-mode-rate"
            onChange={(e) => setRate(e.target.value)}
          />
        </label>
      )}
      {failed && (
        <p role="alert" className="text-sm text-semantic-error">
          {t('boq.tools.pricing_failed', { defaultValue: 'The pricing mode could not be changed' })}
        </p>
      )}
    </div>
  );
}
