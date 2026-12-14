import { describe, it, expect } from 'vitest';
import { isAiEngine } from '../InvoiceInboxTab';

describe('invoice capture AI marking', () => {
  it('marks a capture read by a language model', () => {
    expect(isAiEngine('llm')).toBe(true);
  });
  it('does not mark manual, plain-text or missing engines', () => {
    expect(isAiEngine('manual')).toBe(false);
    expect(isAiEngine('plaintext')).toBe(false);
    expect(isAiEngine(undefined)).toBe(false);
  });
});
