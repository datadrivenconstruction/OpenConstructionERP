// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// A document the server is still working on, or that failed, says so in the list.

import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { ProcessingBadge } from '../ProcessingBadge';

describe('ProcessingBadge', () => {
  it('shows the named stage and the elapsed time while processing', () => {
    render(<ProcessingBadge state="processing" stage="parsing" startedAt={new Date(Date.now() - 75_000).toISOString()} />);
    const text = screen.getByTestId('processing-badge').textContent ?? '';
    expect(text).toContain('Reading pages and text');
    expect(text).toContain('Working for');
  });

  it('says a queued document is waiting its turn', () => {
    render(<ProcessingBadge state="queued" stage="queued" />);
    expect(screen.getByTestId('processing-badge').textContent).toContain('Waiting for its turn');
  });

  it('gives the reason for a failure and a retry', () => {
    const onRetry = vi.fn();
    render(<ProcessingBadge state="error" errorCode="interrupted" onRetry={onRetry} />);
    expect(screen.getByTestId('processing-badge').textContent).toContain('interrupted');
    fireEvent.click(screen.getByRole('button', { name: /retry/i }));
    expect(onRetry).toHaveBeenCalled();
  });
});
