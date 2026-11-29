// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Text display control for the DXF viewer: hide all drawing text, or draw it
 * smaller or larger than the drawing asks for.
 *
 * A dense sheet carries more annotation than geometry, and the annotation is
 * drawn on top. An estimator tracing a wall needs the wall, not the room
 * schedule sitting over it - so the first control is a plain on/off, reachable
 * in one click while the measuring tool stays selected. The size control is
 * the softer version of the same wish, for sheets where the labels are worth
 * keeping but not at the size they were authored at.
 *
 * Display only. The entities are unchanged, so measurement, selection, the
 * layer roster and the auto-quantify totals read the same drawing whichever
 * way this is set.
 */

import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { Eye, EyeOff, Minus, PenLine, Plus, RotateCcw } from 'lucide-react';
import type { TextDisplayState } from '../lib/text-display-store';
import {
  DEFAULT_TEXT_DISPLAY,
  MAX_TEXT_SCALE,
  MIN_TEXT_SCALE,
  stepTextScale,
} from '../lib/text-display-store';

interface Props {
  value: TextDisplayState;
  onChange: (next: TextDisplayState) => void;
  /** Line weights shown; the toggle appears only when a handler is given. */
  lineWeights?: boolean;
  onLineWeightsChange?: (next: boolean) => void;
}

export function TextDisplayControl({ value, onChange, lineWeights = true, onLineWeightsChange }: Props) {
  const { t } = useTranslation();
  const { visible, scale } = value;
  const percent = Math.round(scale * 100);
  const isDefault = visible && scale === DEFAULT_TEXT_DISPLAY.scale;

  const btn = 'flex h-7 w-7 items-center justify-center rounded-sm transition-colors';
  const enabled = 'text-content-secondary hover:bg-surface-primary hover:text-content-primary';
  const disabled = 'text-content-quaternary cursor-not-allowed';

  return (
    <div
      className="flex shrink-0 items-center gap-0.5 rounded-lg bg-surface-secondary p-0.5"
      data-testid="dwg-text-display"
    >
      <button
        type="button"
        onClick={() => onChange({ ...value, visible: !visible })}
        data-testid="dwg-text-toggle"
        title={
          visible
            ? t('dwg_takeoff.text_hide', { defaultValue: 'Hide all drawing text' })
            : t('dwg_takeoff.text_show', { defaultValue: 'Show drawing text' })
        }
        aria-pressed={!visible}
        className={clsx(
          'flex h-7 items-center gap-1 rounded-sm px-2 text-xs font-medium transition-colors',
          visible ? 'text-content-secondary hover:bg-surface-primary hover:text-content-primary' : 'bg-surface-primary text-oe-blue shadow-sm',
        )}
      >
        {visible ? <Eye size={14} /> : <EyeOff size={14} />}
        <span className="hidden 2xl:inline">
          {t('dwg_takeoff.text_toggle_label', { defaultValue: 'Text' })}
        </span>
      </button>

      <div className="mx-0.5 h-4 w-px bg-border-light" />

      <button
        type="button"
        onClick={() => onChange({ ...value, scale: stepTextScale(scale, -1) })}
        disabled={!visible || scale <= MIN_TEXT_SCALE}
        data-testid="dwg-text-smaller"
        title={t('dwg_takeoff.text_smaller', { defaultValue: 'Smaller text' })}
        aria-label={t('dwg_takeoff.text_smaller', { defaultValue: 'Smaller text' })}
        className={clsx(btn, !visible || scale <= MIN_TEXT_SCALE ? disabled : enabled)}
      >
        <Minus size={14} />
      </button>

      <span
        data-testid="dwg-text-size"
        className={clsx(
          'w-9 text-center text-2xs font-medium tabular-nums',
          visible ? 'text-content-secondary' : 'text-content-quaternary',
        )}
      >
        {t('dwg_takeoff.text_size_percent', { defaultValue: '{{percent}}%', percent })}
      </span>

      <button
        type="button"
        onClick={() => onChange({ ...value, scale: stepTextScale(scale, 1) })}
        disabled={!visible || scale >= MAX_TEXT_SCALE}
        data-testid="dwg-text-larger"
        title={t('dwg_takeoff.text_larger', { defaultValue: 'Larger text' })}
        aria-label={t('dwg_takeoff.text_larger', { defaultValue: 'Larger text' })}
        className={clsx(btn, !visible || scale >= MAX_TEXT_SCALE ? disabled : enabled)}
      >
        <Plus size={14} />
      </button>

      {/* Back to the drawing's own text, shown, at its authored size. One
          click from anywhere the two controls can get to, including hidden. */}
      <button
        type="button"
        onClick={() => onChange({ ...DEFAULT_TEXT_DISPLAY })}
        disabled={isDefault}
        data-testid="dwg-text-reset"
        title={t('dwg_takeoff.text_reset', {
          defaultValue: 'Show text at the size the drawing asks for',
        })}
        aria-label={t('dwg_takeoff.text_reset', {
          defaultValue: 'Show text at the size the drawing asks for',
        })}
        className={clsx(btn, isDefault ? disabled : enabled)}
      >
        <RotateCcw size={14} />
      </button>

      {onLineWeightsChange && (
        <>
          <div className="mx-0.5 h-4 w-px bg-border-light" />
          <button
            type="button"
            onClick={() => onLineWeightsChange(!lineWeights)}
            data-testid="dwg-lineweight-toggle"
            title={
              lineWeights
                ? t('dwg_takeoff.lineweights_hide', { defaultValue: 'Draw all lines thin' })
                : t('dwg_takeoff.lineweights_show', { defaultValue: 'Show line weights from the drawing' })
            }
            aria-pressed={lineWeights}
            className={clsx(
              'flex h-7 items-center gap-1 rounded-sm px-2 text-xs font-medium transition-colors',
              lineWeights ? 'bg-surface-primary text-oe-blue shadow-sm' : 'text-content-secondary hover:bg-surface-primary hover:text-content-primary',
            )}
          >
            <PenLine size={14} />
            <span className="hidden 2xl:inline">
              {t('dwg_takeoff.lineweights_label', { defaultValue: 'Line weights' })}
            </span>
          </button>
        </>
      )}
    </div>
  );
}
