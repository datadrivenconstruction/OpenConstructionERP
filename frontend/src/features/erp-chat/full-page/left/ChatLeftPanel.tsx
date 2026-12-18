// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import type { ChatMessage, ChatSession } from '../../types';
import MessageThread from './MessageThread';
import InputBar from './InputBar';
import ChatHistory from './ChatHistory';

interface ChatLeftPanelProps {
  messages: ChatMessage[];
  isStreaming: boolean;
  suggestions: string[];
  /** A question from a link, put into the composer for review. */
  prefill?: string;
  /** Cost questions: every answer offers the quick estimate. */
  costBased?: boolean;
  onSend: (text: string) => void;
  onClear: () => void;
  aiConfigured: boolean | null;
  sessions: ChatSession[];
  sessionsTotal: number;
  sessionsLoading: boolean;
  loadingSessionId: string | null;
  activeSessionId: string | null;
  onLoadSession: (id: string) => void;
  onDeleteSession: (id: string) => void;
}

export default function ChatLeftPanel({
  messages,
  isStreaming,
  suggestions,
  prefill,
  costBased,
  onSend,
  onClear,
  aiConfigured,
  sessions,
  sessionsTotal,
  sessionsLoading,
  loadingSessionId,
  activeSessionId,
  onLoadSession,
  onDeleteSession,
}: ChatLeftPanelProps) {
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        background: 'var(--chat-bg)',
        fontFamily: 'var(--chat-font-body)',
      }}
    >
      <ChatHistory
        sessions={sessions}
        sessionsTotal={sessionsTotal}
        sessionsLoading={sessionsLoading}
        loadingSessionId={loadingSessionId}
        activeSessionId={activeSessionId}
        onLoad={onLoadSession}
        onDelete={onDeleteSession}
        onNew={onClear}
      />
      <MessageThread
        messages={messages}
        isStreaming={isStreaming}
        aiConfigured={aiConfigured}
        costBased={costBased}
        onPick={onSend}
      />
      <InputBar
        onSend={onSend}
        onClear={onClear}
        hasMessages={messages.length > 0}
        isStreaming={isStreaming}
        suggestions={suggestions}
        prefill={prefill}
      />
    </div>
  );
}
