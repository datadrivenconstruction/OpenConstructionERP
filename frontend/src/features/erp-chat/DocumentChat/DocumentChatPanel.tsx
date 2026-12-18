// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { fmtNumber } from '@/shared/lib/formatters';
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { createPortal } from 'react-dom';
import { Download, Plus, Send, Settings2, Square, Undo2, X } from 'lucide-react';
import { AiAssistantSettings } from '@/features/takeoff/ai/AiAssistantSettings';
import { useToastStore } from '@/stores/useToastStore';
import { AiKeyMissingNotice, isAiKeyMissingError } from '@/shared/ui/ai/AiKeyMissingNotice';
import { ActionProposalCard } from '../actions/ActionProposalCard';
import { ActionsReviewTray, revealFirstWaitingAction } from '../actions/ActionsReviewTray';
import { useLiveChatActions } from '../actions/useChatActions';
import { AnswerExtras, questionBefore, usedCostSearch } from '../AnswerExtras';
import { moduleForDocumentKind, useChatPageContext, useRegisterChatPageContext, type ChatFocus } from '../chatPageContext';
import { useFloatingChatStore } from '../useFloatingChat';
import { ChatHistoryMenu } from './ChatHistoryMenu';
import { workingStep } from './chatSteps';
import { docChatHtml } from './docChatMarkdown';
import { FocusBar, FocusHistory } from './FocusBar';
import { RegionChip, SelectAreaButton, SentRegionChip } from './RegionControls';
import { ShapesReview } from './ShapesReview';
import { suggestedPrompts } from './suggestedPrompts';
import type { ChatUsage, Citation, DocChatMessage, DocumentRef } from './types';
import { historyOf, useDocumentChat } from './useDocumentChat';
import { useDocumentChatStore } from './useDocumentChatStore';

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
  question,
  onPick,
}: {
  message: DocChatMessage;
  /** The question this answer replies to. */
  question?: string;
  /** Set on the latest answer: sends the picked choice. */
  onPick?: (option: string) => void;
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
        {message.regionLabel && <SentRegionChip label={message.regionLabel} />}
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
        {!mine && !streaming && (
          <AnswerExtras text={message.content} question={question} costBased={usedCostSearch(message.toolCalls)} onPick={onPick} />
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

/** Half-typed messages per entity, so moving to another position and back loses nothing. */
const focusDrafts = new Map<string, string>();

export interface DocumentChatBodyProps {
  /** The open document; the conversation is bound to its kind, id and version. */
  document: DocumentRef;
  /** Called when a citation is clicked, after it was published to the viewer through the store. */
  onCitationClick?: (citation: Citation) => void;
}

/**
 * The conversation about one document, shown inside the global chat dock:
 * toolbar (new chat, history, settings, export), usage, transcript with
 * citations and proposals, the module's starter prompts and the composer.
 * History is found again by (kind, id, version), so each entity keeps its own.
 */
export function DocumentChatBody({ document: doc, onCitationClick }: DocumentChatBodyProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const addToast = useToastStore((s) => s.addToast);
  const { messages, isStreaming, sessionId, usage, sessions, version, send, stop, undoBatch, exportChat, newChat, openSession } =
    useDocumentChat(doc);
  const history = useMemo(() => historyOf(sessions, version, sessionId), [sessions, version, sessionId]);
  const setHighlight = useDocumentChatStore((s) => s.setHighlight);
  const [configOpen, setConfigOpen] = useState(false);
  const focus = useChatPageContext()?.focus;
  const focusId = focus?.id;
  const [draft, setDraftText] = useState(() => (focusId && focusDrafts.get(focusId)) || '');
  const setDraft = (text: string) => {
    setDraftText(text);
    if (focusId) focusDrafts.set(focusId, text);
  };
  const actions = useMemo(() => messages.flatMap((m) => m.actions), [messages]);
  const waiting = useLiveChatActions(actions).filter((a) => a.status === 'proposed').length;
  const listRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const el = listRef.current;
    if (el && typeof el.scrollTo === 'function') el.scrollTo({ top: el.scrollHeight });
  }, [messages]);

  // Asking about another entity brings its own draft and puts the cursor in the composer.
  useEffect(() => {
    if (!focusId) return;
    setDraftText(focusDrafts.get(focusId) ?? '');
    composerRef.current?.focus();
  }, [focusId]);

  // A prompt staged elsewhere ("Ask AI about this element") lands in the composer for review, never sent.
  const pendingPrompt = useFloatingChatStore((s) => s.pendingPrompt);
  useEffect(() => {
    if (!pendingPrompt) return;
    setDraft(pendingPrompt);
    useFloatingChatStore.getState().clearPendingPrompt();
    composerRef.current?.focus();
  }, [pendingPrompt]);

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
    } else if (e.key === 'Escape' && isStreaming) {
      stop();
    }
  };

  const prompts = suggestedPrompts(doc.kind);

  return (
    <section
      aria-label={t('document_chat.title', { defaultValue: 'Document chat' })}
      data-testid="document-chat-panel"
      data-document-kind={doc.kind}
      className="flex min-h-0 flex-1 flex-col"
    >
      <div className="flex items-center gap-1 border-b border-border-light px-3 py-1.5">
        <p className="min-w-0 flex-1 truncate text-2xs text-content-tertiary">
          {t('document_chat.subtitle', { defaultValue: 'Ask the AI about this drawing: quantities, areas, notes' })}
        </p>
        <button
          type="button"
          onClick={() => void newChat()}
          disabled={isStreaming || messages.length === 0}
          aria-label={t('document_chat.new_chat', { defaultValue: 'New chat' })}
          title={t('document_chat.new_chat', { defaultValue: 'New chat' })}
          className="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-xs font-medium text-oe-blue hover:bg-surface-secondary disabled:opacity-40"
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
      </div>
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
        {focus && <FocusHistory focus={focus} />}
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
            question={questionBefore(messages, i)}
            onPick={i === messages.length - 1 && !isStreaming ? (option) => void send(option) : undefined}
          />
        ))}
      </div>

      <footer className="border-t border-border-light px-3 py-2">
        {/* One proposal is decided on its own card; the tray is for several at once. */}
        {waiting > 1 && (
          <div className="mb-2">
            <ActionsReviewTray actions={actions} onReview={() => listRef.current && revealFirstWaitingAction(listRef.current)} />
          </div>
        )}
        {focus && <FocusBar focus={focus} disabled={isStreaming} onAsk={(text) => void send(text)} />}
        <div className={focus ? 'hidden' : 'mb-2 flex flex-wrap gap-1'} data-testid="document-chat-prompts">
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
        <RegionChip />
        <div className="flex items-end gap-2">
          <SelectAreaButton disabled={isStreaming} />
          <textarea
            ref={composerRef}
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
    </section>
  );
}

export interface DocumentChatPanelProps {
  /** The open document; the global chat binds its conversation to it while this is mounted. */
  document: DocumentRef;
  /** The page content; rendered as is, the chat docks beside the whole page. */
  children?: ReactNode;
  /** Called when a citation is clicked, after it was published to the viewer through the store. */
  onCitationClick?: (citation: Citation) => void;
  /** Open the global chat when the page mounts. */
  defaultOpen?: boolean;
  className?: string;
  /** Kept for existing callers; the global chat decides how it docks. */
  floating?: boolean;
  /** Controlled open state of the global chat, for a page that has its own chat button. */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** Live state of the page, read when a message is sent. */
  getState?: () => Record<string, unknown>;
  /** Set by a page that draws the area selection itself (PDF page, DWG canvas). */
  regionHost?: { arm(mode: 'rect' | 'lasso'): void; cancel(): void };
  /** The one entity of the document the person is asking about, shown as a chip. */
  focus?: ChatFocus;
}

/**
 * The page side of the one global chat: registers the open document as the
 * chat's page context (module, entity, live state) and maps the page's own
 * chat button to the global dock. The conversation itself lives in the dock.
 */
export function DocumentChatPanel({
  document: doc,
  children,
  onCitationClick,
  defaultOpen = false,
  className,
  open,
  onOpenChange,
  getState,
  regionHost,
  focus,
}: DocumentChatPanelProps) {
  useRegisterChatPageContext({
    module: moduleForDocumentKind(doc.kind),
    title: doc.title,
    document: doc,
    getState,
    onCitationClick,
    regionHost,
    focus,
  });
  useGlobalChatOpen(open, onOpenChange, defaultOpen);
  if (children === undefined) return null;
  return <div className={`flex min-h-0 w-full ${className ?? ''}`} data-testid="document-chat-layout">{children}</div>;
}

/**
 * Mirror a page's chat toggle onto the global dock and back. Only changes are
 * pushed, so mounting a page with the toggle off never closes a dock the
 * person opened elsewhere.
 */
export function useGlobalChatOpen(open: boolean | undefined, onOpenChange: ((open: boolean) => void) | undefined, defaultOpen = false): void {
  const isOpen = useFloatingChatStore((s) => s.isOpen);
  const prevOpen = useRef<boolean | undefined>(undefined);
  const onChange = useRef(onOpenChange);
  onChange.current = onOpenChange;

  useEffect(() => {
    const before = prevOpen.current;
    prevOpen.current = open;
    const store = useFloatingChatStore.getState();
    if (open === undefined) {
      if (before === undefined && defaultOpen && !store.isOpen) store.open();
      return;
    }
    if (open === before) return;
    if (open && !store.isOpen) store.open();
    else if (!open && before !== undefined && store.isOpen) store.close();
    // defaultOpen is read on mount only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const prevDock = useRef(isOpen);
  useEffect(() => {
    if (prevDock.current === isOpen) return;
    prevDock.current = isOpen;
    if (open !== undefined && open !== isOpen) onChange.current?.(isOpen);
  }, [isOpen, open]);
}

export default DocumentChatPanel;
