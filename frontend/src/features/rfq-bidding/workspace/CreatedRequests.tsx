// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// What a save did: the requests that are new, and the existing ones that grew.

import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { Card } from '@/shared/ui';
import { requestPath, type CreatedRequest } from './api';
import { useKindLabel } from './RequestDraftCard';

export function CreatedRequests({ created }: { created: readonly CreatedRequest[] }) {
  const { t } = useTranslation();
  const kindLabel = useKindLabel();
  if (created.length === 0) return null;
  const groups = [
    { title: t('rfq_workspace.created', { defaultValue: 'Created as drafts' }), items: created.filter((c) => !c.added) },
    { title: t('rfq_workspace.added', { defaultValue: 'Added to existing requests' }), items: created.filter((c) => c.added) },
  ];
  return (
    <Card className="space-y-2">
      <div role="status" className="space-y-2">
        {groups
          .filter((g) => g.items.length > 0)
          .map((g) => (
            <div key={g.title}>
              <p className="text-sm font-medium text-content-primary">{g.title}</p>
              <ul className="mt-1 space-y-1 text-sm">
                {g.items.map((c) => (
                  <li key={c.id}>
                    {kindLabel(c.kind)}:{' '}
                    <Link className="text-oe-blue-text hover:underline" to={requestPath(c)}>
                      {c.title}
                    </Link>
                    {c.addendum_no != null && (
                      <span className="block text-xs text-semantic-warning">
                        {t('rfq_workspace.addendum_wait', {
                          defaultValue: 'Written to draft addendum {{number}}. It takes effect when you publish it.',
                          number: c.addendum_no,
                        })}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ))}
      </div>
    </Card>
  );
}
