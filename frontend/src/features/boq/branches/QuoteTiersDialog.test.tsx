// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QuoteTiersDialog } from './QuoteTiersDialog';
import { branchApi, type BranchNode } from './branchApi';

const n = (id: string) => ({ boq_id: id, name: `Est ${id}`, is_main: id === 'm' }) as unknown as BranchNode;

describe('QuoteTiersDialog', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('needs two different estimates before it exports', () => {
    render(<QuoteTiersDialog nodes={[n('m'), n('a')]} currentBoqId="m" isOpen onClose={() => {}} />);
    const xlsx = screen.getByTestId('quote-tiers-xlsx') as HTMLButtonElement;
    expect(xlsx.disabled).toBe(true);
    fireEvent.change(screen.getByTestId('quote-tier-mid'), { target: { value: 'm' } });
    fireEvent.change(screen.getByTestId('quote-tier-low'), { target: { value: 'm' } });
    expect(xlsx.disabled).toBe(true);
  });

  it('sends only the chosen tiers', async () => {
    const spy = vi.spyOn(branchApi, 'exportQuoteTiers').mockResolvedValue(undefined as never);
    render(<QuoteTiersDialog nodes={[n('m'), n('a')]} currentBoqId="m" isOpen onClose={() => {}} />);
    fireEvent.change(screen.getByTestId('quote-tier-high'), { target: { value: 'a' } });
    fireEvent.click(screen.getByTestId('quote-tiers-xlsx'));
    await waitFor(() => expect(spy).toHaveBeenCalled());
    expect(spy.mock.calls[0]!.slice(0, 4)).toEqual(['m', { mid: 'm', high: 'a' }, 'xlsx', 'summary']);
  });
});
