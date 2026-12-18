// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Scale suggestion card. Shows what the sheet says about its own scale, how many
 * independent readings back it, and lets the person confirm in one click. It
 * never applies anything by itself.
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, ChevronDown, Layers, Ruler, ScanLine, Sparkles, Table2, Type, X } from 'lucide-react';
import { presetScale, type ScaleConfig } from '../../../modules/pdf-takeoff/data/scale-helpers';
import { Button } from '@/shared/ui';
import type { ScaleChoice, SignalKind } from '../lib/scale/decide';
import type { SheetScaleAnalysis } from '../lib/scale/engine';
import type { Box } from '../lib/scale/regions';
import { scaleChoiceLabel } from '../lib/scale/label';

const KIND_META: Record<SignalKind, { Icon: typeof Type; key: string; def: string }> = {
  printed_note: { Icon: Type, key: 'takeoff.scale_sig_note', def: 'Printed note' },
  title_block: { Icon: Table2, key: 'takeoff.scale_sig_title', def: 'Title block' },
  dimension: { Icon: Ruler, key: 'takeoff.scale_sig_dim', def: 'Dimensions' },
  scale_bar: { Icon: ScanLine, key: 'takeoff.scale_sig_bar', def: 'Scale bar' },
};

export function confidenceLevel(c: number): 1 | 2 | 3 {
  return c >= 0.9 ? 3 : c >= 0.75 ? 2 : 1;
}

function ConfidenceMeter({ value }: { value: number }) {
  const { t } = useTranslation();
  const lvl = confidenceLevel(value);
  const label =
    lvl === 3
      ? t('takeoff.scale_conf_high', { defaultValue: 'High confidence' })
      : lvl === 2
        ? t('takeoff.scale_conf_mid', { defaultValue: 'Medium confidence' })
        : t('takeoff.scale_conf_low', { defaultValue: 'Low confidence' });
  return (
    <span className="inline-flex items-center gap-1.5 text-2xs text-content-tertiary" title={`${Math.round(value * 100)} %`}>
      <span className="inline-flex gap-0.5" role="img" aria-label={label}>
        {[1, 2, 3].map((i) => (
          <span
            key={i}
            className={`h-1.5 w-3.5 rounded-full ${i <= lvl ? (lvl === 3 ? 'bg-semantic-success' : lvl === 2 ? 'bg-semantic-warning' : 'bg-semantic-error') : 'bg-border'}`}
          />
        ))}
      </span>
      {label}
    </span>
  );
}

function KindChips({ kinds }: { kinds: SignalKind[] }) {
  const { t } = useTranslation();
  return (
    <span className="inline-flex flex-wrap gap-1">
      {kinds.map((k) => {
        const { Icon, key, def } = KIND_META[k];
        return (
          <span key={k} className="inline-flex items-center gap-1 rounded-full bg-surface-secondary px-2 py-0.5 text-2xs text-content-secondary">
            <Icon size={10} aria-hidden="true" />
            {t(key, { defaultValue: def })}
          </span>
        );
      })}
    </span>
  );
}

export interface ScaleSuggestionProps {
  analysis: SheetScaleAnalysis;
  /** User confirmed a ratio (the only way a scale gets applied). */
  onApply: (scale: ScaleConfig, choice: ScaleChoice) => void;
  onCheckDimension?: () => void;
  onCalibrateManually?: () => void;
  /** Hover / focus on a reading: outline where it was found. */
  onHighlight?: (box: Box | null) => void;
  /** Document or project unit system; imperial shows architectural notation. */
  measurementSystem?: 'metric' | 'imperial';
  className?: string;
}

function ChoiceLabel({ choice, system, big }: { choice: ScaleChoice; system: 'metric' | 'imperial'; big?: boolean }) {
  const l = scaleChoiceLabel(choice, system);
  return (
    <>
      {l.primary}
      {l.ratio && <span className={`${big ? 'ml-2' : 'ml-1'} text-2xs font-normal text-content-tertiary`}>{l.ratio}</span>}
    </>
  );
}

export function ScaleSuggestion({ analysis, onApply, onCheckDimension, onCalibrateManually, onHighlight, measurementSystem = 'metric', className }: ScaleSuggestionProps) {
  const { t } = useTranslation();
  const [dismissed, setDismissed] = useState(false);
  const [showOthers, setShowOthers] = useState(false);
  const d = analysis.decision;
  if (dismissed || d.decision === 'keep') return null;

  const regionBox = (id: string): Box | null => analysis.regions.find((r) => r.id === id)?.bbox ?? null;
  const choiceBox = (c: ScaleChoice): Box | null => {
    for (const r of c.regions) {
      const b = regionBox(r);
      if (b) return b;
    }
    const sig = analysis.signals.find((s) => s.bbox && Math.abs(s.ratio - c.ratio) / c.ratio <= 0.04);
    return sig?.bbox ?? null;
  };
  const apply = (c: ScaleChoice) => {
    const scale = presetScale(c.ratio);
    if (scale.invalid || scale.pixelsPerUnit <= 0) return;
    onApply(scale, c);
  };

  const top = d.choices[0];
  const askTitle: Record<string, string> = {
    multiple_views: t('takeoff.scale_ask_views', { defaultValue: 'This sheet shows several scales' }),
    conflict: t('takeoff.scale_ask_conflict', { defaultValue: 'The sheet disagrees with itself' }),
    not_to_scale: t('takeoff.scale_ask_nts', { defaultValue: 'Marked "not to scale"' }),
    low_confidence: t('takeoff.scale_ask_low', { defaultValue: 'A possible scale' }),
    conflict_with_manual: t('takeoff.scale_ask_manual', { defaultValue: 'Differs from your calibration' }),
  };

  return (
    <section
      className={`mx-0 mb-2 rounded-xl border border-border bg-surface-elevated shadow-sm ${className ?? ''}`}
      data-testid="scale-suggestion"
      data-decision={d.decision}
      data-reason={d.reason}
      aria-label={t('takeoff.scale_suggestion', { defaultValue: 'Scale suggestion' })}
    >
      <div className="flex items-start gap-3 px-4 py-3">
        <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-purple-500/10 text-purple-500">
          <Sparkles size={16} aria-hidden="true" />
        </span>

        <div className="min-w-0 flex-1">
          {d.decision === 'apply' && top ? (
            <>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <p className="text-xs font-medium text-content-secondary">
                  {t('takeoff.scale_suggestion', { defaultValue: 'Scale suggestion' })}
                </p>
                {d.agreeing.length >= 2 ? (
                  <span
                    className="inline-flex items-center gap-1 rounded-full bg-semantic-success-bg px-2 py-0.5 text-2xs font-medium text-semantic-success"
                    data-testid="scale-agree-badge"
                  >
                    <Check size={10} aria-hidden="true" />
                    {t('takeoff.scale_signals_agree', {
                      defaultValue: '{{n}} signals agree',
                      n: d.agreeing.length,
                    })}
                  </span>
                ) : (
                  <span className="rounded-full bg-surface-secondary px-2 py-0.5 text-2xs text-content-tertiary">
                    {t('takeoff.scale_one_signal', { defaultValue: '1 signal' })}
                  </span>
                )}
              </div>
              <p className="mt-0.5 text-2xl font-semibold tabular-nums tracking-tight text-content-primary" data-testid="scale-suggestion-ratio">
                <ChoiceLabel choice={top} system={measurementSystem} big />
              </p>
              <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1.5">
                <KindChips kinds={top.kinds} />
                <ConfidenceMeter value={top.confidence} />
              </div>
              {top.evidence[0] && (
                <p className="mt-1.5 truncate text-2xs text-content-tertiary" title={top.evidence.join(' / ')}>
                  {top.evidence[0]}
                </p>
              )}
            </>
          ) : (
            <>
              <p className="text-sm font-semibold text-content-primary" data-testid="scale-ask-title">
                {askTitle[d.reason] ?? t('takeoff.scale_ask_generic', { defaultValue: 'Pick the scale for this page' })}
              </p>
              <p className="mt-0.5 text-2xs text-content-tertiary">
                {d.reason === 'not_to_scale'
                  ? t('takeoff.scale_ask_nts_hint', {
                      defaultValue: 'Measuring needs a known length. Calibrate on a printed dimension.',
                    })
                  : t('takeoff.scale_ask_hint', { defaultValue: 'Nothing changes until you choose one.' })}
              </p>
              {d.choices.length > 0 && (
                <ul className="mt-2 space-y-1.5" role="list">
                  {d.choices.map((c) => (
                    <li key={`${c.ratio}-${c.regions.join()}`}>
                      <button
                        type="button"
                        onClick={() => apply(c)}
                        onMouseEnter={() => onHighlight?.(choiceBox(c))}
                        onMouseLeave={() => onHighlight?.(null)}
                        onFocus={() => onHighlight?.(choiceBox(c))}
                        onBlur={() => onHighlight?.(null)}
                        className="flex w-full flex-wrap items-center gap-x-3 gap-y-1.5 rounded-lg border border-border px-3 py-2 text-left transition-colors hover:border-oe-blue hover:bg-surface-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
                        data-testid="scale-choice"
                      >
                        <span className="min-w-16 shrink-0 text-base font-semibold tabular-nums text-content-primary"><ChoiceLabel choice={c} system={measurementSystem} /></span>
                        <span className="order-last flex min-w-0 basis-full flex-col gap-1 sm:order-none sm:basis-0 sm:flex-1">
                          <span className="flex flex-wrap items-center gap-2">
                            <KindChips kinds={c.kinds} />
                            {c.regions.length > 0 && (
                              <span className="inline-flex items-center gap-1 text-2xs text-content-tertiary">
                                <Layers size={10} aria-hidden="true" />
                                {t('takeoff.scale_view', { defaultValue: 'View {{id}}', id: c.regions[0]!.replace('v', '') })}
                              </span>
                            )}
                          </span>
                          {c.evidence[0] && <span className="truncate text-2xs text-content-tertiary">{c.evidence[0]}</span>}
                        </span>
                        <ConfidenceMeter value={c.confidence} />
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}

          {d.decision === 'apply' && d.choices.length > 1 && (
            <div className="mt-2">
              <button
                type="button"
                onClick={() => setShowOthers((v) => !v)}
                className="inline-flex items-center gap-1 rounded text-2xs text-content-tertiary hover:text-content-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
                aria-expanded={showOthers}
              >
                <ChevronDown size={12} className={showOthers ? 'rotate-180' : ''} aria-hidden="true" />
                {t('takeoff.scale_other_readings', { defaultValue: 'Other readings ({{n}})', n: d.choices.length - 1 })}
              </button>
              {showOthers && (
                <ul className="mt-1.5 space-y-1">
                  {d.choices.slice(1).map((c) => (
                    <li key={c.ratio} className="flex items-center gap-2 text-2xs text-content-secondary">
                      <button
                        type="button"
                        className="rounded border border-border px-2 py-0.5 font-medium tabular-nums hover:bg-surface-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
                        onClick={() => apply(c)}
                      >
                        {scaleChoiceLabel(c, measurementSystem).primary}
                        {scaleChoiceLabel(c, measurementSystem).ratio && (
                          <span className="ml-1 text-2xs font-normal text-content-tertiary">{scaleChoiceLabel(c, measurementSystem).ratio}</span>
                        )}
                      </button>
                      <KindChips kinds={c.kinds} />
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>

        <div className="flex shrink-0 flex-col items-end gap-1.5">
          <button
            type="button"
            onClick={() => setDismissed(true)}
            className="rounded p-1 text-content-tertiary hover:bg-surface-secondary hover:text-content-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
            aria-label={t('common.dismiss', { defaultValue: 'Dismiss' })}
            data-testid="scale-suggestion-dismiss"
          >
            <X size={14} aria-hidden="true" />
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-border-light px-4 py-2">
        {onCheckDimension && (
          <Button variant="ghost" size="sm" onClick={onCheckDimension} data-testid="scale-check-open">
            {t('takeoff.check_dim_title', { defaultValue: 'Check a dimension' })}
          </Button>
        )}
        {d.decision === 'ask' && onCalibrateManually && (
          <Button variant="secondary" size="sm" onClick={onCalibrateManually}>
            {t('takeoff.scale_calibrate_manually', { defaultValue: 'Calibrate manually' })}
          </Button>
        )}
        {d.decision === 'apply' && top && (
          <Button variant="primary" size="sm" onClick={() => apply(top)} data-testid="scale-suggestion-use">
            {t('takeoff.scale_use', { defaultValue: 'Use {{label}}', label: top.label })}
          </Button>
        )}
      </div>
    </section>
  );
}

export default ScaleSuggestion;
