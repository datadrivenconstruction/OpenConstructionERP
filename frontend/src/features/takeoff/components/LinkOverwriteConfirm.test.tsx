import { describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { LinkOverwriteConfirm } from './LinkOverwriteConfirm';

const changes = [{ field: 'quantity' as const, from: '120 m2', to: '586 sq ft' }];

describe('LinkOverwriteConfirm', () => {
  it('lists old -> new and wires Confirm / Cancel', () => {
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    render(<LinkOverwriteConfirm open label="01.002" changes={changes} onConfirm={onConfirm} onCancel={onCancel} />);
    expect(screen.getByTestId('link-overwrite-changes').textContent).toContain('120 m2');
    expect(screen.getByTestId('link-overwrite-changes').textContent).toContain('586 sq ft');
    fireEvent.click(screen.getByTestId('confirm-dialog-confirm'));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onCancel).not.toHaveBeenCalled();
  });

  it('renders nothing when closed', () => {
    render(<LinkOverwriteConfirm open={false} label="x" changes={changes} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.queryByTestId('link-overwrite-changes')).toBeNull();
  });
});
