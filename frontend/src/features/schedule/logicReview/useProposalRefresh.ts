/** Re-runs the logic check once a proposed link is decided, so the header counts follow the schedule. */
import { useEffect, useRef } from 'react';
import { useChatActionStore } from '@/features/erp-chat/actions/useChatActions';

const DECIDED = new Set(['applied', 'reverted']);

/** True when a proposal moved into or out of the applied state since the last look. */
export function linkChanged(prev: string | undefined, next: string | undefined): boolean {
  return prev !== undefined && next !== undefined && prev !== next && (DECIDED.has(next) || DECIDED.has(prev));
}

export function useProposalRefresh(actionIds: readonly string[], onChanged: () => void): void {
  const seen = useRef<Record<string, string>>({});
  const cb = useRef(onChanged);
  cb.current = onChanged;
  const key = actionIds.join('|');
  useEffect(() => {
    const ids = key ? key.split('|') : [];
    const check = (byId: Record<string, { status: string }>) => {
      let changed = false;
      for (const id of ids) {
        const next = byId[id]?.status;
        if (linkChanged(seen.current[id], next)) changed = true;
        if (next) seen.current[id] = next;
      }
      if (changed) cb.current();
    };
    check(useChatActionStore.getState().byId);
    return useChatActionStore.subscribe((s) => check(s.byId));
  }, [key]);
}
