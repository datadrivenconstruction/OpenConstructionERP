// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The norm clauses a record cites (requirement, compliance rule, NCR,
 * inspection, instruction...), with add and remove.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { BookMarked, Plus, X } from 'lucide-react';
import { Badge } from '@/shared/ui/Badge';
import { Button } from '@/shared/ui/Button';
import { ClauseCitePicker } from './ClauseCitePicker';
import { normsApi } from './api';

export interface NormReferencesPanelProps {
  targetKind: string;
  targetId: string;
  projectId?: string | null;
  readOnly?: boolean;
}

export function NormReferencesPanel({ targetKind, targetId, projectId, readOnly }: NormReferencesPanelProps) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const key = ['norms-registry', 'links', targetKind, targetId];

  const { data: links = [] } = useQuery({
    queryKey: key,
    queryFn: () => normsApi.links({ target_kind: targetKind, target_id: targetId }),
    enabled: !!targetId,
  });
  const add = useMutation({
    mutationFn: (clauseId: string) =>
      normsApi.createLink({ clause_id: clauseId, target_kind: targetKind, target_id: targetId, project_id: projectId }),
    onSuccess: () => {
      setAdding(false);
      void qc.invalidateQueries({ queryKey: key });
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) => normsApi.deleteLink(id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: key }),
  });

  return (
    <div className="space-y-2" data-testid="norm-references-panel">
      <div className="flex items-center justify-between">
        <span className="flex items-center gap-1.5 text-sm font-medium text-content-primary">
          <BookMarked className="h-4 w-4 text-content-tertiary" />
          {t('norms_registry.refs.title', { defaultValue: 'Norm references' })}
        </span>
        {!readOnly && (
          <Button variant="ghost" size="sm" onClick={() => setAdding((v) => !v)}>
            <Plus className="h-3.5 w-3.5" />
            {t('norms_registry.refs.add', { defaultValue: 'Cite a clause' })}
          </Button>
        )}
      </div>
      {links.length === 0 && !adding && (
        <p className="text-xs text-content-tertiary">
          {t('norms_registry.refs.empty', { defaultValue: 'No clause cited yet.' })}
        </p>
      )}
      <ul className="space-y-1">
        {links.map((link) => (
          <li key={link.id} className="flex items-center gap-2 text-sm">
            <Link to={link.clause.deep_link} className="text-oe-blue-text hover:underline">
              {link.clause.citation}
            </Link>
            {link.clause.document_status !== 'current' && (
              <Badge variant="warning" size="sm">
                {t(`norms_registry.status.${link.clause.document_status}`, {
                  defaultValue: link.clause.document_status,
                })}
              </Badge>
            )}
            {!readOnly && (
              <button
                type="button"
                onClick={() => remove.mutate(link.id)}
                aria-label={t('norms_registry.refs.remove', { defaultValue: 'Remove reference' })}
                className="ml-auto text-content-tertiary hover:text-semantic-error"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </li>
        ))}
      </ul>
      {adding && <ClauseCitePicker projectId={projectId} autoFocus onSelect={(hit) => add.mutate(hit.clause_id)} />}
    </div>
  );
}
