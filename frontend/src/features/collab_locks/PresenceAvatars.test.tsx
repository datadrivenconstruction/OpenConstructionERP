import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';

import { PresenceAvatars } from './PresenceAvatars';

describe('PresenceAvatars live status', () => {
  it('says "reconnecting" when nothing replaces the socket', () => {
    render(<PresenceAvatars users={[]} status="closed" />);
    expect(screen.getByTestId('presence-reconnecting')).toBeTruthy();
    expect(screen.queryByTestId('presence-polling')).toBeNull();
  });

  it('says the document is being polled when the host polls', () => {
    render(<PresenceAvatars users={[]} status="error" pollingFallback />);
    expect(screen.getByTestId('presence-polling').textContent).toContain('10');
    expect(screen.queryByTestId('presence-reconnecting')).toBeNull();
  });

  it('shows nothing extra while the socket is open', () => {
    const { container } = render(<PresenceAvatars users={[]} status="open" pollingFallback />);
    expect(container.textContent).toBe('');
  });
});
