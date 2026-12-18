// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useCallback, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog';
import { dimensionOfUnit } from '@/shared/lib/unitConversion';
import type { LinkDecision } from '../lib/link-units';

export type LinkBlocked = Extract<LinkDecision, { ok: false }>;

const DIMENSION_LABELS: Record<string, { key: string; fallback: string }> = {
  length: { key: 'takeoff.dim_length', fallback: 'length' },
  area: { key: 'takeoff.dim_area', fallback: 'area' },
  volume: { key: 'takeoff.dim_volume', fallback: 'volume' },
  mass: { key: 'takeoff.dim_mass', fallback: 'weight' },
  count: { key: 'takeoff.dim_count', fallback: 'count' },
  time: { key: 'takeoff.dim_time', fallback: 'time' },
};

export interface LinkUnitBlockedDialogProps {
  open: boolean;
  /** Ordinal of the position. */
  label: string;
  blocked: LinkBlocked | null;
  onCreate: () => void;
  onChooseOther: () => void;
}

/** Says why a measured quantity cannot go into a position and offers the two ways on. */
export function LinkUnitBlockedDialog({ open, label, blocked, onCreate, onChooseOther }: LinkUnitBlockedDialogProps) {
  const { t } = useTranslation();
  if (!blocked) return null;
  const dim = (unit: string) => {
    const d = DIMENSION_LABELS[dimensionOfUnit(unit) ?? ''];
    return d ? t(d.key, { defaultValue: d.fallback }) : unit;
  };
  // "ordinal" is a reserved i18next option, hence posOrdinal.
  const message =
    blocked.reason === 'dimension'
      ? t('takeoff.dimension_mismatch_msg', {
          defaultValue:
            'This {{measurementDim}} measurement cannot fill position {{posOrdinal}} measured in {{unit}} ({{positionDim}}). Pick a {{measurementDim}} position or create a new one.',
          measurementDim: dim(blocked.measuredUnit),
          positionDim: dim(blocked.positionUnit),
          posOrdinal: label,
          unit: blocked.positionUnit,
        })
      : blocked.reason === 'lump_sum'
        ? t('takeoff_link_units.lump_sum_msg', {
            defaultValue:
              'Position {{posOrdinal}} is a lump sum, so a measured quantity cannot fill it. Pick another position or create a new one.',
            posOrdinal: label,
          })
        : t('takeoff.unit_not_convertible_msg', {
            defaultValue:
              'This {{from}} measurement cannot be converted into position {{posOrdinal}} priced in {{to}}. Pick a matching position or create a new one.',
            from: blocked.measuredUnit,
            to: blocked.positionUnit,
            posOrdinal: label,
          });
  return (
    <ConfirmDialog
      open={open}
      variant="warning"
      title={t('takeoff.unit_not_convertible_title', { defaultValue: 'Units do not match' })}
      message={<span data-testid="link-unit-blocked">{message}</span>}
      confirmLabel={t('takeoff_link_units.create_new', { defaultValue: 'Create a new position' })}
      cancelLabel={t('takeoff_link_units.choose_other', { defaultValue: 'Choose another position' })}
      onConfirm={onCreate}
      onCancel={onChooseOther}
    />
  );
}

/** `ask(label, blocked)` resolves 'create' or 'other'; render `dialog` once in the page. */
export function useLinkUnitBlocked(): {
  ask: (label: string, blocked: LinkBlocked) => Promise<'create' | 'other'>;
  dialog: ReactNode;
} {
  const [pending, setPending] = useState<{ label: string; blocked: LinkBlocked } | null>(null);
  const resolver = useRef<((answer: 'create' | 'other') => void) | null>(null);

  const settle = useCallback((answer: 'create' | 'other') => {
    resolver.current?.(answer);
    resolver.current = null;
    setPending(null);
  }, []);

  const ask = useCallback((label: string, blocked: LinkBlocked) => {
    resolver.current?.('other');
    return new Promise<'create' | 'other'>((resolve) => {
      resolver.current = resolve;
      setPending({ label, blocked });
    });
  }, []);

  const dialog = (
    <LinkUnitBlockedDialog
      open={pending !== null}
      label={pending?.label ?? ''}
      blocked={pending?.blocked ?? null}
      onCreate={() => settle('create')}
      onChooseOther={() => settle('other')}
    />
  );
  return { ask, dialog };
}
