// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Company and Site pickers for a project.
 *
 * Renders nothing until the install has two active companies. Returns two
 * sibling cells, so it drops into a two-column form grid as one row.
 */

import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { ContactSearchInput } from '@/shared/ui/ContactSearchInput';

import { defaultCompanyFor, useCompanies, useCompaniesUi } from './useCompanies';

export interface ProjectCompanyValue {
  entityId: string | null;
  branchId: string | null;
  /** A contact-list company named instead of an own one; only where `allowContacts` is set. */
  contactId?: string | null;
  contactName?: string;
}

const PICK_FROM_CONTACTS = '__contacts__';

interface Props {
  value: ProjectCompanyValue;
  onChange: (next: ProjectCompanyValue) => void;
  /** Prefill the person's own company (or the default) when the value is empty. */
  prefill?: boolean;
  disabled?: boolean;
  /** Offer the contact list's companies beside the group's own. */
  allowContacts?: boolean;
}

export function ProjectCompanyFields({ value, onChange, prefill = false, disabled = false, allowContacts = false }: Props) {
  const { t } = useTranslation();
  const [picking, setPicking] = useState(false);
  const ui = useCompaniesUi();
  const showOwn = ui.multiCompany;
  const companiesQ = useCompanies(showOwn || allowContacts);
  const companies = (companiesQ.data ?? []).filter((c) => c.is_active || c.id === value.entityId);
  const contactId = allowContacts ? (value.contactId ?? null) : null;
  const effective = value.entityId ?? (contactId ? null : ui.defaultEntityId);
  const noOwn = companies.length === 0;
  const sites = (!showOwn ? [] : companies.find((c) => c.id === effective)?.branches ?? []).filter(
    (b) => b.is_active || b.id === value.branchId,
  );

  useEffect(() => {
    if (prefill && ui.multiCompany && value.entityId === null) {
      const id = defaultCompanyFor(ui.myEntityIds, ui.defaultEntityId);
      if (id) onChange({ entityId: id, branchId: null });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [prefill, ui.multiCompany, ui.defaultEntityId, ui.myEntityIds.join(',')]);

  if (!ui.multiCompany && !allowContacts) return null;

  return (
    <>
      <label className="block text-sm" data-testid="project-company">
        <span className="mb-1 block font-medium text-content-primary">
          {t('projects.company', { defaultValue: 'Company' })}
        </span>
        <select
          className="oe-select w-full"
          value={contactId ? `contact:${contactId}` : (effective ?? '')}
          disabled={disabled}
          onChange={(e) => {
            const v = e.target.value;
            if (v === PICK_FROM_CONTACTS || (v === '' && noOwn && allowContacts)) setPicking(true);
            else if (v.startsWith('contact:')) setPicking(false);
            else {
              setPicking(false);
              onChange({ entityId: v || null, branchId: null, contactId: null, contactName: undefined });
            }
          }}
        >
          {!allowContacts && noOwn && <option value="">{t('projects.company_pick_contact', { defaultValue: 'Choose from contacts...' })}</option>}
          {allowContacts ? (
            <optgroup label={t('projects.company_group_own', { defaultValue: 'Your companies' })}>
              {companies.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.code} · {c.legal_name || c.name}
                </option>
              ))}
            </optgroup>
          ) : (
            companies.map((c) => (
              <option key={c.id} value={c.id}>
                {c.code} · {c.legal_name || c.name}
              </option>
            ))
          )}
          {allowContacts && (
            <optgroup label={t('projects.company_group_contacts', { defaultValue: 'Contacts' })}>
              {contactId && <option value={`contact:${contactId}`}>{value.contactName || contactId}</option>}
              <option value={PICK_FROM_CONTACTS}>
                {t('projects.company_pick_contact', { defaultValue: 'Choose from contacts...' })}
              </option>
            </optgroup>
          )}
        </select>
      </label>
      {showOwn && (
      <label className="block text-sm" data-testid="project-site">
        <span className="mb-1 block font-medium text-content-primary">
          {t('projects.site', { defaultValue: 'Site' })}
        </span>
        <select
          className="oe-select w-full"
          value={value.branchId ?? ''}
          disabled={disabled || sites.length === 0 || contactId !== null}
          onChange={(e) => onChange({ entityId: effective, branchId: e.target.value || null, contactId: null })}
        >
          <option value="">{t('projects.no_site', { defaultValue: 'No site' })}</option>
          {sites.map((b) => (
            <option key={b.id} value={b.id}>
              {b.code} · {b.name}
            </option>
          ))}
        </select>
      </label>
      )}
      {allowContacts && (picking || (noOwn && !contactId)) && (
        <div className="block text-sm sm:col-span-2" data-testid="project-company-contact">
          <ContactSearchInput
            value=""
            companiesOnly
            showBrowse
            placeholder={t('projects.company_search_contact', { defaultValue: 'Search the contact list for a company' })}
            onChange={(id, name) => {
              if (!id) return;
              setPicking(false);
              onChange({ entityId: null, branchId: null, contactId: id, contactName: name });
            }}
          />
        </div>
      )}
    </>
  );
}
