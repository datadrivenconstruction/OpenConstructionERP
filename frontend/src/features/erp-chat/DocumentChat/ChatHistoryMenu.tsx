// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { History } from 'lucide-react';
import { DateDisplay } from '@/shared/ui/DateDisplay';
import type { SessionRow } from './useDocumentChat';

/** Earlier conversations about this document: title is the first question, with date and size. */
export function ChatHistoryMenu({
  items,
  onOpen,
}: {
  items: readonly SessionRow[];
  onOpen: (id: string) => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const label = t('document_chat.history', { defaultValue: 'History' });
  return (
    <div className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-label={label}
        title={label}
        aria-expanded={open}
        disabled={items.length === 0}
        data-testid="document-chat-history"
        className="rounded-md p-1.5 text-content-secondary hover:bg-surface-secondary disabled:opacity-40"
      >
        <History size={16} />
      </button>
      {open && items.length > 0 && (
        <ul
          role="menu"
          data-testid="document-chat-history-list"
          className="absolute end-0 top-full z-20 mt-1 max-h-72 w-72 overflow-y-auto rounded-md border border-border-light bg-surface-primary py-1 shadow-lg"
        >
          {items.map((s) => (
            <li key={s.id} role="none">
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpen(false);
                  onOpen(s.id);
                }}
                className="block w-full px-3 py-1.5 text-start text-sm hover:bg-surface-secondary"
              >
                <span className="block truncate text-content-primary">{s.title || label}</span>
                <span className="block text-2xs text-content-tertiary">
                  <DateDisplay value={s.updated_at} />
                  {typeof s.message_count === 'number' &&
                    ` · ${t('document_chat.history_messages', { defaultValue: 'Messages: {{count}}', count: s.message_count })}`}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
