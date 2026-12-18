// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState, useRef, useCallback, useEffect, type KeyboardEvent, type ChangeEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { MessageSquarePlus } from 'lucide-react';
import { VoiceDictation, appendDictation } from '@/features/voice/VoiceDictation';

interface InputBarProps {
  onSend: (text: string) => void;
  onClear: () => void;
  hasMessages: boolean;
  isStreaming: boolean;
  suggestions: string[];
  /** Text put into the composer for review; a new value replaces what is there. */
  prefill?: string;
}

export default function InputBar({ onSend, onClear, hasMessages, isStreaming, suggestions, prefill }: InputBarProps) {
  const [value, setValue] = useState('');
  useEffect(() => {
    if (prefill) setValue(prefill);
  }, [prefill]);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const { t } = useTranslation();

  const handleChange = useCallback((e: ChangeEvent<HTMLTextAreaElement>) => {
    setValue(e.target.value);
    // Auto-grow
    const el = e.target;
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 200) + 'px';
  }, []);

  const handleSend = useCallback(() => {
    const trimmed = value.trim();
    if (!trimmed || isStreaming) return;
    onSend(trimmed);
    setValue('');
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto';
    }
  }, [value, isStreaming, onSend]);

  const handleKeyDown = useCallback(
    (e: KeyboardEvent<HTMLTextAreaElement>) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        handleSend();
      }
    },
    [handleSend],
  );

  // A finished dictation is appended for the person to read and send;
  // "send when I stop" sends it at once.
  const handleTranscript = useCallback(
    (text: string, opts: { send: boolean }) => {
      const joined = appendDictation(textareaRef.current?.value ?? value, text);
      if (opts.send && !isStreaming) {
        onSend(joined);
        setValue('');
        if (textareaRef.current) textareaRef.current.style.height = 'auto';
        return;
      }
      setValue(joined);
      window.requestAnimationFrame(() => {
        const el = textareaRef.current;
        if (!el) return;
        el.style.height = 'auto';
        el.style.height = Math.min(el.scrollHeight, 200) + 'px';
        el.focus();
        el.setSelectionRange(el.value.length, el.value.length);
      });
    },
    [isStreaming, onSend, value],
  );

  const handleSuggestion = useCallback(
    (text: string) => {
      if (isStreaming) return;
      onSend(text);
    },
    [isStreaming, onSend],
  );

  const canSend = value.trim().length > 0 && !isStreaming;

  return (
    <div
      ref={rootRef}
      style={{
        flexShrink: 0,
        borderTop: '1px solid var(--chat-border-subtle)',
        padding: '10px 4px 12px',
        background: 'var(--chat-surface-1)',
      }}
    >
      {/* New chat — lets the user reset the conversation + data panel.
          The chat-specific top bar was removed in v1.3.29, leaving no way
          to start over; this restores that without re-adding the bar. */}
      {hasMessages && (
        <div
          style={{
            display: 'flex',
            justifyContent: 'flex-end',
            marginBottom: 8,
          }}
        >
          <button
            type="button"
            onClick={onClear}
            disabled={isStreaming}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              padding: '4px 10px',
              fontSize: 12,
              fontFamily: 'var(--chat-font-body)',
              color: isStreaming ? 'var(--chat-text-tertiary)' : 'var(--chat-text-secondary)',
              background: 'var(--chat-surface-2)',
              border: '1px solid var(--chat-border-subtle)',
              borderRadius: 16,
              cursor: isStreaming ? 'not-allowed' : 'pointer',
              transition: 'border-color 0.15s, color 0.15s',
            }}
            onMouseEnter={(e) => {
              if (!isStreaming) {
                (e.currentTarget as HTMLButtonElement).style.borderColor = 'var(--chat-accent)';
                (e.currentTarget as HTMLButtonElement).style.color = 'var(--chat-text-primary)';
              }
            }}
            onMouseLeave={(e) => {
              (e.currentTarget as HTMLButtonElement).style.borderColor = 'var(--chat-border-subtle)';
              (e.currentTarget as HTMLButtonElement).style.color = 'var(--chat-text-secondary)';
            }}
          >
            <MessageSquarePlus size={14} strokeWidth={1.85} />
            {t('chat.new_chat', { defaultValue: 'New chat' })}
          </button>
        </div>
      )}

      {/* Suggestion chips */}
      {suggestions.length > 0 && (
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            gap: 6,
            marginBottom: 10,
          }}
        >
          {suggestions.map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => handleSuggestion(s)}
              disabled={isStreaming}
              style={{
                padding: '5px 12px',
                fontSize: 12,
                fontFamily: 'var(--chat-font-body)',
                color: isStreaming ? 'var(--chat-text-tertiary)' : 'var(--chat-text-secondary)',
                background: 'var(--chat-surface-2)',
                border: '1px solid var(--chat-border-subtle)',
                borderRadius: 16,
                cursor: isStreaming ? 'not-allowed' : 'pointer',
                transition: 'background 0.15s, border-color 0.15s',
                whiteSpace: 'nowrap',
              }}
              onMouseEnter={(e) => {
                if (!isStreaming) {
                  (e.currentTarget as HTMLButtonElement).style.borderColor = 'var(--chat-accent)';
                  (e.currentTarget as HTMLButtonElement).style.color = 'var(--chat-text-primary)';
                }
              }}
              onMouseLeave={(e) => {
                (e.currentTarget as HTMLButtonElement).style.borderColor = 'var(--chat-border-subtle)';
                (e.currentTarget as HTMLButtonElement).style.color = 'var(--chat-text-secondary)';
              }}
            >
              {s}
            </button>
          ))}
        </div>
      )}

      {/* Input area */}
      <div
        style={{
          display: 'flex',
          gap: 8,
          alignItems: 'flex-end',
        }}
      >
        <textarea
          ref={textareaRef}
          value={value}
          onChange={handleChange}
          onKeyDown={handleKeyDown}
          disabled={isStreaming}
          placeholder={
            isStreaming
              ? t('chat.responding', { defaultValue: 'AI is responding...' })
              : t('chat.placeholder', { defaultValue: 'Ask anything about your ERP data...' })
          }
          rows={1}
          style={{
            flex: 1,
            minWidth: 0,
            resize: 'none',
            padding: '10px 12px',
            fontSize: 14,
            fontFamily: 'var(--chat-font-body)',
            color: 'var(--chat-text-primary)',
            background: 'var(--chat-surface-2)',
            border: '1px solid var(--chat-border)',
            borderRadius: 'var(--chat-radius)',
            outline: 'none',
            lineHeight: 1.5,
            maxHeight: 200,
            overflow: 'auto',
            transition: 'border-color 0.15s',
          }}
          onFocus={(e) => {
            e.currentTarget.style.borderColor = 'var(--chat-accent)';
          }}
          onBlur={(e) => {
            e.currentTarget.style.borderColor = 'var(--chat-border)';
          }}
        />
        <VoiceDictation onTranscript={handleTranscript} scopeRef={rootRef} disabled={isStreaming} />
        <button
          type="button"
          onClick={handleSend}
          disabled={!canSend}
          aria-label={t('chat.send_message', { defaultValue: 'Send message' })}
          style={{
            width: 40,
            height: 40,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            background: canSend ? 'var(--chat-accent)' : 'var(--chat-surface-3)',
            color: canSend ? '#ffffff' : 'var(--chat-text-tertiary)',
            border: 'none',
            borderRadius: 'var(--chat-radius)',
            cursor: canSend ? 'pointer' : 'not-allowed',
            fontSize: 18,
            flexShrink: 0,
            transition: 'background 0.15s, color 0.15s',
          }}
        >
          &#9654;
        </button>
      </div>

      {/* Keyboard hint */}
      <div
        style={{
          marginTop: 6,
          fontSize: 11,
          color: 'var(--chat-text-tertiary)',
          textAlign: 'center',
        }}
      >
        {t('chat.kbd_hint', { defaultValue: 'Enter to send · Shift+Enter for newline' })}
      </div>
    </div>
  );
}
