import { describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import type { ChatAction } from '@/features/erp-chat/actions/types';
import { useChatActionStore } from '@/features/erp-chat/actions/useChatActions';
import { linkChanged, useProposalRefresh } from './useProposalRefresh';
import { formatCount } from './formatCount';

const act1 = (status: string) => ({ id: 'a1', status }) as unknown as ChatAction;

describe('linkChanged', () => {
  it('flags proposed to applied and applied to reverted, not first sight or rejection', () => {
    expect(linkChanged('proposed', 'applied')).toBe(true);
    expect(linkChanged('applied', 'reverted')).toBe(true);
    expect(linkChanged(undefined, 'applied')).toBe(false);
    expect(linkChanged('proposed', 'rejected')).toBe(false);
    expect(linkChanged('applied', 'applied')).toBe(false);
  });
});

describe('useProposalRefresh', () => {
  it('refetches once when a tracked proposal is applied', () => {
    useChatActionStore.setState({ byId: { a1: act1('proposed') } });
    const onChanged = vi.fn();
    renderHook(() => useProposalRefresh(['a1'], onChanged));
    expect(onChanged).not.toHaveBeenCalled();
    act(() => useChatActionStore.getState().upsert(act1('applied'), { force: true }));
    expect(onChanged).toHaveBeenCalledTimes(1);
  });
});

describe('formatCount', () => {
  it('uses the shared number formatter with grouping', () => {
    expect(formatCount(1234)).toMatch(/^1\D?234$/);
    expect(formatCount(3)).toBe('3');
  });
});
