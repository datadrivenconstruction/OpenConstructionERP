import { describe, expect, it } from 'vitest';
import { aiConnectionStatus, safeReturnPath } from './status';
import { isApiKeyError } from '@/features/erp-chat/FloatingChatPanel';
import { DEFAULT_OPENROUTER_MODEL } from './models';

const at = '2026-12-04T10:00:00Z';

describe('AI settings status', () => {
  it('a saved key without a test is configured, not "not configured"', () => {
    expect(aiConnectionStatus({ provider: 'openrouter', hasKey: true, selfHosted: false })).toBe('configured');
    expect(aiConnectionStatus({ provider: 'openrouter', hasKey: false, selfHosted: false })).toBe('not_configured');
  });

  it('the last test of this provider decides', () => {
    const ok = { provider: 'openrouter', model: DEFAULT_OPENROUTER_MODEL, ok: true, at };
    expect(aiConnectionStatus({ provider: 'openrouter', lastTest: ok, hasKey: true, selfHosted: false })).toBe('connected');
    expect(aiConnectionStatus({ provider: 'openrouter', lastTest: { ...ok, ok: false }, hasKey: true, selfHosted: false }))
      .toBe('error');
    // A test of another provider says nothing about this one.
    expect(aiConnectionStatus({ provider: 'anthropic', lastTest: ok, hasKey: true, selfHosted: false })).toBe('configured');
  });

  it('a self-hosted endpoint counts by its URL', () => {
    expect(aiConnectionStatus({ provider: 'ollama', hasKey: false, selfHosted: true, baseUrl: 'http://x:11434' }))
      .toBe('configured');
    expect(aiConnectionStatus({ provider: 'ollama', hasKey: false, selfHosted: true, baseUrl: '' })).toBe('not_configured');
  });

  it('goes back only to a path on this site', () => {
    expect(safeReturnPath('/design/p1/editor?x=1')).toBe('/design/p1/editor?x=1');
    for (const bad of ['//evil.example', 'https://evil.example', '/\\evil.example', 'javascript:alert(1)', '', null]) {
      expect(safeReturnPath(bad)).toBeNull();
    }
  });

  it('the default model is the current OpenRouter Sonnet', () => {
    expect(DEFAULT_OPENROUTER_MODEL).toBe('anthropic/claude-sonnet-5.5');
  });
});

describe('assistant error card', () => {
  it('a retired model is not reported as a key problem', () => {
    expect(isApiKeyError('Model "anthropic/claude-sonnet-4" is not available at openrouter; choose another one in Settings > AI.'))
      .toBe(false);
    expect(isApiKeyError('AI API key is invalid or expired')).toBe(true);
  });
});
