// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Whether heavy features (3D viewers, the design editor, point clouds, CAD
 * conversion) are off on this server: the backend's `demo_heavy_disabled`.
 * Hooks read the shared ['system-status'] query; plain functions (hover
 * preload, background download) read the last answer kept here.
 */

import { useEffect } from 'react';
import { useQuery } from '@tanstack/react-query';
import { apiGet } from './api';

type Status = { demo_heavy_disabled?: boolean };

/** null until the server has answered. */
let heavyDisabled: boolean | null = null;
const waiters: (() => void)[] = [];

export function noteHeavyStatus(disabled: boolean): void {
  heavyDisabled = disabled;
  if (!disabled) waiters.splice(0).forEach((w) => w());
}

/** True only once the server said heavy features may run. */
export function heavyAllowedNow(): boolean {
  return heavyDisabled === false;
}

/** Resolves when the server says heavy features may run; never on the demo. */
export function whenHeavyAllowed(): Promise<void> {
  if (heavyDisabled === false) return Promise.resolve();
  return new Promise((resolve) => waiters.push(resolve));
}

/** Test hook: forget the last answer. */
export function resetHeavyStatus(): void {
  heavyDisabled = null;
  waiters.length = 0;
}

/**
 * `pending` while the status is on its way, `disabled` on the demo. A failed
 * status call (signed out, old server) counts as allowed.
 */
export function useDemoHeavy(): { pending: boolean; disabled: boolean } {
  const { data, isPending, isError } = useQuery<Status>({
    queryKey: ['system-status'],
    queryFn: () => apiGet<Status>('/system/status'),
    retry: false,
    staleTime: Infinity,
  });
  const disabled = data?.demo_heavy_disabled === true;
  const known = !!data || isError;
  useEffect(() => {
    if (known) noteHeavyStatus(disabled);
  }, [known, disabled]);
  return { pending: isPending && !isError, disabled };
}
