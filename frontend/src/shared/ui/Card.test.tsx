import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { Card } from './Card';

describe('Card stacking', () => {
  it('lifts a card that holds focus or an open popup above sibling cards', () => {
    render(<Card data-testid="card">x</Card>);
    const cls = screen.getByTestId('card').className;
    // The card is a stacking context (transform-gpu); without a lift an open
    // dropdown paints under the next card in the page.
    expect(cls).toContain('transform-gpu');
    expect(cls).toContain('relative');
    expect(cls).toContain('focus-within:z-20');
    expect(cls).toContain('has-[[aria-expanded=true]]:z-20');
  });
});

describe('Card onActivate', () => {
  it('is a keyboard button named by its content', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const user = userEvent.setup();
    const onActivate = vi.fn();
    render(
      <Card onActivate={onActivate}>
        <h3>Main schedule</h3>
      </Card>,
    );

    const card = screen.getByRole('button', { name: 'Main schedule' });
    await user.tab();
    expect(card).toHaveFocus();
    await user.keyboard('{Enter}');
    await user.keyboard(' ');
    await user.click(card);
    expect(onActivate).toHaveBeenCalledTimes(3);
  });

  it('ignores keys pressed in a control inside the card', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const user = userEvent.setup();
    const onActivate = vi.fn();
    render(
      <Card onActivate={onActivate}>
        <input aria-label="Note" />
      </Card>,
    );
    screen.getByRole('textbox', { name: 'Note' }).focus();
    await user.keyboard('a b{Enter}');
    expect(onActivate).not.toHaveBeenCalled();
  });

  it('stays a plain container without onActivate', () => {
    render(<Card>plain</Card>);
    expect(screen.queryByRole('button')).toBeNull();
  });
});
