// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * "Check a dimension": the user picked two points on a dimension whose real
 * length is printed on the sheet. They type that length; the dialog shows how far
 * the current scale is off, live, and offers a one-click correction. Nothing is
 * changed until they press the button.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { CheckCircle2, AlertTriangle, XCircle, Ruler } from 'lucide-react';
import {
  type CalibrationUnit,
  deriveScale,
  fromMeters,
  toMeters,
  type ScaleConfig,
} from '../../../modules/pdf-takeoff/data/scale-helpers';
import { WideModal } from '@/shared/ui/WideModal';
import { Button } from '@/shared/ui';
import { checkDimension, parseExpectedLength, type CheckVerdict } from '../lib/scale/verify';
import { formatFixedDigits } from '../lib/measurement-format';

export interface ScaleCheckDialogProps {
  /** Distance between the two picked points, viewer units. */
  pixelDistance: number;
  /** Current calibration, px per metre. */
  pixelsPerMeter: number;
  onApplyCorrection: (scale: ScaleConfig) => void;
  onClose: () => void;
}

const UNITS: CalibrationUnit[] = ['m', 'mm', 'ft', 'in'];
const RANGE_PCT = 5;

const VERDICT_STYLE: Record<CheckVerdict, { cls: string; Icon: typeof CheckCircle2 }> = {
  match: { cls: 'border-semantic-success/30 bg-semantic-success-bg text-semantic-success', Icon: CheckCircle2 },
  close: { cls: 'border-semantic-warning/30 bg-semantic-warning-bg text-semantic-warning', Icon: AlertTriangle },
  off: { cls: 'border-semantic-error/30 bg-semantic-error-bg text-semantic-error', Icon: XCircle },
};

export function ScaleCheckDialog({ pixelDistance, pixelsPerMeter, onApplyCorrection, onClose }: ScaleCheckDialogProps) {
  const { t } = useTranslation();
  const [text, setText] = useState('');
  const [unit, setUnit] = useState<CalibrationUnit>('m');
  const inputRef = useRef<HTMLInputElement>(null);
  useEffect(() => inputRef.current?.focus(), []);

  const atCurrent = pixelsPerMeter > 0 ? pixelDistance / pixelsPerMeter : 0;

  const result = useMemo(() => {
    // A typed unit ("3600 mm", 12'-6") wins over the selector; a bare number uses it.
    const typed = parseExpectedLength(text, 'm');
    const bare = /^\d+(?:[.,]\d+)?$/.test(text.trim());
    const meters = bare ? toMeters(Number(text.replace(',', '.')), unit) : typed;
    if (!meters || !(meters > 0)) return null;
    return checkDimension(pixelDistance, pixelsPerMeter, meters);
  }, [text, unit, pixelDistance, pixelsPerMeter]);

  const sign = result && result.errorPct > 0 ? '+' : '';
  const style = result ? VERDICT_STYLE[result.verdict] : null;
  const verdictLabel = result
    ? result.verdict === 'match'
      ? t('takeoff.check_dim_match', { defaultValue: 'Scale matches' })
      : result.verdict === 'close'
        ? t('takeoff.check_dim_close', { defaultValue: 'Slightly off' })
        : t('takeoff.check_dim_off', { defaultValue: 'Scale is off' })
    : '';
  // Marker position on a +/-5% track, clamped so a big error pins to the edge.
  const markerPct = result ? 50 + Math.max(-1, Math.min(1, result.errorPct / RANGE_PCT)) * 50 : 50;

  const apply = () => {
    if (!result || result.verdict === 'match') return;
    onApplyCorrection(deriveScale(pixelDistance, pixelDistance / result.correctedPixelsPerUnit));
  };

  return (
    <WideModal
      open
      onClose={onClose}
      size="sm"
      title={t('takeoff.check_dim_title', { defaultValue: 'Check a dimension' })}
      subtitle={
        <span className="inline-flex items-center gap-1.5">
          <Ruler size={12} className="text-purple-500" />
          {t('takeoff.check_dim_sub', {
            defaultValue: 'Enter the length printed on the sheet for the two points you picked.',
          })}
        </span>
      }
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            {t('common.close', { defaultValue: 'Close' })}
          </Button>
          <Button
            variant="primary"
            onClick={apply}
            disabled={!result || result.verdict === 'match'}
            data-testid="scale-check-apply"
          >
            {t('takeoff.check_dim_apply', { defaultValue: 'Correct the scale' })}
          </Button>
        </>
      }
    >
      <div data-testid="scale-check-dialog" className="space-y-4">
        <div className="flex items-baseline justify-between rounded-lg bg-surface-secondary px-3 py-2">
          <span className="text-xs text-content-secondary">
            {t('takeoff.check_dim_current', { defaultValue: 'At the current scale the span measures' })}
          </span>
          <span className="text-sm font-semibold tabular-nums text-content-primary" data-testid="scale-check-measured">
            {atCurrent > 0 ? `${formatFixedDigits(fromMeters(atCurrent, unit), unit === 'mm' ? 0 : 3)} ${unit}` : '-'}
          </span>
        </div>

        <div className="grid grid-cols-[1fr_auto] gap-2">
          <input
            ref={inputRef}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') apply();
            }}
            inputMode="decimal"
            className="oe-input"
            placeholder={t('takeoff.check_dim_placeholder', { defaultValue: 'Printed length, e.g. 3600' })}
            aria-label={t('takeoff.check_dim_length', { defaultValue: 'Printed length' })}
            data-testid="scale-check-input"
          />
          <select
            value={unit}
            onChange={(e) => setUnit(e.target.value as CalibrationUnit)}
            className="oe-select"
            aria-label={t('takeoff_viewer.calibrate_unit', { defaultValue: 'Unit' })}
          >
            {UNITS.map((u) => (
              <option key={u} value={u}>
                {u}
              </option>
            ))}
          </select>
        </div>

        <div role="status" aria-live="polite" data-testid="scale-check-result" className="min-h-[88px]">
          {result && style ? (
            <div className={`rounded-lg border px-3 py-2.5 ${style.cls}`}>
              <div className="flex items-center gap-2">
                <style.Icon size={16} aria-hidden="true" />
                <span className="text-sm font-semibold">{verdictLabel}</span>
                <span className="ml-auto text-lg font-semibold tabular-nums" data-testid="scale-check-error">
                  {sign}
                  {formatFixedDigits(result.errorPct, 2)} %
                </span>
              </div>
              <div className="relative mt-3 h-1.5 rounded-full bg-current/15" aria-hidden="true">
                <span className="absolute left-1/2 top-[-3px] h-3 w-px bg-current/40" />
                <span
                  className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-surface-elevated bg-current motion-safe:transition-[left] motion-safe:duration-150"
                  style={{ left: `${markerPct}%` }}
                />
              </div>
              {result.verdict !== 'match' && (
                <p className="mt-2 text-2xs">
                  {t('takeoff.check_dim_factor', {
                    defaultValue: 'Correcting changes every measurement on this page by {{pct}} %.',
                    pct: formatFixedDigits((result.factor - 1) * 100, 2),
                  })}
                </p>
              )}
            </div>
          ) : (
            <p className="px-1 text-2xs text-content-tertiary">
              {t('takeoff.check_dim_hint', {
                defaultValue: 'Under 0.5 % is a match. You can type a unit too: 3600 mm, 12\'-6".',
              })}
            </p>
          )}
        </div>
      </div>
    </WideModal>
  );
}

export default ScaleCheckDialog;
