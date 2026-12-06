// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
//
// The Company select offers the group's own companies and, where asked, a
// company of the contact list; a picked contact is reported with its id.

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useState } from 'react';

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: vi.fn() };
});

import * as api from '@/shared/lib/api';
import { ProjectCompanyFields, type ProjectCompanyValue } from './ProjectCompanyFields';

const apiGetMock = vi.mocked(api.apiGet);

const own = (id: string, code: string, name: string) => ({
  id,
  code,
  name,
  legal_name: name,
  is_active: true,
  branches: [],
});

let multi = true;
const urls: string[] = [];

function route(url: string): unknown {
  urls.push(url);
  if (url.includes('ui-state')) return { multi_company: multi, default_entity_id: 'e1', my_entity_ids: [] };
  if (url.includes('/contacts/search')) {
    return {
      items: [
        {
          id: 'c1',
          company_name: 'Acme Bau AG',
          first_name: null,
          last_name: null,
          contact_type: 'client',
          primary_email: null,
        },
      ],
      total: 1,
    };
  }
  return { items: [own('e1', 'HB', 'Muster Hochbau GmbH'), own('e2', 'RB', 'Ridgeline Builders Inc.')], total: 2 };
}

let latest: ProjectCompanyValue = { entityId: null, branchId: null };

function Harness({ initial, allowContacts = true }: { initial: ProjectCompanyValue; allowContacts?: boolean }) {
  const [value, setValue] = useState(initial);
  latest = value;
  return <ProjectCompanyFields value={value} onChange={setValue} allowContacts={allowContacts} />;
}

function renderFields(initial: ProjectCompanyValue, allowContacts = true) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <Harness initial={initial} allowContacts={allowContacts} />
    </QueryClientProvider>,
  );
}

import { effectiveEntityId } from './api';

describe('ProjectCompanyFields with contacts', () => {
  beforeEach(() => {
    apiGetMock.mockReset();
    multi = true;
    urls.length = 0;
    apiGetMock.mockImplementation(async (url: string) => route(url) as never);
  });

  it('groups own companies and offers the contact list', async () => {
    renderFields({ entityId: 'e1', branchId: null });
    const select = (await screen.findByTestId('project-company')).querySelector('select') as HTMLSelectElement;
    await waitFor(() => expect(select.querySelectorAll('optgroup').length).toBe(2));
    expect(select.querySelector('optgroup[label="Your companies"]')).not.toBeNull();
    expect(select.querySelector('optgroup[label="Contacts"]')).not.toBeNull();
  });

  it('picks a contact company, reports its id and clears the own company', async () => {
    renderFields({ entityId: 'e1', branchId: null });
    const select = (await screen.findByTestId('project-company')).querySelector('select') as HTMLSelectElement;
    await waitFor(() => expect(select.options.length).toBeGreaterThan(2));
    fireEvent.change(select, { target: { value: '__contacts__' } });
    const input = await screen.findByPlaceholderText('Search the contact list for a company');
    fireEvent.change(input, { target: { value: 'Acme' } });
    fireEvent.click(await screen.findByText(/Acme Bau AG/, undefined, { timeout: 3000 }));
    await waitFor(() => expect(latest.contactId).toBe('c1'));
    expect(latest.entityId).toBeNull();
    expect(select.value).toBe('contact:c1');
  });

  it('shows a saved contact company as the selection and disables the site', async () => {
    renderFields({ entityId: null, branchId: null, contactId: 'c1', contactName: 'Acme Bau AG' });
    const select = (await screen.findByTestId('project-company')).querySelector('select') as HTMLSelectElement;
    await waitFor(() => expect(select.value).toBe('contact:c1'));
    expect(screen.getByText('Acme Bau AG')).toBeInTheDocument();
    expect((screen.getByTestId('project-site').querySelector('select') as HTMLSelectElement).disabled).toBe(true);
  });

  it('stays a plain list of own companies without allowContacts', async () => {
    renderFields({ entityId: 'e1', branchId: null }, false);
    const select = (await screen.findByTestId('project-company')).querySelector('select') as HTMLSelectElement;
    await waitFor(() => expect(select.options.length).toBe(2));
    expect(select.querySelector('optgroup')).toBeNull();
  });

  it('searches company contacts only', async () => {
    renderFields({ entityId: 'e1', branchId: null });
    const select = (await screen.findByTestId('project-company')).querySelector('select') as HTMLSelectElement;
    await waitFor(() => expect(select.options.length).toBeGreaterThan(2));
    fireEvent.change(select, { target: { value: '__contacts__' } });
    fireEvent.change(await screen.findByPlaceholderText('Search the contact list for a company'), {
      target: { value: 'Acme' },
    });
    await waitFor(() => expect(urls.some((u) => u.includes('/contacts/search/') && u.includes('companies_only=true'))).toBe(true), {
      timeout: 3000,
    });
  });

  it('works on a single-company install: contacts offered, no site select', async () => {
    multi = false;
    renderFields({ entityId: null, branchId: null });
    const select = (await screen.findByTestId('project-company')).querySelector('select') as HTMLSelectElement;
    await waitFor(() => expect(select.querySelector('optgroup[label="Contacts"]')).not.toBeNull());
    expect(screen.queryByTestId('project-site')).toBeNull();
  });

  it('keeps a contact-company project out of the own-company buckets', () => {
    expect(effectiveEntityId({ legal_entity_id: null, company_contact_id: 'c1' }, 'e1')).toBeNull();
    expect(effectiveEntityId({ legal_entity_id: null }, 'e1')).toBe('e1');
  });
});
