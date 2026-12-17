// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Tier-1 drawing-scale auto-detect affordance (issue: PDF scale auto-detect).
 *
 * A small, self-contained widget that reads the explicit scale note an
 * architect already typed in the PDF's title block (via the AI-free
 * `GET /v1/takeoff/documents/{id}/detect-scale/` endpoint) and offers it as a
 * one-click "Use this" suggestion. It owns NO calibration state of its own:
 * on click it converts the detected `1:N` ratio into a metric-canonical
 * `ScaleConfig` using the shared scale helpers and hands it to the parent via
 * `onApply`, so the existing calibration/recalc path stays the single source of
 * truth (CLAUDE.md rule 7: augmented, human-confirmed - nothing auto-applies).
 *
 * Designed to be dropped in next to the viewer's scale controls. It is fully
 * decoupled from the two-click `CalibrationDialog`; mount it wherever a
 * document id + current page are in scope.
 */

import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Sparkles } from 'lucide-react';
import { presetScale, type ScaleConfig } from '../../../modules/pdf-takeoff/data/scale-helpers';
import { Button } from '@/shared/ui';
import { AiScaleRead } from './AiScaleRead';
import { takeoffApi, type ScaleDetectionCandidate, type ScaleDetectionResponse } from '../api';
import type { SheetScaleAnalysis } from '../lib/scale/engine';
import type { Box } from '../lib/scale/regions';
import { ScaleSuggestion } from './ScaleSuggestion';

export interface ScaleAutoDetectProps {
  /** The uploaded takeoff document id whose text layer should be scanned. */
  documentId: string;
  /** Current 1-based page. A candidate found on this page is preferred over
   *  the document-wide best, since a per-sheet title block can carry its own
   *  scale. Defaults to 1. */
  pageNumber?: number;
  /** Called with a metric-canonical `ScaleConfig` when the user clicks
   *  "Use this". The parent applies it through its existing calibration path
   *  (e.g. `setScale`), exactly as a manual calibration would. */
  onApply: (scale: ScaleConfig) => void;
  /** Client-side analysis of the sheet (notes per view, dimensions, scale bar).
   *  When given it replaces the server text-layer probe with the richer
   *  suggestion card; `null` means "still analysing" and paints nothing. */
  analysis?: SheetScaleAnalysis | null;
  onCheckDimension?: () => void;
  onCalibrateManually?: () => void;
  onHighlight?: (box: Box | null) => void;
  /** The AI read strip is open elsewhere (viewer toolbar): do not paint a second one. */
  hideAiRead?: boolean;
  measurementSystem?: 'metric' | 'imperial';
  /** Optional extra classes for the outer container so the host can position
   *  the widget within its toolbar/sidebar. */
  className?: string;
}

type DetectState =
  | { status: 'loading' }
  | { status: 'found'; candidate: ScaleDetectionCandidate }
  | { status: 'none' };

/**
 * Renders a compact scale-detection affordance for one document/page.
 *
 * Behaviour:
 *  - while the detect request is in flight: renders nothing (quiet, no strip
 *    reserved below the toolbar for a state that offers no action);
 *  - when a scale is found: "Detected scale: 1:100" + the matched evidence +
 *    a "Use this" button;
 *  - when nothing is found (or the request fails / the module is disabled):
 *    renders nothing, so the affordance never blocks the manual calibration
 *    the host already provides and never occupies space with an idle line.
 */
/** The scale to offer for one page: a candidate read on that page, else a
 *  decision choice printed on that page, else the document-wide best. */
export function candidateForPage(
  res: ScaleDetectionResponse,
  pageNumber: number,
): ScaleDetectionCandidate | null {
  const forPage = res.candidates.find((c) => c.page === pageNumber);
  if (forPage) return forPage;
  const choice = (res.decision?.choices ?? [])
    .filter((c) => (c.pages ?? []).includes(pageNumber) && c.ratio > 0)
    .sort((a, b) => b.confidence - a.confidence)[0];
  if (choice) {
    return {
      ratio: choice.ratio,
      label: choice.label,
      confidence: choice.confidence,
      page: pageNumber,
      evidence: choice.evidence?.[0] ?? '',
      source: 'decision',
      detail: {},
    };
  }
  return res.best ?? null;
}

/** Only what was read for this very page (a candidate or a decision choice), never the document-wide best. */
export function pageOnlyCandidate(
  res: ScaleDetectionResponse,
  pageNumber: number,
): ScaleDetectionCandidate | null {
  const c = candidateForPage(res, pageNumber);
  return c && c.page === pageNumber && c.ratio > 0 ? c : null;
}

export function ScaleAutoDetect({
  documentId,
  pageNumber = 1,
  onApply,
  className,
  analysis,
  onCheckDimension,
  onCalibrateManually,
  onHighlight,
  hideAiRead = false,
  measurementSystem,
}: ScaleAutoDetectProps) {
  const { t } = useTranslation();
  const [state, setState] = useState<DetectState>({ status: 'loading' });
  const clientMode = analysis !== undefined;
  const clientConfident = !!analysis && analysis.decision.decision === 'apply';
  // The server decision reads title blocks the client analysis may miss; ask it
  // when the sheet itself found nothing confident for the open page.
  const fallbackToServer = clientMode && !!analysis && !clientConfident;

  useEffect(() => {
    if (!fallbackToServer || !documentId) return;
    let cancelled = false;
    setState({ status: 'loading' });
    takeoffApi
      .detectScale(documentId)
      .then((res) => {
        if (cancelled) return;
        const candidate = res ? pageOnlyCandidate(res, pageNumber) : null;
        setState(candidate ? { status: 'found', candidate } : { status: 'none' });
      })
      .catch(() => {
        if (!cancelled) setState({ status: 'none' });
      });
    return () => {
      cancelled = true;
    };
  }, [documentId, pageNumber, fallbackToServer]);

  useEffect(() => {
    if (clientMode) return;
    if (!documentId) {
      setState({ status: 'none' });
      return;
    }
    let cancelled = false;
    setState({ status: 'loading' });
    void (async () => {
      try {
        const res = await takeoffApi.detectScale(documentId);
        if (cancelled) return;
        if (!res) {
          // Module disabled (null) -> treat as "nothing to suggest".
          setState({ status: 'none' });
          return;
        }
        // Prefer a candidate on the page being calibrated; otherwise the
        // document-wide best. `best` is null when the drawing carries no
        // explicit scale note (an honest empty result, not a guess).
        const candidate = candidateForPage(res, pageNumber);
        setState(candidate ? { status: 'found', candidate } : { status: 'none' });
      } catch {
        // Detection is a best-effort convenience; never surface an error.
        if (!cancelled) setState({ status: 'none' });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [documentId, pageNumber, clientMode]);

  // Loading and empty states offer no action, so they render nothing rather
  // than occupying a strip below the toolbar on every uncalibrated page
  // (issue #387). The `t` calls above for these copies are now unused here
  // but the translation keys stay registered for any other future surface.
  const serverFound =
    state.status === 'found' ? <FoundStrip candidate={state.candidate} onApply={onApply} className={className} /> : null;

  if (clientMode) {
    // Nothing confident from the sheet itself: offer the server's per-page read,
    // then the paid vision read as an explicit action for this page.
    const aiOffer =
      documentId && !clientConfident && !hideAiRead ? (
        <AiScaleRead
          documentId={documentId}
          pageNumber={pageNumber}
          onApply={onApply}
          idleHint={serverFound ? t('takeoff.ai_scale_toolbar_hint', { defaultValue: 'Read the scale on this page with AI' }) : undefined}
        />
      ) : null;
    if (!analysis) return aiOffer;
    return (
      <>
      <ScaleSuggestion
        analysis={analysis}
        onApply={(scale) => onApply(scale)}
        onCheckDimension={onCheckDimension}
        onCalibrateManually={onCalibrateManually}
        onHighlight={onHighlight}
        measurementSystem={measurementSystem}
        className={className}
      />
      {fallbackToServer && serverFound}
      {aiOffer}
      </>
    );
  }

  return serverFound;
}

function FoundStrip({
  candidate,
  onApply,
  className,
}: {
  candidate: ScaleDetectionCandidate;
  onApply: (scale: ScaleConfig) => void;
  className?: string;
}) {
  const { t } = useTranslation();
  const handleUse = () => {
    const scale = presetScale(candidate.ratio);
    // `presetScale` returns an explicitly invalid config for a non-positive
    // ratio; refuse to apply one so a bad detection can never poison the
    // viewer's measurements (it stays on the manual path instead).
    if (scale.invalid || scale.pixelsPerUnit <= 0) return;
    onApply(scale);
  };

  return (
    <div
      className={`flex items-center justify-between gap-3 rounded-lg border border-purple-500/30 bg-purple-500/5 px-3 py-2 ${className ?? ''}`}
      data-testid="scale-autodetect-found"
    >
      <div className="min-w-0">
        <p className="flex items-center gap-1.5 text-xs font-medium text-content-primary">
          <Sparkles size={12} className="shrink-0 text-purple-500" />
          {t('takeoff.detect_scale_found', {
            defaultValue: 'Detected scale: {{label}}',
            label: candidate.label,
          })}
        </p>
        {candidate.evidence && (
          <p
            className="mt-0.5 truncate text-2xs text-content-tertiary"
            title={candidate.evidence}
            data-testid="scale-autodetect-evidence"
          >
            {t('takeoff.detect_scale_evidence', {
              defaultValue: 'Found "{{evidence}}" on page {{page}}',
              evidence: candidate.evidence,
              page: candidate.page,
            })}
          </p>
        )}
      </div>
      <Button
        variant="secondary"
        size="sm"
        onClick={handleUse}
        data-testid="scale-autodetect-use"
      >
        {t('takeoff.detect_scale_use', { defaultValue: 'Use this' })}
      </Button>
    </div>
  );
}

export default ScaleAutoDetect;
