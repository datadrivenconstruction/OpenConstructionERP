// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Presentational empty state for 4D mode when no activity is tied to a model
 * element. Floats over the scene (pointer-transparent around the card, so the
 * model stays orbitable) and walks idle -> preview -> confirm.
 */

import { useTranslation } from 'react-i18next';
import { Link2, Loader2 } from 'lucide-react';
import type { AutolinkPlan } from './autolink4d';

export type AutolinkPhase = 'idle' | 'previewing' | 'ready' | 'applying' | 'nothing' | 'error';

export interface FourDAutolinkOverlayProps {
  phase: AutolinkPhase;
  plan: AutolinkPlan | null;
  onStart: () => void;
  onConfirm: () => void;
  onCancel: () => void;
}

const BTN =
  'inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium ' +
  'motion-safe:transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-oe-blue ' +
  'disabled:opacity-60';
const PRIMARY = `${BTN} bg-oe-blue text-content-inverse hover:opacity-90`;
const SECONDARY = `${BTN} border border-border-light text-content-primary hover:bg-surface-secondary`;

export function FourDAutolinkOverlay({ phase, plan, onStart, onConfirm, onCancel }: FourDAutolinkOverlayProps) {
  const { t } = useTranslation();
  const busy = phase === 'previewing' || phase === 'applying';

  return (
    <div
      className="pointer-events-none absolute inset-0 z-20 flex items-start justify-center p-4 pt-14"
      data-testid="fourd-autolink"
    >
      <section
        className="pointer-events-auto flex w-full max-w-md flex-col gap-3 rounded-xl border border-border-light bg-surface-primary p-4 shadow-lg"
        aria-labelledby="fourd-autolink-title"
        aria-busy={busy}
      >
        <header className="flex items-start gap-2">
          <Link2 size={18} className="mt-0.5 shrink-0 text-oe-blue" aria-hidden="true" />
          <h2 id="fourd-autolink-title" className="text-sm font-semibold text-content-primary">
            {t('bim.autolink4d.title', { defaultValue: 'No model elements are linked to the schedule yet' })}
          </h2>
        </header>

        {(phase === 'idle' || phase === 'previewing') && (
          <>
            <p className="text-sm text-content-secondary">
              {t('bim.autolink4d.body', {
                defaultValue:
                  '4D colours the model by activity status. No activity is connected to an element, so everything stays grey.',
              })}
            </p>
            <p className="text-xs text-content-tertiary">
              {t('bim.autolink4d.hint', {
                defaultValue:
                  'Matches activity names such as walls, slabs or Level 2 to model elements. You review the result before anything is saved.',
              })}
            </p>
            <div className="flex justify-end">
              <button type="button" className={PRIMARY} onClick={onStart} disabled={busy} data-testid="fourd-autolink-start">
                {busy ? <Loader2 size={14} className="motion-safe:animate-spin" aria-hidden="true" /> : null}
                {busy ? t('common.loading', { defaultValue: 'Loading...' }) : t('bim.autolink4d.cta', { defaultValue: 'Link automatically' })}
              </button>
            </div>
          </>
        )}

        {(phase === 'ready' || phase === 'applying') && plan && (
          <>
            <p className="text-sm font-medium text-content-primary">
              {t('bim.autolink4d.preview_title', {
                linked: plan.rows.length,
                total: plan.activitiesTotal,
                defaultValue: 'Ready to link: {{linked}} of {{total}} activities',
              })}
            </p>
            <ul className="max-h-48 overflow-y-auto rounded-lg border border-border-light" data-testid="fourd-autolink-rows">
              {plan.rows.map((r) => (
                <li
                  key={r.activity_id}
                  className="flex items-center justify-between gap-3 border-b border-border-light px-3 py-1.5 text-sm last:border-b-0"
                >
                  <span className="min-w-0 truncate text-content-primary">{r.activity_name}</span>
                  <span
                    className="shrink-0 rounded-full bg-surface-secondary px-2 py-0.5 text-xs tabular-nums text-content-secondary"
                    title={t('bim.autolink4d.elements_title', { defaultValue: 'Elements to link' })}
                  >
                    {r.matched_count}
                  </span>
                </li>
              ))}
            </ul>
            <p className="text-xs text-content-tertiary">
              {t('bim.autolink4d.total', { count: plan.elements, defaultValue: 'Elements in total: {{count}}' })}
              {plan.skipped > 0 && (
                <>
                  {' · '}
                  {t('bim.autolink4d.skipped', {
                    count: plan.skipped,
                    defaultValue: 'Skipped (no matching rule or elements): {{count}}',
                  })}
                </>
              )}
            </p>
            <div className="flex justify-end gap-2">
              <button type="button" className={SECONDARY} onClick={onCancel} disabled={phase === 'applying'} data-testid="fourd-autolink-cancel">
                {t('common.cancel', { defaultValue: 'Cancel' })}
              </button>
              <button type="button" className={PRIMARY} onClick={onConfirm} disabled={phase === 'applying'} data-testid="fourd-autolink-confirm">
                {phase === 'applying' ? <Loader2 size={14} className="motion-safe:animate-spin" aria-hidden="true" /> : null}
                {t('common.confirm', { defaultValue: 'Confirm' })}
              </button>
            </div>
          </>
        )}

        {phase === 'nothing' && (
          <>
            <p className="text-sm text-content-secondary">
              {t('bim.autolink4d.nothing', { defaultValue: 'No activity name matches an element of this model.' })}
            </p>
            <p className="text-xs text-content-tertiary">
              {t('bim.autolink4d.nothing_hint', {
                defaultValue: 'Pin elements to activities by hand from the element panel.',
              })}
            </p>
            <div className="flex justify-end">
              <button type="button" className={SECONDARY} onClick={onCancel}>
                {t('common.retry', { defaultValue: 'Retry' })}
              </button>
            </div>
          </>
        )}

        {phase === 'error' && (
          <>
            <p role="alert" className="text-sm text-semantic-error">
              {t('bim.autolink4d.error', { defaultValue: 'Auto-linking failed. Check the connection and try again.' })}
            </p>
            <div className="flex justify-end">
              <button type="button" className={SECONDARY} onClick={onStart} data-testid="fourd-autolink-retry">
                {t('common.retry', { defaultValue: 'Retry' })}
              </button>
            </div>
          </>
        )}
      </section>
    </div>
  );
}
