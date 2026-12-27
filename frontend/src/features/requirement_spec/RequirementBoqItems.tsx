// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The BOQ items one requirement is covered by, under the requirement in the
// article drawer: code and wording only, never a price. A link AI proposed waits
// for a person, like a suggested element does, and is not printed until then.

import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Check, Link2, X } from 'lucide-react';

import { Badge, Button } from '@/shared/ui';
import { useToastStore } from '@/stores/useToastStore';

import { linkBoqItem, refusalText, reqSpecKeys, searchBoqItems, unlinkBoqItem, type LinkedBoqItem } from './api';

interface Props {
  projectId: string;
  articleId: string;
  requirementId: string;
  items: LinkedBoqItem[];
  onChanged: () => void;
}

export function RequirementBoqItems({ projectId, articleId, requirementId, items, onChanged }: Props) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [q, setQ] = useState('');
  useEffect(() => {
    const timer = setTimeout(() => setQ(query.trim()), 250);
    return () => clearTimeout(timer);
  }, [query]);
  const found = useQuery({ queryKey: reqSpecKeys.boqItems(projectId, q), queryFn: () => searchBoqItems(projectId, q), enabled: open });
  const fail = (e: unknown) => addToast({ type: 'error', title: refusalText(e) });
  const link = useMutation({
    mutationFn: (positionId: string) => linkBoqItem(projectId, articleId, { requirement_id: requirementId, position_id: positionId }),
    onSuccess: () => {
      setOpen(false);
      setQuery('');
      onChanged();
    },
    onError: fail,
  });
  const unlink = useMutation({
    mutationFn: (positionId: string) => unlinkBoqItem(projectId, articleId, requirementId, positionId),
    onSuccess: onChanged,
    onError: fail,
  });
  const linked = new Set(items.map((i) => i.position_id));
  const options = (found.data?.items ?? []).filter((i) => !linked.has(i.position_id));

  return (
    <div className="w-full space-y-1 text-xs" data-testid={`reqspec-boq-${requirementId}`}>
      {items.map((item) => (
        <div key={item.position_id} className="flex items-center gap-2 text-content-secondary">
          <span className="font-medium tabular-nums">{item.ordinal}</span>
          <span className="min-w-0 flex-1 truncate" title={item.description}>{item.description}</span>
          <span className="text-content-tertiary">{item.unit}</span>
          {item.confirmed ? null : (
            <>
              <Badge size="sm" variant="purple">{t('requirementSpec.link_source.ai', { defaultValue: 'AI' })}</Badge>
              <Button size="sm" variant="primary" icon={<Check size={14} />} onClick={() => link.mutate(item.position_id)}>
                {t('common.confirm', { defaultValue: 'Confirm' })}
              </Button>
            </>
          )}
          <Button
            size="sm"
            variant="ghost"
            icon={<X size={14} />}
            aria-label={t('common.remove', { defaultValue: 'Remove' })}
            onClick={() => unlink.mutate(item.position_id)}
          />
        </div>
      ))}
      {open ? (
        <div className="space-y-1 rounded-lg border border-border-light p-2">
          <input
            className="oe-input h-8 w-full"
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t('requirementSpec.boq.search', { defaultValue: 'Search by code or wording' })}
            aria-label={t('requirementSpec.boq.search', { defaultValue: 'Search by code or wording' })}
          />
          <ul className="max-h-48 overflow-y-auto">
            {options.map((item) => (
              <li key={item.position_id}>
                <button
                  type="button"
                  className="flex w-full items-center gap-2 rounded px-2 py-1 text-start hover:bg-surface-secondary"
                  disabled={link.isPending}
                  onClick={() => link.mutate(item.position_id)}
                >
                  <span className="font-medium tabular-nums">{item.ordinal}</span>
                  <span className="min-w-0 flex-1 truncate" title={item.description}>{item.description}</span>
                  <span className="text-content-tertiary">{item.boq_name}</span>
                </button>
              </li>
            ))}
          </ul>
          {found.isError ? <p className="text-semantic-error">{refusalText(found.error)}</p> : null}
          {found.isSuccess && options.length === 0 ? (
            <p className="text-content-tertiary">{t('boq.no_items_found', { defaultValue: 'No matching items found' })}</p>
          ) : null}
          {found.data?.truncated ? (
            <p className="text-content-tertiary">
              {t('requirementSpec.boq.truncated', { defaultValue: 'Only the first 50 items are shown. Type more to narrow the search.' })}
            </p>
          ) : null}
        </div>
      ) : null}
      <Button size="sm" variant="ghost" icon={<Link2 size={14} />} aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        {open ? t('common.cancel', { defaultValue: 'Cancel' }) : t('requirementSpec.boq.link', { defaultValue: 'Link a BOQ item' })}
      </Button>
    </div>
  );
}
