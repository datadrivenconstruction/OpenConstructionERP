// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** One entity of the open document the chat is about, e.g. a BOQ position: its chip, its prompts and its older thread. */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Crosshair, X } from 'lucide-react';
import type { ChatFocus } from '../chatPageContext';
import { docChatHtml } from './docChatMarkdown';

export function FocusBar({ focus, disabled, onAsk }: { focus: ChatFocus; disabled: boolean; onAsk: (text: string) => void }) {
  const { t } = useTranslation();
  return (
    <div className="mb-2 flex flex-col gap-1.5" data-testid="chat-focus">
      <span className="inline-flex max-w-full items-center gap-1.5 self-start rounded-md bg-oe-blue/10 px-2 py-1 text-xs font-medium text-oe-blue">
        <Crosshair size={12} className="shrink-0" aria-hidden />
        <span className="truncate" title={focus.label}>{focus.label}</span>
        <button
          type="button"
          onClick={focus.clear}
          aria-label={t('common.remove', { defaultValue: 'Remove' })}
          className="shrink-0 rounded p-0.5 hover:bg-oe-blue/20"
        >
          <X size={12} />
        </button>
      </span>
      {focus.prompts && (
        <div className="flex flex-wrap gap-1">
          {focus.prompts.map((p) => (
            <button
              key={p.label}
              type="button"
              disabled={disabled}
              onClick={() => onAsk(p.text)}
              className="rounded-full border border-border-light px-2 py-0.5 text-xs text-content-secondary hover:border-oe-blue hover:text-oe-blue disabled:opacity-50"
            >
              {p.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** What was said about the entity before it moved into this chat; read only. */
export function FocusHistory({ focus }: { focus: ChatFocus }) {
  const { t } = useTranslation();
  const [rows, setRows] = useState<{ id: string; role: string; content: string }[]>([]);
  const { id, loadHistory } = focus;
  useEffect(() => {
    let live = true;
    setRows([]);
    loadHistory?.().then(
      (found) => live && setRows(found),
      () => undefined, // no older thread to show
    );
    return () => {
      live = false;
    };
    // The loader is a new closure on every page render; the entity decides.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);
  if (rows.length === 0) return null;
  return (
    <details className="rounded-md border border-border-light px-3 py-2 text-xs text-content-secondary" data-testid="chat-focus-history">
      <summary className="cursor-pointer font-medium">
        {t('chat.focus.history', { defaultValue: 'Earlier conversation about this position' })}
      </summary>
      <div className="mt-2 space-y-2">
        {rows.map((r) =>
          r.role === 'user' ? (
            <p key={r.id} className="whitespace-pre-wrap break-words font-medium text-content-primary">{r.content}</p>
          ) : (
            <div key={r.id} className="break-words" dangerouslySetInnerHTML={{ __html: docChatHtml(r.content) }} />
          ),
        )}
      </div>
    </details>
  );
}
