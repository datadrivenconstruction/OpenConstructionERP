// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useTranslation } from 'react-i18next';
import { fmtList } from '@/shared/lib/formatters';

/** Upload rules the server enforces for people outside the company. */
export interface UploadLimits {
  extensions: string[];
  max_file_mb: number;
  max_files: number;
}

/** One line under a file picker, so the rules are read before a file is chosen. */
export function UploadLimitsHint({ limits }: { limits: UploadLimits | null | undefined }) {
  const { t } = useTranslation();
  if (!limits) return null;
  return (
    <p className="text-2xs text-content-tertiary" data-testid="upload-limits">
      {t('uploads.limits_hint', {
        defaultValue: 'Allowed: {{types}}. Size per file: up to {{mb}} MB. Number of files: up to {{max}}.',
        types: fmtList(limits.extensions.map((ext) => ext.toUpperCase())),
        mb: limits.max_file_mb,
        max: limits.max_files,
      })}
    </p>
  );
}
