// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Wizard step of a new estimate: pick a trade template (landscape, building by CSI
 * division, and the ones the market adds) and see the sections it will create.
 * Templates a market does not contribute are not offered: the list comes from the
 * server for the project's country.
 */

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { Button } from '@/shared/ui';
import { estimateToolsApi, type TradeTemplate } from './estimateToolsApi';

interface TradeTemplatePickerProps {
  projectId: string;
  /** ISO 3166-1 alpha-2 of the project's market; omitted for the neutral templates only. */
  country?: string | null;
  onCreated: (boqId: string) => void;
}

export function TradeTemplatePicker({ projectId, country, onCreated }: TradeTemplatePickerProps) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState<TradeTemplate | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const { data: templatePage, isLoading } = useQuery({
    queryKey: ['boq-trade-templates', country ?? ''],
    queryFn: () => estimateToolsApi.tradeTemplates(country),
  });
  const templates = templatePage?.items ?? [];

  const create = async () => {
    if (!selected || busy) return;
    setBusy(true);
    setFailed(false);
    try {
      const made = await estimateToolsApi.createFromTradeTemplate(selected.id, {
        project_id: projectId,
        country: country ?? null,
      });
      onCreated(made.boq_id);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid gap-4 md:grid-cols-2" data-testid="trade-template-picker">
      <ul className="flex flex-col gap-2" aria-busy={isLoading}>
        {templates.map((tpl) => (
          <li key={tpl.id}>
            <button
              type="button"
              aria-pressed={selected?.id === tpl.id}
              onClick={() => setSelected(tpl)}
              className="w-full rounded-lg border border-border-light p-3 text-left aria-pressed:border-oe-blue"
            >
              <span className="block font-medium">{tpl.name}</span>
              <span className="block text-sm text-content-secondary">{tpl.description}</span>
            </button>
          </li>
        ))}
      </ul>
      <div>
        {selected && (
          <>
            <ol className="mb-3 list-none space-y-1 text-sm" data-testid="trade-template-sections">
              {selected.sections.map((s) => (
                <li key={s.ordinal}>
                  <span className="font-medium">
                    {s.ordinal} {s.description}
                  </span>
                  {s.subsections.length > 0 && (
                    <ul className="ml-4 list-none text-content-secondary">
                      {s.subsections.map((sub) => (
                        <li key={sub.ordinal}>
                          {sub.ordinal} {sub.description}
                        </li>
                      ))}
                    </ul>
                  )}
                </li>
              ))}
            </ol>
            <Button type="button" size="sm" loading={busy} onClick={create}>
              {t('boq.tools.trade_create', { defaultValue: 'Create estimate' })}
            </Button>
          </>
        )}
        {failed && (
          <p role="alert" className="mt-2 text-sm text-semantic-error">
            {t('boq.tools.trade_failed', { defaultValue: 'The estimate could not be created' })}
          </p>
        )}
      </div>
    </div>
  );
}
