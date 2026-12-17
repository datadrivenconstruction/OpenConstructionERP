import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { useAuthStore } from '@/stores/useAuthStore';
import { AiKeyMissingNotice, isAiKeyMissingError } from '../AiKeyMissingNotice';

describe('isAiKeyMissingError', () => {
  it('recognises every server wording of a missing key', () => {
    expect(isAiKeyMissingError('No AI API key configured. Please add your API key in Settings > AI')).toBe(true);
    expect(isAiKeyMissingError('No AI provider configured. Please add an API key in Settings > AI.')).toBe(true);
    expect(isAiKeyMissingError('ai_not_configured')).toBe(true);
    expect(isAiKeyMissingError('HTTP 500')).toBe(false);
    expect(isAiKeyMissingError(undefined)).toBe(false);
  });
});

describe('AiKeyMissingNotice', () => {
  const renderAs = (role: string) => {
    useAuthStore.setState({ userRole: role });
    return render(<MemoryRouter><AiKeyMissingNotice /></MemoryRouter>);
  };

  it('gives an admin a link to the AI settings and no server internals', () => {
    renderAs('admin');
    const link = screen.getByRole('link');
    expect(link.getAttribute('href')).toBe('/settings?tab=ai');
    const text = screen.getByTestId('ai-key-missing').textContent ?? '';
    expect(text).not.toMatch(/ANTHROPIC_API_KEY|config\.json|openestimate/);
  });

  it('tells a non-admin to ask the administrator, without a settings link', () => {
    renderAs('estimator');
    expect(screen.queryByRole('link')).toBeNull();
    expect(screen.getByTestId('ai-key-missing').textContent).toMatch(/administrator/);
  });
});
