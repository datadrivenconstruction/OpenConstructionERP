import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { ConfigureAiLink } from './AiBriefBox';

afterEach(cleanup);

describe('Configure AI', () => {
  it('leads to Settings > AI and carries the way back to this page', () => {
    render(<MemoryRouter initialEntries={['/design/p1/editor?view=3d']}><ConfigureAiLink /></MemoryRouter>);
    const href = screen.getByTestId('configure-ai').getAttribute('href') ?? '';
    const url = new URL(href, 'http://x');
    expect(url.pathname).toBe('/settings');
    expect(url.searchParams.get('tab')).toBe('ai');
    expect(url.searchParams.get('return')).toBe('/design/p1/editor?view=3d');
  });
});
