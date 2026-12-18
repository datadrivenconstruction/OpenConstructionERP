// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Link2 } from 'lucide-react';
import { ConfidenceBadge } from '@/shared/ui/ConfidenceBadge';
import { MEASURE_ICON } from '@/shared/ui/icons/conceptIcons';
import { fmtNumber } from '@/shared/lib/formatters';
import type { ChatAction } from '../actions/types';
import { usePatchChatAction } from '../actions/useChatActions';
import { useDocumentChatStore } from './useDocumentChatStore';

/**
 * The shapes of a takeoff proposal, each with a switch. The viewer draws them
 * on the page; here the person drops the wrong ones before accepting. Nothing
 * is stored until the card's Apply, so switching a shape off is only an edit
 * of the proposal.
 */
export function ShapesReview({ action }: { action: ChatAction }) {
  const { t } = useTranslation();
  const patch = usePatchChatAction();
  const linkHost = useDocumentChatStore((s) => s.linkHost);
  const requestLink = useDocumentChatStore((s) => s.requestLink);
  const focused = useDocumentChatStore((s) => s.focusedPreview);
  const focusPreview = useDocumentChatStore((s) => s.focusPreview);
  const listRef = useRef<HTMLUListElement>(null);
  const shapes = action.shapes ?? [];
  // A ghost clicked on the drawing brings its row into view.
  useEffect(() => {
    if (!focused?.startsWith(`${action.id}:`)) return;
    const row = listRef.current?.querySelector<HTMLElement>(`[data-shape-key="${CSS.escape(focused)}"]`);
    row?.scrollIntoView?.({ block: 'nearest' });
  }, [focused, action.id]);
  // Once accepted, the shapes are measurements: offer the viewer's own BOQ link flow.
  const measurementId = action.result?.entity_type === 'measurement' ? action.result.entity_id : '';
  if (action.status === 'applied' && measurementId && linkHost) {
    return (
      <button
        type="button"
        onClick={() => requestLink(measurementId)}
        data-testid="chat-link-to-boq"
        className="mt-2 inline-flex items-center gap-1 rounded-md border border-oe-blue px-2 py-1 text-xs text-oe-blue hover:bg-surface-primary"
      >
        <Link2 size={12} aria-hidden />
        {t('document_chat.shapes.link_boq', { defaultValue: 'Link to a BOQ position' })}
      </button>
    );
  }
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
      ref={listRef}
      className="mt-2 divide-y divide-border-light rounded-md border border-border-light text-xs"
      aria-label={t('document_chat.shapes.list', { defaultValue: 'Proposed shapes' })}
    >
      {shapes.map((shape) => {
        const id = String(shape.id);
        const value = typeof shape.value === 'number' ? shape.value : null;
        const key = `${action.id}:${id}`;
        return (
          <li
            key={id}
            data-shape-key={key}
            data-focused={focused === key ? 'true' : undefined}
            onMouseEnter={() => focusPreview(key)}
            className={`flex items-center gap-2 px-2 py-1.5 ${focused === key ? 'bg-oe-blue/10' : ''}`}
          >
            <input
              type="checkbox"
              checked={!excluded.has(id)}
              disabled={!waiting || patch.isPending}
              onChange={() => toggle(id)}
              aria-label={t('document_chat.shapes.keep', { defaultValue: 'Keep this shape' })}
            />
            <span className="flex min-w-0 flex-1 items-center gap-1 text-content-primary">
              {(() => {
                const ShapeIcon = MEASURE_ICON[String(shape.type)];
                return ShapeIcon ? <ShapeIcon size={12} className="shrink-0 text-content-tertiary" aria-hidden /> : null;
              })()}
              <span className="truncate">
              {typeof shape.label === 'string' && shape.label ? `${shape.label} · ` : ''}
              {t(`document_chat.shapes.type_${String(shape.type)}`, { defaultValue: String(shape.type) })}
              {value !== null ? ` ${fmtNumber(value, shape.type === 'count' ? 0 : 2)} ${String(shape.unit ?? '')}` : ''}
              </span>
            </span>
            {typeof shape.confidence === 'number' && <ConfidenceBadge score={shape.confidence} showScore />}
          </li>
        );
      })}
    </ul>
  );
}
