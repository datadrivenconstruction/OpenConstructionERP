// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Bulk review of a symbol search: one example was picked, every occurrence
 * comes back as a candidate, grouped by how sure the matcher is. The sheet
 * shows the same candidates (numbered when kept, dashed when dropped), so the
 * estimator can scan the drawing, flip a tier in one click, step through
 * borderline ones with the keyboard and add the whole count in one action.
 */

import { useCallback, useEffect, useMemo, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { Check, FlipHorizontal2, Maximize2, RotateCw, X } from 'lucide-react';
import { Button } from '@/shared/ui/Button';
import {
  TIERS,
  displayOrder,
  moveFocus,
  setTier,
  tierCounts,
  toggleHit,
  worstIncludedConfidence,
  type SymbolReview,
  type SymbolTier,
} from '../lib/symbol-review';

export interface SymbolReviewPanelProps {
  review: SymbolReview;
  onChange: (next: SymbolReview) => void;
  onApply: () => void;
  onCancel: () => void;
  busy?: boolean;
}

const TIER_DOT: Record<SymbolTier, string> = {
  exact: 'bg-semantic-success',
  probable: 'bg-semantic-warning',
  review: 'bg-content-tertiary',
};

export function SymbolReviewPanel({ review, onChange, onApply, onCancel, busy }: SymbolReviewPanelProps) {
  const { t } = useTranslation();
  const rootRef = useRef<HTMLDivElement>(null);
  const counts = tierCounts(review);
  const kept = review.included.size;
  const worst = worstIncludedConfidence(review);
  const order = useMemo(() => displayOrder(review.hits), [review.hits]);

  const tierLabel = useCallback(
    (tier: SymbolTier) =>
      tier === 'exact'
        ? t('takeoff_viewer.symbols.tier_exact', { defaultValue: 'Exact matches' })
        : tier === 'probable'
          ? t('takeoff_viewer.symbols.tier_probable', { defaultValue: 'Probable' })
          : t('takeoff_viewer.symbols.tier_review', { defaultValue: 'Needs a look' }),
    [t],
  );

  useEffect(() => {
    rootRef.current?.focus();
  }, []);

  useEffect(() => {
    if (review.focus == null) return;
    rootRef.current?.querySelector<HTMLElement>(`[data-hit="${review.focus}"]`)?.scrollIntoView?.({ block: 'nearest' });
  }, [review.focus]);

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.target instanceof HTMLButtonElement && (e.key === 'Enter' || e.key === ' ')) return;
    if (e.key === 'ArrowDown' || e.key === 'j') {
      e.preventDefault();
      onChange(moveFocus(review, 1));
    } else if (e.key === 'ArrowUp' || e.key === 'k') {
      e.preventDefault();
      onChange(moveFocus(review, -1));
    } else if (e.key === ' ' && review.focus != null) {
      e.preventDefault();
      onChange(toggleHit(review, review.focus));
    } else if (e.key === 'Enter' && kept > 0 && !busy) {
      e.preventDefault();
      onApply();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      onCancel();
    }
  };

  return (
    <div
      ref={rootRef}
      tabIndex={-1}
      role="dialog"
      aria-label={t('takeoff_viewer.symbols.title', { defaultValue: 'Review matching symbols' })}
      data-testid="symbol-review"
      onKeyDown={onKeyDown}
      className="fixed bottom-2 end-2 start-2 z-30 flex max-h-[58vh] flex-col sm:bottom-4 sm:end-4 sm:start-auto sm:top-20 sm:max-h-none sm:w-[22rem] overflow-hidden rounded-xl border border-border bg-surface-primary shadow-xl outline-none"
    >
      <header className="flex items-start justify-between gap-3 border-b border-border/70 px-4 pb-3 pt-4">
        <div className="min-w-0">
          <p className="oe-overline">{t('takeoff_viewer.symbols.overline', { defaultValue: 'Count by example' })}</p>
          <p className="mt-1 flex items-baseline gap-2" aria-live="polite">
            <span className="text-3xl font-semibold tabular-nums text-content-primary" data-testid="symbol-review-count">
              {kept}
            </span>
            <span className="text-sm text-content-secondary">
              {t('takeoff_viewer.symbols.of_found', { defaultValue: 'of {{n}} found', n: review.hits.length })}
            </span>
          </p>
          {worst != null && (
            <p className="mt-0.5 text-xs text-content-tertiary">
              {t('takeoff_viewer.symbols.weakest', {
                defaultValue: 'Weakest kept match: {{pct}}%',
                pct: Math.round(worst * 100),
              })}
            </p>
          )}
        </div>
        <button
          type="button"
          onClick={onCancel}
          aria-label={t('common.close', { defaultValue: 'Close' })}
          className="-me-1 -mt-1 rounded-md p-1.5 text-content-tertiary transition-colors hover:bg-surface-secondary hover:text-content-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
        >
          <X size={16} />
        </button>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto px-2 py-2">
        {TIERS.map((tier) => {
          const c = counts[tier];
          if (c.total === 0) return null;
          const all = c.included === c.total;
          return (
            <section key={tier} className="mb-2" aria-label={tierLabel(tier)}>
              <div className="flex items-center justify-between px-2 py-1.5">
                <span className="flex items-center gap-2 text-xs font-semibold text-content-secondary">
                  <span className={clsx('h-2 w-2 rounded-full', TIER_DOT[tier])} aria-hidden />
                  {tierLabel(tier)}
                  <span className="font-normal tabular-nums text-content-tertiary">
                    {c.included}/{c.total}
                  </span>
                </span>
                <button
                  type="button"
                  onClick={() => onChange(setTier(review, tier, !all))}
                  className="rounded px-1.5 py-0.5 text-xs font-medium text-oe-blue transition-colors hover:bg-oe-blue/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue"
                >
                  {all
                    ? t('takeoff_viewer.symbols.drop_all', { defaultValue: 'Drop all' })
                    : t('takeoff_viewer.symbols.keep_all', { defaultValue: 'Keep all' })}
                </button>
              </div>
              <ul className="space-y-0.5">
                {order
                  .filter((i) => review.hits[i]!.group === tier)
                  .map((i) => {
                    const h = review.hits[i]!;
                    const on = review.included.has(i);
                    const focused = review.focus === i;
                    return (
                      <li key={i} data-hit={i}>
                        <button
                          type="button"
                          role="checkbox"
                          aria-checked={on}
                          onClick={() => onChange({ ...toggleHit(review, i), focus: i })}
                          onMouseEnter={() => review.focus !== i && onChange({ ...review, focus: i })}
                          className={clsx(
                            'flex w-full items-center gap-3 rounded-lg px-2 py-1.5 text-start transition-colors',
                            'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-oe-blue',
                            focused ? 'bg-oe-blue/10' : 'hover:bg-surface-secondary',
                          )}
                        >
                          <span
                            className={clsx(
                              'flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors',
                              on ? 'border-semantic-success bg-semantic-success text-white' : 'border-border bg-transparent',
                            )}
                            aria-hidden
                          >
                            {on && <Check size={11} strokeWidth={3} />}
                          </span>
                          <span className={clsx('flex-1 text-sm tabular-nums', on ? 'text-content-primary' : 'text-content-tertiary')}>
                            {Math.round(h.confidence * 100)}%
                            <span className="ms-2 text-xs text-content-tertiary">
                              {Math.round(h.x)}, {Math.round(h.y)}
                            </span>
                          </span>
                          <span className="flex items-center gap-1.5 text-content-tertiary">
                            {h.mirrored && (
                              <FlipHorizontal2 size={13} aria-label={t('takeoff_viewer.symbols.mirrored', { defaultValue: 'Mirrored' })} />
                            )}
                            {Math.abs(h.rotation_deg) > 1 && (
                              <RotateCw size={13} aria-label={t('takeoff_viewer.symbols.rotated', { defaultValue: 'Rotated' })} />
                            )}
                            {Math.abs(h.scale - 1) > 0.06 && (
                              <Maximize2 size={13} aria-label={t('takeoff_viewer.symbols.resized', { defaultValue: 'Different size' })} />
                            )}
                          </span>
                        </button>
                      </li>
                    );
                  })}
              </ul>
            </section>
          );
        })}
      </div>

      <footer className="flex flex-col gap-2 border-t border-border/70 px-4 py-3">
        <p className="text-2xs text-content-tertiary">
          {t('takeoff_viewer.symbols.keys_hint', { defaultValue: 'Up/Down to move, Space to keep or drop, Enter to add, Esc to close' })}
        </p>
        <div className="flex gap-2">
          <Button variant="secondary" size="md" onClick={onCancel} className="flex-1">
            {t('common.cancel', { defaultValue: 'Cancel' })}
          </Button>
          <Button variant="primary" size="md" onClick={onApply} disabled={kept === 0 || busy} loading={busy} className="flex-[2]">
            {t('takeoff_viewer.symbols.apply', { defaultValue: 'Add {{n}} to takeoff', n: kept })}
          </Button>
        </div>
      </footer>
    </div>
  );
}
