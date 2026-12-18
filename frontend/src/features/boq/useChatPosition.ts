// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** The position the global chat is asked about (Alt+I, row menu), and Ctrl+Z for what the chat applied. */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useChatActionStore } from '@/features/erp-chat/actions/useChatActions';
import type { ChatFocus } from '@/features/erp-chat/chatPageContext';
import { boqApi, type Position, type UpdatePositionData } from './api';

const POSITION_ACTIONS = new Set(['boq.update_position', 'boq.add_resources']);
/** How long an applied change may take to reach the grid before it is no longer waited for. */
const ARRIVAL_MS = 60_000;

/** The fields that differ between two states of a line, as undo data; null when nothing differs. */
export function positionDiff(before: Position, after: Position): { oldData: UpdatePositionData; newData: UpdatePositionData } | null {
  const oldData: UpdatePositionData = {};
  const newData: UpdatePositionData = {};
  for (const key of ['description', 'unit', 'quantity', 'unit_rate'] as const) {
    if (before[key] === after[key]) continue;
    Object.assign(oldData, { [key]: before[key] });
    Object.assign(newData, { [key]: after[key] });
  }
  if (JSON.stringify(before.metadata ?? {}) !== JSON.stringify(after.metadata ?? {})) {
    oldData.metadata = before.metadata ?? {};
    newData.metadata = after.metadata ?? {};
  }
  return Object.keys(newData).length > 0 ? { oldData, newData } : null;
}

export function useChatPosition(
  boqId: string | undefined,
  positions: Position[] | undefined,
  pushUndo: (positionId: string, oldData: UpdatePositionData, newData: UpdatePositionData) => void,
): { focus: ChatFocus | undefined; select: (positionId: string | null) => void } {
  const { t } = useTranslation();
  const [positionId, select] = useState<string | null>(null);
  const clear = useCallback(() => select(null), []);
  const position = positionId ? positions?.find((p) => p.id === positionId) : undefined;
  const label = position ? `${position.ordinal} ${position.description ?? ''}`.trim() : '';

  const focus = useMemo<ChatFocus | undefined>(() => {
    if (!positionId || !label) return undefined;
    return {
      id: positionId,
      label,
      clear,
      prompts: [
        {
          label: t('boq.copilot.qp_improve', { defaultValue: 'Improve description' }),
          text: t('boq.copilot.qp_improve_prompt', { defaultValue: 'Improve the description of this position.' }),
        },
        {
          label: t('boq.copilot.qp_price', { defaultValue: 'Find a price' }),
          text: t('boq.copilot.qp_price_prompt', { defaultValue: 'Find and apply a unit rate from the catalogue.' }),
        },
        {
          label: t('boq.copilot.qp_quantity', { defaultValue: 'Set quantity' }),
          text: t('boq.copilot.qp_quantity_prompt', { defaultValue: 'Suggest a quantity and unit for this position.' }),
        },
        {
          label: t('boq.copilot.qp_resources', { defaultValue: 'Add resources from catalog' }),
          text: t('boq.copilot.qp_resources_prompt', { defaultValue: 'Add the matching resources from the catalogue.' }),
        },
      ],
      loadHistory: () => boqApi.positionCopilotHistory(positionId),
    };
  }, [positionId, label, clear, t]);

  // The server wrote an applied change and the grid reloads: remember the row as it was, and
  // record one undo step when the new values arrive. Several changes accepted together are one step.
  const rows = useRef(positions);
  rows.current = positions;
  const waiting = useRef(new Map<string, { row: Position; at: number }>());
  useEffect(
    () =>
      useChatActionStore.subscribe((now, before) => {
        if (now.byId === before.byId) return;
        for (const [id, action] of Object.entries(now.byId)) {
          const old = before.byId[id];
          if (!old || old === action || old.status === 'applied' || action.status !== 'applied') continue;
          if (!POSITION_ACTIONS.has(action.action_type) || action.payload.boq_id !== boqId) continue;
          const row = rows.current?.find((p) => p.id === action.payload.position_id);
          if (row && !waiting.current.has(row.id)) waiting.current.set(row.id, { row, at: Date.now() });
        }
      }),
    [boqId],
  );
  useEffect(() => {
    for (const [id, { row, at }] of waiting.current) {
      const current = positions?.find((p) => p.id === id);
      const diff = current && Date.now() - at < ARRIVAL_MS ? positionDiff(row, current) : null;
      if (diff) pushUndo(id, diff.oldData, diff.newData);
      if (diff || !current || Date.now() - at >= ARRIVAL_MS) waiting.current.delete(id);
    }
  }, [positions, pushUndo]);

  return { focus, select };
}
