// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * "Read scale with AI": the last, paid scale layer, run only on a click for the
 * open page when the sheet's own text, dimensions and scale bar found nothing
 * confident. The answer is a suggestion with its source and confidence; the
 * user applies it with a second click (confirm-before-apply rule).
 */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { Sparkles } from 'lucide-react';
import { Button } from '@/shared/ui';
import { fmtList } from '@/shared/lib/formatters';
import { presetScale, type ScaleConfig } from '../../../modules/pdf-takeoff/data/scale-helpers';
import { takeoffApi, type ScaleChoice } from '../api';

type AiState =
  | { status: 'idle' | 'loading' | 'none' | 'no_provider' | 'cost_cap' | 'error' | 'timeout' }
  | { status: 'found'; choice: ScaleChoice; cached: boolean; printed: ScaleChoice | null };

/** The vision call is the slow layer; past this the user gets an answer, not a spinner. */
export const AI_SCALE_TIMEOUT_MS = 45_000;
const PRINTED_KINDS = ['printed_note', 'title_block'];

/** The AI choice plus the printed one it contradicts, if the sheet carries one with another ratio. */
export function pickAiScale(choices: ScaleChoice[]): { ai: ScaleChoice | null; printed: ScaleChoice | null } {
  const ai = choices.find((c) => (c.kinds ?? []).includes('ai_vision')) ?? null;
  const printed = choices.find((c) => (c.kinds ?? []).some((k) => PRINTED_KINDS.includes(k))) ?? null;
  // The server skips the paid read when the page prints its scale: that printed scale is the answer.
  if (!ai) return { ai: printed ?? choices.find((c) => c.ratio > 0) ?? null, printed: null };
  if (!printed || printed === ai || printed.ratio === ai.ratio) return { ai, printed: null };
  return { ai, printed };
}

export interface AiScaleReadProps {
  documentId: string;
  pageNumber: number;
  onApply: (scale: ScaleConfig) => void;
  /** Idle line; the banner says nothing confident was found, the toolbar strip invites a read. */
  idleHint?: string;
  /** Start the read on mount (the toolbar button is the explicit click). */
  autoStart?: boolean;
}

export function AiScaleRead({ documentId, pageNumber, onApply, idleHint, autoStart = false }: AiScaleReadProps) {
  const { t } = useTranslation();
  const [state, setState] = useState<AiState>({ status: 'idle' });
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    setState({ status: 'idle' });
  }, [documentId, pageNumber]);

  useEffect(() => {
    if (state.status !== 'loading') return;
    setElapsed(0);
    const started = Date.now();
    const id = setInterval(() => setElapsed(Math.round((Date.now() - started) / 1000)), 1000);
    return () => clearInterval(id);
  }, [state.status]);

  const run = async () => {
    setState({ status: 'loading' });
    let timer: ReturnType<typeof setTimeout> | undefined;
    const timeout = new Promise<'timeout'>((resolve) => {
      timer = setTimeout(() => resolve('timeout'), AI_SCALE_TIMEOUT_MS);
    });
    try {
      const res = await Promise.race([takeoffApi.detectScale(documentId, { page: pageNumber, ai: true }), timeout]);
      if (res === 'timeout') return setState({ status: 'timeout' });
      const notes = res?.notes ?? [];
      if (notes.includes('no_ai_provider')) return setState({ status: 'no_provider' });
      if (notes.includes('cost_cap')) return setState({ status: 'cost_cap' });
      const { ai, printed } = pickAiScale(res?.decision?.choices ?? []);
      setState(ai ? { status: 'found', choice: ai, cached: !!res?.vision?.cached, printed } : { status: 'none' });
    } catch {
      setState({ status: 'error' });
    } finally {
      clearTimeout(timer);
    }
  };

  useEffect(() => {
    if (autoStart) void run();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoStart, documentId, pageNumber]);

  const applyRatio = (ratio: number) => {
    const sc = presetScale(ratio);
    if (!sc.invalid && sc.pixelsPerUnit > 0) onApply(sc);
  };

  const box = 'flex items-center justify-between gap-3 rounded-lg border border-purple-500/30 bg-purple-500/5 px-3 py-2 text-xs';

  if (state.status === 'found' && state.printed) {
    const { choice, printed } = state;
    return (
      <div className={`${box} flex-col items-stretch`} data-testid="ai-scale-conflict">
        <p className="font-medium text-content-primary">
          {t('takeoff.ai_scale_conflict', {
            defaultValue: 'The sheet prints {{printed}}; AI reads {{ai}}. The printed scale is preferred.',
            printed: printed.label,
            ai: choice.label,
          })}
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="primary" size="sm" data-testid="ai-scale-use-printed" onClick={() => applyRatio(printed.ratio)}>
            {t('takeoff.ai_scale_use_printed', { defaultValue: 'Use printed {{label}}', label: printed.label })}
          </Button>
          <Button variant="secondary" size="sm" data-testid="ai-scale-use" onClick={() => applyRatio(choice.ratio)}>
            {t('takeoff.ai_scale_use_ai', { defaultValue: 'Use AI {{label}}', label: choice.label })}
          </Button>
          <span className="min-w-0 truncate text-2xs text-content-tertiary" title={[...(printed.evidence ?? []), ...(choice.evidence ?? [])].join(' · ')}>
            {t('takeoff.ai_scale_sources', { defaultValue: 'Sources: {{sources}}', sources: fmtList([...(printed.kinds ?? []), ...(choice.kinds ?? [])]) })}
          </span>
        </div>
      </div>
    );
  }

  if (state.status === 'found') {
    const { choice } = state;
    return (
      <div className={box} data-testid="ai-scale-found">
        <div className="min-w-0">
          <p className="flex items-center gap-1.5 font-medium text-content-primary">
            <Sparkles size={12} className="shrink-0 text-purple-500" />
            {(choice.kinds ?? []).includes('ai_vision')
              ? t('takeoff.ai_scale_found', {
                  defaultValue: 'AI reads the scale as {{label}} ({{confidence}}% sure)',
                  label: choice.label,
                  confidence: Math.round(choice.confidence * 100),
                })
              : t('takeoff.ai_scale_printed_found', {
                  defaultValue: 'The sheet prints the scale {{label}}',
                  label: choice.label,
                })}
          </p>
          <p className="mt-0.5 truncate text-2xs text-content-tertiary" title={(choice.evidence ?? []).join(' · ')}>
            {t('takeoff.ai_scale_sources', {
              defaultValue: 'Sources: {{sources}}',
              sources: fmtList(choice.kinds ?? []),
            })}
          </p>
        </div>
        <Button
          variant="secondary"
          size="sm"
          data-testid="ai-scale-use"
          onClick={() => applyRatio(choice.ratio)}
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
        : state.status === 'none' || state.status === 'timeout'
          ? t('takeoff.ai_scale_none_calibrate', { defaultValue: 'No scale found on this page. Set it with Calibrate.' })
          : state.status === 'error'
            ? t('takeoff.ai_scale_error', { defaultValue: 'AI scale reading failed. Calibrate manually.' })
            : state.status === 'loading'
              ? t('takeoff.ai_scale_progress', { defaultValue: 'AI is reading the page... {{seconds}} s', seconds: elapsed })
              : null;

  return (
    <div className={box} data-testid="ai-scale-read">
      <span className="min-w-0 text-content-secondary" data-testid="ai-scale-message" role="status" aria-live="polite">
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
