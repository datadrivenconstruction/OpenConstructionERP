// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useCallback, type ReactNode } from 'react';
import { linkConversion, resolveLinkQuantity } from '../lib/link-units';
import { linkOverwriteChanges, linkQuantityFactor } from '../lib/takeoff-link-overwrite';
import { useLinkOverwriteConfirm } from './LinkOverwriteConfirm';
import { useLinkUnitBlocked } from './LinkUnitBlocked';

export interface LinkTarget {
  ordinal: string;
  unit?: string | null;
  quantity?: number | string | null;
  net_quantity?: string | null;
}

export interface Measured {
  value: number;
  unit: string;
}

export type LinkPlan =
  | { status: 'ok'; quantity: number; unit: string; adoptsUnit: boolean }
  /** The person chose to create a new position instead. */
  | { status: 'create' }
  | { status: 'cancelled' };

/**
 * The one path every takeoff link to an existing position goes through: apply
 * the unit rule, explain a block, and show the conversion and the overwritten
 * values before anything is written. `others` is what measurements already
 * linked to the position give it, in its unit. Render `dialogs` once in the page.
 */
export function useTakeoffLinkGuard(): {
  plan: (
    position: LinkTarget,
    measured: Measured,
    options?: { shown?: Measured; confirm?: boolean; others?: number },
  ) => Promise<LinkPlan>;
  confirmOverwrite: ReturnType<typeof useLinkOverwriteConfirm>['confirm'];
  dialogs: ReactNode;
} {
  const { confirm, dialog: overwriteDialog } = useLinkOverwriteConfirm();
  const { ask, dialog: blockedDialog } = useLinkUnitBlocked();

  const plan = useCallback(
    async (
      position: LinkTarget,
      measured: Measured,
      {
        shown = measured,
        confirm: needsConfirm = true,
        others = 0,
      }: { shown?: Measured; confirm?: boolean; others?: number } = {},
    ): Promise<LinkPlan> => {
      const decision = resolveLinkQuantity(measured.value, measured.unit, position.unit);
      if (!decision.ok) {
        return { status: (await ask(position.ordinal, decision)) === 'create' ? 'create' : 'cancelled' };
      }
      const { quantity: own, unit, adoptsUnit } = decision;
      const quantity = own + others;
      if (needsConfirm) {
        const changes = linkOverwriteChanges(
          { quantity: position.quantity, unit: position.unit, factor: linkQuantityFactor(position) },
          { quantity, unit },
        );
        const conversion = adoptsUnit ? null : linkConversion(shown, { quantity: own, unit });
        if (!(await confirm(position.ordinal, changes, conversion))) return { status: 'cancelled' };
      }
      return { status: 'ok', quantity, unit, adoptsUnit };
    },
    [ask, confirm],
  );

  return {
    plan,
    confirmOverwrite: confirm,
    dialogs: (
      <>
        {overwriteDialog}
        {blockedDialog}
      </>
    ),
  };
}
