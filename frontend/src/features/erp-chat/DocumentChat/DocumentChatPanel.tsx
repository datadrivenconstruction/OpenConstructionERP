// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { fmtNumber } from '@/shared/lib/formatters';
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { createPortal } from 'react-dom';
import { Download, MessageSquare, PanelRightClose, Plus, Send, Settings2, Sparkles, Square, Undo2, X } from 'lucide-react';
import { AiAssistantSettings } from '@/features/takeoff/ai/AiAssistantSettings';
import { useToastStore } from '@/stores/useToastStore';
import { AiKeyMissingNotice, isAiKeyMissingError } from '@/shared/ui/ai/AiKeyMissingNotice';
import { ActionProposalCard } from '../actions/ActionProposalCard';
import { useLiveChatActions } from '../actions/useChatActions';
import {
  DOCK_FULL_WIDTH_BELOW,
  DOCK_MAX_WIDTH,
  DOCK_MIN_WIDTH,
  clampDockWidth,
  isApplePlatform,
  isDockShortcut,
  isEditableElement,
  useIsMobileViewport,
  widthFromDrag,
  widthFromKey,
} from '../useFloatingChat';
import { ChatHistoryMenu } from './ChatHistoryMenu';
import { workingStep } from './chatSteps';
import { docChatHtml } from './docChatMarkdown';
import { ShapesReview } from './ShapesReview';
import { suggestedPrompts } from './suggestedPrompts';
import type { ChatUsage, Citation, DocChatMessage, DocumentRef } from './types';
import { historyOf, useDocumentChat } from './useDocumentChat';
import { useDocumentChatStore } from './useDocumentChatStore';

const WIDTH_KEY = 'oe_doc_chat_width_v1';
const OPEN_KEY = 'oe_doc_chat_open_v1';
const DEFAULT_WIDTH = 360;

/** The drawing beside the chat keeps priority: the panel never takes more than 30% of the window. */
export function docChatMaxWidth(viewportWidth: number): number {
  return Math.min(DOCK_MAX_WIDTH, Math.max(DOCK_MIN_WIDTH, Math.floor(viewportWidth * 0.3)));
}

/** The chat width the person last dragged to, clamped. */
export function readDocChatWidth(): number {
  return readWidth();
}

function readWidth(): number {
  try {
    const raw = Number(localStorage.getItem(WIDTH_KEY));
    return clampDockWidth(Number.isFinite(raw) && raw > 0 ? raw : DEFAULT_WIDTH);
  } catch {
    return DEFAULT_WIDTH;
  }
}

/** Short label of where a citation points: `p. 3`, an element id or a cell. */
export function citationLabel(c: Citation, t: (key: string, o: { defaultValue: string; page?: number }) => string): string {
  if (c.page) return t('document_chat.citation.page', { defaultValue: 'p. {{page}}', page: c.page });
  if (c.element_id) return c.element_id;
  if (c.cell) return c.cell;
  return c.ref;
}

/** Tokens used against the daily budget, with the model that answers. */
export function UsageMeter({ usage }: { usage: ChatUsage | null }) {
  const { t } = useTranslation();
  if (!usage) return null;
  const pct = usage.token_budget > 0 ? Math.min(100, Math.round((usage.tokens_24h / usage.token_budget) * 100)) : 0;
  const text = t('document_chat.usage', {
    defaultValue: '{{used}} of {{budget}} tokens today',
    used: fmtNumber(usage.tokens_24h, 0),
    budget: fmtNumber(usage.token_budget, 0),
  });
  return (
    <div className="min-w-0 text-2xs leading-tight text-content-tertiary" title={text}>
      <div className="truncate">
        {usage.model ?? usage.provider ?? ''}
        {usage.model || usage.provider ? ' · ' : ''}
        <span data-testid="doc-chat-usage">{text}</span>
      </div>
      <div
        className="mt-0.5 h-0.5 w-full overflow-hidden rounded-full bg-surface-secondary"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
      >
        <div className={usage.within_budget ? 'h-full bg-oe-blue' : 'h-full bg-semantic-error'} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

function MessageView({
  message,
  streaming = false,
  onCitation,
  onUndoBatch,
}: {
  message: DocChatMessage;
  /** True while this answer is still arriving: show one readable step, hold back the sources. */
  streaming?: boolean;
  onCitation: (c: Citation) => void;
  onUndoBatch: (batchId: string) => void;
}) {
  const { t } = useTranslation();
  const live = useLiveChatActions(message.actions);
  const applied = live.filter((a) => a.status === 'applied' && a.can_revert);
  const batchId = applied.length > 1 ? applied[0]!.batch_id : null;
  const mine = message.role === 'user';
  const step = !mine && streaming ? workingStep(message.toolCalls, Boolean(message.content), t) : null;
  // Sources arrive with the tool results; numbered chips before the answer read as stray numbers.
  const showCitations = !streaming || Boolean(message.content);
  const citations = useMemo(
    () => message.citations.filter((c, i, all) => all.findIndex((o) => o.ref === c.ref && o.page === c.page && o.cell === c.cell && o.element_id === c.element_id) === i),
    [message.citations],
  );

  return (
    <div className={mine ? 'flex justify-end' : 'flex'}>
      <div
        className={`max-w-[92%] rounded-lg px-3 py-2 text-sm ${
          mine ? 'bg-oe-blue text-content-inverse' : 'bg-surface-secondary text-content-primary'
        }`}
      >
        {step && (
          <p className="mb-1 flex items-center gap-1.5 text-xs text-content-secondary" role="status" data-testid="doc-chat-step">
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-violet-500" aria-hidden />
            {step}
          </p>
        )}
        {message.content && (mine
          ? <p className="whitespace-pre-wrap break-words">{message.content}</p>
          : <div className="break-words [&_table]:w-full [&_td]:align-top" dangerouslySetInnerHTML={{ __html: docChatHtml(message.content) }} />)}
        {message.error && (isAiKeyMissingError(message.error) ? (
          <AiKeyMissingNotice />
        ) : (
          <p role="alert" className="text-semantic-error">
            {message.error}
          </p>
        ))}
        {showCitations && citations.length > 0 && (
          <ul className="mt-2 flex flex-wrap gap-1" aria-label={t('document_chat.citations', { defaultValue: 'Sources' })}>
            {citations.map((c, i) => (
              <li key={`${c.ref}-${c.page ?? c.element_id ?? c.cell ?? i}`}>
                <button
                  type="button"
                  onClick={() => onCitation(c)}
                  title={c.quote}
                  className="rounded-md border border-border-light bg-surface-primary px-1.5 py-0.5 text-2xs text-content-secondary hover:border-oe-blue hover:text-oe-blue"
                >
                  [{i + 1}] {c.title ? `${c.title} ` : ''}
                  {citationLabel(c, t)}
                </button>
              </li>
            ))}
          </ul>
        )}
        {live.map((action) => (
          <div key={action.id} className="mt-2">
            <ActionProposalCard action={action} />
            <ShapesReview action={action} />
          </div>
        ))}
        {batchId && (
          <button
            type="button"
            onClick={() => onUndoBatch(batchId)}
            className="mt-2 inline-flex items-center gap-1 rounded-md border border-border-light px-2 py-1 text-xs hover:bg-surface-primary"
          >
            <Undo2 size={12} />
            {t('document_chat.undo_all', { defaultValue: 'Undo all {{count}} changes', count: applied.length })}
          </button>
        )}
      </div>
    </div>
  );
}

export interface DocumentChatPanelProps {
  /** The open document; the chat is bound to its kind, id and version. */
  document: DocumentRef;
  /** The document viewer. Left of the chat. Omit to render only the chat beside a layout you already have. */
  children?: ReactNode;
  /** Called when a citation is clicked, after it was published to the viewer through the store. */
  onCitationClick?: (citation: Citation) => void;
  defaultOpen?: boolean;
  className?: string;
  /**
   * Dock over the right edge of the page instead of sitting in a layout. This is the
   * one-line mount for a page that has its own layout: the chat appears beside it
   * and a slim tab on the edge opens it again.
   */
  floating?: boolean;
  /** Controlled open state, for a page that has its own button for the chat. */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}

/**
 * One chat panel for every document type: the document on the left, the chat
 * on the right, collapsible with Alt+A, resizable by dragging or with the
 * arrow keys, full screen on a small display. Same header (model and usage),
 * same composer, same suggested prompts everywhere; only the prompts differ
 * per kind of document.
 */
export function DocumentChatPanel({
  document: doc,
  children,
  onCitationClick,
  defaultOpen = true,
  className,
  floating = false,
  open: openProp,
  onOpenChange,
}: DocumentChatPanelProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const addToast = useToastStore((s) => s.addToast);
  const { messages, isStreaming, sessionId, usage, sessions, version, send, stop, undoBatch, exportChat, newChat, openSession } =
    useDocumentChat(doc);
  const history = useMemo(() => historyOf(sessions, version, sessionId), [sessions, version, sessionId]);
  const setHighlight = useDocumentChatStore((s) => s.setHighlight);
  const fullScreen = useIsMobileViewport(DOCK_FULL_WIDTH_BELOW);
  const [configOpen, setConfigOpen] = useState(false);
  const [openState, setOpenState] = useState<boolean>(() => {
    try {
      const stored = localStorage.getItem(OPEN_KEY);
      // A remembered 'open' must not cover a phone screen on arrival.
      if (fullScreen && stored === '1') return false;
      return stored === null ? defaultOpen : stored === '1';
    } catch {
      return defaultOpen;
    }
  });
  const open = openProp ?? openState;
  const openRef = useRef(open);
  openRef.current = open;
  const [width, setWidth] = useState<number>(readWidth);
  const [draft, setDraft] = useState('');
  const listRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{ startX: number; startWidth: number } | null>(null);
  const rtl = typeof document !== 'undefined' && window.document.dir === 'rtl';

  const toggle = useCallback(() => {
    const next = !openRef.current;
    if (openProp === undefined) {
      setOpenState(next);
      try {
        localStorage.setItem(OPEN_KEY, next ? '1' : '0');
      } catch {
        /* storage is optional */
      }
    }
    onOpenChange?.(next);
  }, [openProp, onOpenChange]);

  // Alt+A, the same shortcut as the assistant dock.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typingInField = isEditableElement(window.document.activeElement);
      if (isDockShortcut(e, { applePlatform: isApplePlatform(), typingInField })) {
        e.preventDefault();
        toggle();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [toggle]);

  useEffect(() => {
    const el = listRef.current;
    if (el && typeof el.scrollTo === 'function') el.scrollTo({ top: el.scrollHeight });
  }, [messages, open]);

  const saveWidth = (w: number) => {
    setWidth(w);
    try {
      localStorage.setItem(WIDTH_KEY, String(w));
    } catch {
      /* storage is optional */
    }
  };
  const maxWidth = docChatMaxWidth(window.innerWidth);
  const onPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    dragRef.current = { startX: e.clientX, startWidth: width };
    e.currentTarget.setPointerCapture?.(e.pointerId);
  };
  const onPointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    if (!drag) return;
    setWidth(widthFromDrag({ startWidth: drag.startWidth, startX: drag.startX, currentX: e.clientX, rtl, maxWidth }));
  };
  const onPointerUp = () => {
    if (dragRef.current) saveWidth(width);
    dragRef.current = null;
  };
  const onHandleKey = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    const next = widthFromKey(e.key, { width, maxWidth, rtl });
    if (next !== null) {
      e.preventDefault();
      saveWidth(next);
    }
  };

  const onCitation = (c: Citation) => {
    setHighlight(c);
    if (onCitationClick) onCitationClick(c);
    else if (c.deep_link) navigate(c.deep_link);
  };

  const onUndoBatch = async (batchId: string) => {
    try {
      const { reverted, refused } = await undoBatch(batchId);
      addToast({
        type: refused.length ? 'warning' : 'success',
        title: t('document_chat.undo_done', { defaultValue: '{{count}} changes undone', count: reverted }),
        message: refused.map((r) => r.message).join(' '),
      });
    } catch (err) {
      addToast({ type: 'error', title: t('document_chat.undo_failed', { defaultValue: 'Could not undo the changes' }), message: String((err as Error).message ?? err) });
    }
  };

  const submit = () => {
    if (!draft.trim()) return;
    void send(draft);
    setDraft('');
  };
  const onComposerKey = (e: ReactKeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    } else if (e.key === 'Escape') {
      if (isStreaming) stop();
      else if (fullScreen) toggle();
    }
  };

  const prompts = suggestedPrompts(doc.kind);
  const title = doc.title || t(`document_chat.kind.${doc.kind}`, { defaultValue: doc.kind });

  const aside = open ? (
    <aside
      aria-label={t('document_chat.title', { defaultValue: 'Document chat' })}
      data-testid="document-chat-panel"
      className={
        fullScreen
          ? 'fixed inset-0 z-50 flex flex-col bg-surface-primary'
          : floating
            ? 'fixed inset-y-0 end-0 z-50 flex flex-col border-s border-border-light bg-surface-primary shadow-xl'
            : 'relative flex min-h-0 shrink-0 flex-col border-s border-border-light bg-surface-primary'
      }
      style={fullScreen ? undefined : { width: Math.min(width, docChatMaxWidth(window.innerWidth)) }}
    >
      {!fullScreen && (
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label={t('document_chat.resize', { defaultValue: 'Resize the chat' })}
          aria-valuemin={DOCK_MIN_WIDTH}
          aria-valuemax={maxWidth}
          aria-valuenow={width}
          tabIndex={0}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onKeyDown={onHandleKey}
          className="absolute inset-y-0 start-0 z-10 w-1.5 -translate-x-1/2 cursor-col-resize hover:bg-oe-blue/40 focus-visible:bg-oe-blue/60 focus-visible:outline-none"
        />
      )}
      <header className="flex items-center gap-2 border-b border-violet-500/20 bg-gradient-to-r from-violet-500/10 via-fuchsia-500/5 to-transparent px-3 py-2">
        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-gradient-to-br from-violet-600 to-fuchsia-500 text-white shadow-sm" aria-hidden>
          <Sparkles size={15} />
        </span>
        <div className="min-w-0 flex-1">
          <p className="flex items-center gap-1.5 truncate text-sm font-semibold text-content-primary">
            <span className="rounded bg-violet-600 px-1 py-px text-2xs font-semibold uppercase tracking-wide text-white">
              {t('document_chat.ai_badge', { defaultValue: 'AI' })}
            </span>
            <span className="truncate">{title}</span>
          </p>
          <p className="truncate text-2xs text-content-tertiary">
            {t('document_chat.subtitle', { defaultValue: 'Ask the AI about this drawing: quantities, areas, notes' })}
          </p>
        </div>
        <button
          type="button"
          onClick={() => void newChat()}
          disabled={isStreaming || messages.length === 0}
          aria-label={t('document_chat.new_chat', { defaultValue: 'New chat' })}
          title={t('document_chat.new_chat', { defaultValue: 'New chat' })}
          className="inline-flex items-center gap-1 rounded-md px-1.5 py-1.5 text-xs font-medium text-oe-blue hover:bg-surface-secondary disabled:opacity-40"
          data-testid="document-chat-new"
        >
          <Plus size={14} />
          {t('document_chat.new_chat', { defaultValue: 'New chat' })}
        </button>
        <ChatHistoryMenu items={history} onOpen={(id) => void openSession(id)} />
        <button
          type="button"
          onClick={() => setConfigOpen(true)}
          aria-label={t('document_chat.configure', { defaultValue: 'Configure the AI' })}
          title={t('document_chat.configure', { defaultValue: 'Configure the AI' })}
          className="rounded-md p-1.5 text-content-secondary hover:bg-surface-secondary"
          data-testid="document-chat-configure"
        >
          <Settings2 size={16} />
        </button>
        <button
          type="button"
          onClick={() => void exportChat()}
          disabled={!sessionId}
          aria-label={t('document_chat.export', { defaultValue: 'Export this chat' })}
          title={t('document_chat.export', { defaultValue: 'Export this chat' })}
          className="rounded-md p-1.5 text-content-secondary hover:bg-surface-secondary disabled:opacity-40"
        >
          <Download size={16} />
        </button>
        <button
          type="button"
          onClick={toggle}
          aria-label={t('document_chat.collapse', { defaultValue: 'Collapse the chat' })}
          aria-keyshortcuts="Alt+A"
          title={`${t('document_chat.collapse', { defaultValue: 'Collapse the chat' })} (Alt+A)`}
          className="rounded-md p-1.5 text-content-secondary hover:bg-surface-secondary"
        >
          <PanelRightClose size={16} />
        </button>
      </header>
      {usage && (
        <div className="border-b border-border-light px-3 py-0.5 opacity-70 hover:opacity-100">
          <UsageMeter usage={usage} />
        </div>
      )}
      {configOpen &&
        createPortal(
          // Portalled to <body>: inside the docked panel a transformed ancestor clipped the overlay.
          <div
            className="fixed inset-0 z-[100] flex items-center justify-center bg-black/40 p-4"
            role="dialog"
            aria-modal="true"
            aria-label={t('document_chat.configure', { defaultValue: 'Configure the AI' })}
            data-testid="document-chat-configure-dialog"
            onMouseDown={(e) => {
              if (e.target === e.currentTarget) setConfigOpen(false);
            }}
            onKeyDown={(e) => {
              if (e.key === 'Escape') setConfigOpen(false);
            }}
          >
            <div className="relative max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-lg bg-surface-primary p-1 shadow-2xl">
              <button
                type="button"
                autoFocus
                onClick={() => setConfigOpen(false)}
                aria-label={t('common.close', { defaultValue: 'Close' })}
                className="absolute end-2 top-2 z-10 rounded-md p-1.5 hover:bg-surface-secondary"
              >
                <X size={18} />
              </button>
              <AiAssistantSettings compact />
            </div>
          </div>,
          document.body,
        )}

      <div ref={listRef} className="min-h-0 flex-1 space-y-3 overflow-y-auto px-3 py-3" aria-live="polite">
        {messages.length === 0 && (
          <p className="text-sm text-content-tertiary">
            {t('document_chat.empty', { defaultValue: 'Ask about this document. Answers cite the page, element or cell they come from.' })}
          </p>
        )}
        {messages.map((m, i) => (
          <MessageView
            key={m.id}
            message={m}
            streaming={isStreaming && i === messages.length - 1}
            onCitation={onCitation}
            onUndoBatch={(b) => void onUndoBatch(b)}
          />
        ))}
      </div>

      <footer className="border-t border-border-light px-3 py-2">
        <div className="mb-2 flex flex-wrap gap-1">
          {prompts.map((p) => (
            <button
              key={p.key}
              type="button"
              disabled={isStreaming}
              onClick={() => void send(t(p.key, { defaultValue: p.text }))}
              className="rounded-full border border-border-light px-2 py-0.5 text-xs text-content-secondary hover:border-oe-blue hover:text-oe-blue disabled:opacity-50"
            >
              {t(p.key, { defaultValue: p.text })}
            </button>
          ))}
        </div>
        <div className="flex items-end gap-2">
          <textarea
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onComposerKey}
            rows={2}
            aria-label={t('document_chat.composer', { defaultValue: 'Message' })}
            placeholder={t('document_chat.placeholder', { defaultValue: 'Ask about this document...' })}
            className="min-h-[2.5rem] flex-1 resize-none rounded-md border border-border-light bg-surface-primary px-2 py-1.5 text-sm text-content-primary focus:border-oe-blue focus:outline-none"
          />
          {isStreaming ? (
            <button
              type="button"
              onClick={stop}
              aria-label={t('document_chat.stop', { defaultValue: 'Stop' })}
              className="rounded-md bg-surface-secondary p-2 text-content-primary"
            >
              <Square size={16} />
            </button>
          ) : (
            <button
              type="button"
              onClick={submit}
              disabled={!draft.trim()}
              aria-label={t('document_chat.send', { defaultValue: 'Send' })}
              className="rounded-md bg-oe-blue p-2 text-content-inverse disabled:opacity-50"
            >
              <Send size={16} />
            </button>
          )}
        </div>
      </footer>
    </aside>
  ) : openProp !== undefined ? null : (
    <button
      type="button"
      onClick={toggle}
      aria-label={t('document_chat.open', { defaultValue: 'Open the document chat' })}
      aria-keyshortcuts="Alt+A"
      title={`${t('document_chat.open', { defaultValue: 'Open the document chat' })} (Alt+A)`}
      className={
        floating
          ? 'fixed end-0 top-1/2 z-50 flex -translate-y-1/2 items-center rounded-s-md border border-e-0 border-border-light bg-surface-primary px-1.5 py-3 text-oe-blue shadow-md hover:bg-surface-secondary'
          : 'flex shrink-0 items-start border-s border-border-light bg-surface-primary px-1.5 py-3 text-oe-blue hover:bg-surface-secondary'
      }
    >
      <MessageSquare size={18} />
    </button>
  );

  if (children === undefined) return <div className={className}>{aside}</div>;
  return (
    <div className={`flex min-h-0 w-full ${className ?? ''}`} data-testid="document-chat-layout">
      <div className="min-w-0 flex-1">{children}</div>
      {aside}
    </div>
  );
}

export default DocumentChatPanel;
