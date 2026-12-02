// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The notice an upload dialog shows when the project's naming mask refused a
// file: which fields are wrong and, when one exists, a one-click retry under
// the suggested name.

import { useTranslation } from 'react-i18next';
import { fmtList } from '@/shared/lib/formatters';
import { AlertTriangle, Wand2, X } from 'lucide-react';

import { Button } from '@/shared/ui';
import { failingFields, type NamingRefusal } from './naming';

interface Props {
  refusal: NamingRefusal;
  onUseSuggestion?: (suggestion: string) => void;
  onDismiss?: () => void;
  busy?: boolean;
}

export function NamingRefusalNotice({ refusal, onUseSuggestion, onDismiss, busy }: Props) {
  const { t } = useTranslation();
  const fields = failingFields(refusal);
  return (
    <div
      role="alert"
      data-testid="naming-refusal"
      className="flex items-start gap-2 rounded-lg border border-semantic-error/30 bg-semantic-error-bg px-3 py-2 text-sm"
    >
      <AlertTriangle size={16} className="mt-0.5 shrink-0 text-semantic-error" />
      <div className="min-w-0 flex-1 space-y-1">
        <p className="font-medium text-content-primary">
          {t('cde.naming.refused', {
            defaultValue: '"{{name}}" does not follow the naming mask.',
            name: refusal.filename,
          })}
        </p>
        {fields.length > 0 && (
          <p className="text-xs text-content-secondary">
            {t('cde.naming.refused_fields', {
              defaultValue: 'Fields to fix: {{fields}}',
              fields: fmtList(fields.map((f) => t(`cde.naming.field_${f}`, { defaultValue: f }))),
            })}
          </p>
        )}
        {refusal.suggestion ? (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-content-secondary">
              {t('cde.naming.suggested_name', { defaultValue: 'Suggested name:' })}
            </span>
            <code className="rounded bg-surface-secondary px-1.5 py-0.5 font-mono text-xs">{refusal.suggestion}</code>
            {onUseSuggestion && (
              <Button
                size="sm"
                variant="secondary"
                disabled={busy}
                onClick={() => onUseSuggestion(refusal.suggestion as string)}
                data-testid="naming-use-suggestion"
              >
                <Wand2 size={12} className="mr-1" />
                {t('cde.naming.use_suggestion', { defaultValue: 'Use suggestion' })}
              </Button>
            )}
          </div>
        ) : (
          <p className="text-xs text-content-tertiary">
            {t('cde.naming.no_suggestion', {
              defaultValue: 'No name could be suggested; rename the file to fit the mask.',
            })}
          </p>
        )}
      </div>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          className="shrink-0 text-content-tertiary hover:text-content-primary"
          aria-label={t('cde.naming.dismiss', { defaultValue: 'Dismiss' })}
        >
          <X size={14} />
        </button>
      )}
    </div>
  );
}
