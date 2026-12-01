/**
 * "Issue notice" pushed into the PageHeader "More actions" menu still opens its
 * dialog, and the dialog outlives the menu closing.
 */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { PageHeader } from '@/shared/ui/PageHeader';
import { Button } from '@/shared/ui/Button';
import { IssueNoticeButton } from './IssueNoticeButton';

vi.mock('./api', async (orig) => ({
  ...(await orig<typeof import('./api')>()),
  listCandidates: vi.fn().mockResolvedValue([]),
}));

describe('IssueNoticeButton in the header overflow menu', () => {
  it('opens the dialog from the menu and keeps it after the menu closes', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <PageHeader
            subtitle="s"
            actions={
              <>
                {Array.from({ length: 5 }, (_, i) => (
                  <Button key={i} variant="secondary">{`A${i}`}</Button>
                ))}
                <IssueNoticeButton projectId="p1" sourceType="ncr" />
              </>
            }
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const trigger = screen.getByTestId('issue-notice-button');
    expect(trigger.closest('[role="menu"]')).not.toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
    fireEvent.click(trigger);
    expect(await screen.findByTestId('issue-notice-dialog')).toBeTruthy();
    fireEvent.mouseDown(document.body);
    expect(screen.getByTestId('issue-notice-dialog')).toBeTruthy();
  });
});
