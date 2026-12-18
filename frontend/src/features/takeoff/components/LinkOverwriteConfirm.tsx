import { useCallback, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ConfirmDialog } from '@/shared/ui/ConfirmDialog';
import type { LinkConversion } from '../lib/link-units';
import type { LinkChange, LinkChangeField } from '../lib/takeoff-link-overwrite';

const FIELD_LABEL: Record<LinkChangeField, { key: string; fallback: string }> = {
  quantity: { key: 'takeoff_link_overwrite.quantity', fallback: 'Quantity' },
  unit: { key: 'takeoff_link_overwrite.unit', fallback: 'Unit' },
  unit_rate: { key: 'takeoff_link_overwrite.unit_rate', fallback: 'Unit rate' },
};

export interface LinkOverwriteConfirmProps {
  open: boolean;
  /** What the position is called in the dialog, e.g. "01.002". */
  label: string;
  changes: readonly LinkChange[];
  /** Set when the measured quantity is restated in the position's unit. */
  conversion?: LinkConversion | null;
  onConfirm: () => void;
  onCancel: () => void;
}

/** "Quantity 120 m2 -> 586 sq ft" list the person confirms before a link overwrites a bill position. */
export function LinkOverwriteConfirm({ open, label, changes, conversion, onConfirm, onCancel }: LinkOverwriteConfirmProps) {
  const { t } = useTranslation();
  return (
    <ConfirmDialog
      open={open}
      variant="warning"
      title={
        changes.length > 0
          ? t('takeoff_link_overwrite.title', { defaultValue: 'Overwrite position values?' })
          : t('takeoff_link_units.convert_title', { defaultValue: 'Convert to the unit of the position?' })
      }
      message={
        <>
          {conversion && (
            <span className="block tabular-nums" data-testid="link-unit-conversion">
              {t('takeoff_link_units.conversion', {
                defaultValue: 'Measured {{from}} is {{to}} in the unit of position {{posOrdinal}}.',
                from: conversion.from,
                to: conversion.to,
                posOrdinal: label,
              })}
            </span>
          )}
          {changes.length > 0 && (
            <>
              <span className={conversion ? 'mt-2 block' : 'block'}>
                {label
                  ? t('takeoff_link_overwrite.intro', {
                      defaultValue: 'Linking will replace the current values of position {{label}}:',
                      label,
                    })
                  : t('takeoff_link_overwrite.intro_many', {
                      defaultValue: 'This will replace the current values of the linked positions:',
                    })}
              </span>
              <ul className="mt-2 space-y-1" data-testid="link-overwrite-changes">
                {changes.map((c, i) => (
                  <li key={`${c.field}-${i}`} className="tabular-nums">
                    {c.ref ? `${c.ref}: ` : ''}{t(FIELD_LABEL[c.field].key, { defaultValue: FIELD_LABEL[c.field].fallback })} {c.from} {'\u2192'} {c.to}
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      }
      confirmLabel={
        changes.length > 0
          ? t('takeoff_link_overwrite.confirm', { defaultValue: 'Overwrite' })
          : t('takeoff_link_units.convert_confirm', { defaultValue: 'Convert and link' })
      }
      cancelLabel={t('takeoff_link_overwrite.cancel', { defaultValue: 'Cancel' })}
      onConfirm={onConfirm}
      onCancel={onCancel}
    />
  );
}

/**
 * `confirm(label, changes, conversion)` resolves true at once when there is nothing
 * to overwrite or convert, else after the person answers; render `dialog` once in the page.
 */
export function useLinkOverwriteConfirm(): {
  confirm: (label: string, changes: readonly LinkChange[], conversion?: LinkConversion | null) => Promise<boolean>;
  dialog: ReactNode;
} {
  const [pending, setPending] = useState<{
    label: string;
    changes: readonly LinkChange[];
    conversion: LinkConversion | null;
  } | null>(null);
  const resolver = useRef<((ok: boolean) => void) | null>(null);

  const settle = useCallback((ok: boolean) => {
    resolver.current?.(ok);
    resolver.current = null;
    setPending(null);
  }, []);

  const confirm = useCallback(
    (label: string, changes: readonly LinkChange[], conversion: LinkConversion | null = null) => {
      if (changes.length === 0 && !conversion) return Promise.resolve(true);
      resolver.current?.(false);
      return new Promise<boolean>((resolve) => {
        resolver.current = resolve;
        setPending({ label, changes, conversion });
      });
    },
    [],
  );

  const dialog = (
    <LinkOverwriteConfirm
      open={pending !== null}
      label={pending?.label ?? ''}
      changes={pending?.changes ?? []}
      conversion={pending?.conversion}
      onConfirm={() => settle(true)}
      onCancel={() => settle(false)}
    />
  );
  return { confirm, dialog };
}
