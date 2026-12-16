// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * "Read scale with AI": the last, paid scale layer, run only on a click for the
 * open page when the sheet's own text, dimensions and scale bar found nothing
 * confident. The answer is a suggestion with its source and confidence; the
 * user applies it with a second click (confirm-before-apply rule).
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { Sparkles } from 'lucide-react';
import { Button } from '@/shared/ui';
import { presetScale, type ScaleConfig } from '../../../modules/pdf-takeoff/data/scale-helpers';
import { takeoffApi, type ScaleChoice } from '../api';

type AiState =
  | { status: 'idle' | 'loading' | 'none' | 'no_provider' | 'cost_cap' | 'error' }
  | { status: 'found'; choice: ScaleChoice; cached: boolean };

export interface AiScaleReadProps {
  documentId: string;
  pageNumber: number;
  onApply: (scale: ScaleConfig) => void;
  /** Idle line; the banner says nothing confident was found, the toolbar strip invites a read. */
  idleHint?: string;
}

export function AiScaleRead({ documentId, pageNumber, onApply, idleHint }: AiScaleReadProps) {
  const { t } = useTranslation();
  const [state, setState] = useState<AiState>({ status: 'idle' });

  const run = async () => {
    setState({ status: 'loading' });
    try {
      const res = await takeoffApi.detectScale(documentId, { page: pageNumber, ai: true });
      const notes = res?.notes ?? [];
      if (notes.includes('no_ai_provider')) return setState({ status: 'no_provider' });
      if (notes.includes('cost_cap')) return setState({ status: 'cost_cap' });
      const choice = (res?.decision?.choices ?? []).find((c) => (c.kinds ?? []).includes('ai_vision'));
      setState(choice ? { status: 'found', choice, cached: !!res?.vision?.cached } : { status: 'none' });
    } catch {
      setState({ status: 'error' });
    }
  };

  const box = 'flex items-center justify-between gap-3 rounded-lg border border-purple-500/30 bg-purple-500/5 px-3 py-2 text-xs';

  if (state.status === 'found') {
    const { choice } = state;
    return (
      <div className={box} data-testid="ai-scale-found">
        <div className="min-w-0">
          <p className="flex items-center gap-1.5 font-medium text-content-primary">
            <Sparkles size={12} className="shrink-0 text-purple-500" />
            {t('takeoff.ai_scale_found', {
              defaultValue: 'AI reads the scale as {{label}} ({{confidence}}% sure)',
              label: choice.label,
              confidence: Math.round(choice.confidence * 100),
            })}
          </p>
          <p className="mt-0.5 truncate text-2xs text-content-tertiary" title={(choice.evidence ?? []).join(' · ')}>
            {t('takeoff.ai_scale_sources', {
              defaultValue: 'Sources: {{sources}}',
              sources: (choice.kinds ?? []).join(', '),
            })}
          </p>
        </div>
        <Button
          variant="secondary"
          size="sm"
          data-testid="ai-scale-use"
          onClick={() => {
            const sc = presetScale(choice.ratio);
            if (!sc.invalid && sc.pixelsPerUnit > 0) onApply(sc);
          }}
        >
          {t('takeoff.detect_scale_use', { defaultValue: 'Use this' })}
        </Button>
      </div>
    );
  }

  const message =
    state.status === 'no_provider'
      ? t('takeoff.ai_scale_no_provider', { defaultValue: 'No AI provider is set up.' })
      : state.status === 'cost_cap'
        ? t('takeoff.ai_scale_cost_cap', { defaultValue: 'The AI spending limit for today is reached.' })
        : state.status === 'none'
          ? t('takeoff.ai_scale_none', { defaultValue: 'AI could not read a scale on this page.' })
          : state.status === 'error'
            ? t('takeoff.ai_scale_error', { defaultValue: 'AI scale reading failed. Calibrate manually.' })
            : null;

  return (
    <div className={box} data-testid="ai-scale-read">
      <span className="min-w-0 text-content-secondary" data-testid="ai-scale-message">
        {message ?? idleHint ?? t('takeoff.ai_scale_hint', { defaultValue: 'No confident scale found on this page.' })}
        {state.status === 'no_provider' && (
          <>
            {' '}
            <Link to="/settings?tab=ai" className="font-medium text-oe-blue-text underline" data-testid="ai-scale-settings-link">
              {t('takeoff.ai_scale_open_settings', { defaultValue: 'Open AI settings' })}
            </Link>
          </>
        )}
      </span>
      {state.status !== 'no_provider' && (
        <Button
          variant="secondary"
          size="sm"
          onClick={run}
          disabled={state.status === 'loading'}
          data-testid="ai-scale-run"
        >
          <Sparkles size={12} className="mr-1" />
          {state.status === 'loading'
            ? t('takeoff.ai_scale_reading', { defaultValue: 'Reading...' })
            : t('takeoff.ai_scale_run', { defaultValue: 'Read scale with AI' })}
        </Button>
      )}
    </div>
  );
}

export default AiScaleRead;
