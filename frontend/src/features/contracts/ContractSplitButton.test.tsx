// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('./api', () => ({ splitContract: vi.fn() }));

import { splitContract, type ContractItem, type ContractLine } from './api';
import { ContractSplitButton } from './ContractSplitButton';

const line = (id: string, code: string) => ({ id, code, description: `Work ${code}` }) as unknown as ContractLine;
const contract = (over: Record<string, unknown> = {}) =>
  ({ id: 'c1', code: 'C-1', title: 'Main', counterparty_type: 'client', status: 'active', ...over }) as unknown as ContractItem;

function mount(c: ContractItem, onDone = vi.fn()) {
  const qc = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <ContractSplitButton contract={c} lines={[line('l1', '1.1'), line('l2', '1.2')]} onDone={onDone} />
    </QueryClientProvider>,
  );
  return onDone;
}

describe('ContractSplitButton', () => {
  beforeEach(() => vi.clearAllMocks());

  it('is hidden on a subcontract and on a closed contract', () => {
    mount(contract({ counterparty_type: 'subcontractor' }));
    expect(screen.queryByTestId('contract-split-open')).toBeNull();
  });

  it('is hidden on a completed contract', () => {
    mount(contract({ status: 'completed' }));
    expect(screen.queryByTestId('contract-split-open')).toBeNull();
  });

  it('posts the picked lines and the code', async () => {
    vi.mocked(splitContract).mockResolvedValue({ id: 'c2' } as unknown as ContractItem);
    const onDone = mount(contract());
    fireEvent.click(screen.getByTestId('contract-split-open'));
    const submit = screen.getByTestId('contract-split-submit') as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    fireEvent.click(screen.getByTestId('contract-split-line-l2'));
    fireEvent.change(screen.getByTestId('contract-split-code'), { target: { value: 'SUB-9' } });
    fireEvent.click(screen.getByTestId('contract-split-submit'));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(splitContract).toHaveBeenCalledWith('c1', { new_code: 'SUB-9', new_title: null, line_ids: ['l2'] });
  });
});
