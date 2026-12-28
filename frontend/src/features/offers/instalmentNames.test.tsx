import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { loadLocaleResource } from '@/app/i18n';
import { renameDefaultInstalments } from './instalmentNames';
import { OfferScheduleEditor } from './OfferScheduleEditor';
import { rowsFromTemplate } from './schedule';

describe('instalment names follow the document language', () => {
  // The language bundle is large; transforming it can outlast a test's own timeout.
  beforeAll(() => loadLocaleResource('fr'), 180_000);

  it('names template rows in the offer language, not the interface language', async () => {
    const onChange = vi.fn();
    render(<OfferScheduleEditor rows={[]} net="100.00" currency="EUR" documentLocale="fr" onChange={onChange} />);
    fireEvent.click(screen.getByRole('button'));
    await waitFor(() => expect(onChange).toHaveBeenCalled());
    expect(onChange.mock.calls[0]?.[0].map((r: { name: string }) => r.name)).toEqual(['Acompte', 'Situation', 'Solde']);
  });

  it('renames default rows on a language change and keeps typed names', async () => {
    const rows = rowsFromTemplate('30_40_30', '100.00', 'EUR');
    rows[1] = { ...rows[1]!, name: 'Roof closed' };
    const out = await renameDefaultInstalments(rows, 'en', 'fr');
    expect(out.map((r) => r.name)).toEqual(['Acompte', 'Roof closed', 'Solde']);
  });

  it('words them for French Canada and keeps the wording of France', async () => {
    const rows = rowsFromTemplate('30_40_30', '100.00', 'CAD');
    const canada = await renameDefaultInstalments(rows, 'en', 'fr-CA');
    expect(canada.map((r) => r.name)).toEqual(['Acompte', 'Versement progressif', 'Solde final']);
    const france = await renameDefaultInstalments(canada, 'fr-CA', 'fr');
    expect(france.map((r) => r.name)).toEqual(['Acompte', 'Situation', 'Solde']);
  });
});
