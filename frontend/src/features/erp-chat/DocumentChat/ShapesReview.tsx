// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useTranslation } from 'react-i18next';
import type { ChatAction } from '../actions/types';
import { usePatchChatAction } from '../actions/useChatActions';

/**
 * The shapes of a takeoff proposal, each with a switch. The viewer draws them
 * on the page; here the person drops the wrong ones before accepting. Nothing
 * is stored until the card's Apply, so switching a shape off is only an edit
 * of the proposal.
 */
export function ShapesReview({ action }: { action: ChatAction }) {
  const { t } = useTranslation();
  const patch = usePatchChatAction();
  const shapes = action.shapes ?? [];
  if (action.preview_kind !== 'shapes' || shapes.length === 0) return null;
  const waiting = action.status === 'proposed' && action.can_edit;
  const excluded = new Set(
    shapes.filter((s) => s.excluded === true).map((s) => String(s.id)),
  );

  const toggle = (id: string) => {
    const next = new Set(excluded);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    patch.mutate({ id: action.id, payload: { excluded: [...next] } });
  };

  return (
    <ul
      className="mt-2 divide-y divide-border-light rounded-md border border-border-light text-xs"
      aria-label={t('document_chat.shapes.list', { defaultValue: 'Proposed shapes' })}
    >
      {shapes.map((shape) => {
        const id = String(shape.id);
        const confidence = typeof shape.confidence === 'number' ? Math.round(shape.confidence * 100) : null;
        const value = typeof shape.value === 'number' ? shape.value : null;
        return (
          <li key={id} className="flex items-center gap-2 px-2 py-1.5">
            <input
              type="checkbox"
              checked={!excluded.has(id)}
              disabled={!waiting || patch.isPending}
              onChange={() => toggle(id)}
              aria-label={t('document_chat.shapes.keep', { defaultValue: 'Keep this shape' })}
            />
            <span className="flex-1 truncate text-content-primary">
              {String(shape.type)}
              {value !== null ? ` ${value} ${String(shape.unit ?? '')}` : ''}
            </span>
            {confidence !== null && (
              <span className={confidence < 60 ? 'text-semantic-warning' : 'text-content-tertiary'}>{confidence} %</span>
            )}
          </li>
        );
      })}
    </ul>
  );
}
