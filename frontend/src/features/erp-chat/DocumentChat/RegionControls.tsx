// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { BoxSelect, Lasso, SquareDashedMousePointer, X } from 'lucide-react';
import { useChatPageContext } from '../chatPageContext';
import { useChatRegionStore, type RegionMode } from './useChatRegionStore';

/** Arm the page's own selection when it has one, otherwise the whole-window screen selection. */
export function armRegion(mode: RegionMode, host: { arm(mode: RegionMode): void } | undefined): void {
  if (host) host.arm(mode);
  else useChatRegionStore.getState().arm(mode);
}

/** "Select area" button with a rectangle / lasso toggle (lasso only where the page draws it). */
export function SelectAreaButton({ disabled = false }: { disabled?: boolean }) {
  const { t } = useTranslation();
  const host = useChatPageContext()?.regionHost;
  const armed = useChatRegionStore((s) => s.armed);
  const [mode, setMode] = useState<RegionMode>('rect');
  const effective: RegionMode = host ? mode : 'rect';
  const label = t('chat.region.select', { defaultValue: 'Select area' });
  return (
    <span className="inline-flex items-center gap-0.5">
      <button
        type="button"
        disabled={disabled}
        aria-pressed={armed !== null}
        aria-label={label}
        title={label}
        data-testid="chat-region-select"
        onClick={() => {
          if (armed) {
            host?.cancel();
            useChatRegionStore.getState().cancel();
          } else armRegion(effective, host);
        }}
        className={`inline-flex h-8 w-8 items-center justify-center rounded-full hover:bg-surface-secondary disabled:opacity-40 ${
          armed ? 'bg-oe-blue/10 text-oe-blue' : 'text-content-secondary'
        }`}
      >
        <SquareDashedMousePointer size={16} />
      </button>
      {host && (
        <button
          type="button"
          disabled={disabled}
          aria-pressed={mode === 'lasso'}
          aria-label={
            mode === 'lasso'
              ? t('chat.region.mode_lasso', { defaultValue: 'Lasso' })
              : t('chat.region.mode_rect', { defaultValue: 'Rectangle' })
          }
          title={
            mode === 'lasso'
              ? t('chat.region.mode_lasso', { defaultValue: 'Lasso' })
              : t('chat.region.mode_rect', { defaultValue: 'Rectangle' })
          }
          data-testid="chat-region-mode"
          onClick={() => {
            const next: RegionMode = mode === 'lasso' ? 'rect' : 'lasso';
            setMode(next);
            if (armed) armRegion(next, host);
          }}
          className="inline-flex h-8 w-6 items-center justify-center rounded-full text-content-secondary hover:bg-surface-secondary disabled:opacity-40"
        >
          {mode === 'lasso' ? <Lasso size={14} /> : <BoxSelect size={14} />}
        </button>
      )}
    </span>
  );
}

/** On a sent question: the area it was asked about, read-only. Colours come from the bubble. */
export function SentRegionChip({ label }: { label: string }) {
  return (
    <span
      data-testid="chat-sent-region"
      className="mb-1 flex w-fit max-w-full items-center gap-1 rounded-full border border-current px-2 py-0.5 text-2xs opacity-80"
    >
      <SquareDashedMousePointer size={12} className="shrink-0" aria-hidden />
      <span className="min-w-0 truncate" title={label}>{label}</span>
    </span>
  );
}

/** What the messages are about; stays after sending, the cross removes the selection. */
export function RegionChip() {
  const { t } = useTranslation();
  const chip = useChatRegionStore((s) => s.chip);
  const region = useChatRegionStore((s) => s.region);
  if (!region || !chip) return null;
  return (
    <div
      data-testid="chat-region-chip"
      className="mb-1 inline-flex max-w-full items-center gap-1 rounded-full border border-oe-blue/40 bg-oe-blue/10 px-2 py-0.5 text-xs text-oe-blue"
    >
      <SquareDashedMousePointer size={12} aria-hidden />
      <span className="min-w-0 truncate">{chip}</span>
      <button
        type="button"
        onClick={() => useChatRegionStore.getState().clear()}
        aria-label={t('chat.region.remove', { defaultValue: 'Remove the selected area' })}
        title={t('chat.region.remove', { defaultValue: 'Remove the selected area' })}
        className="rounded-full p-0.5 hover:bg-oe-blue/20"
      >
        <X size={12} />
      </button>
    </div>
  );
}
