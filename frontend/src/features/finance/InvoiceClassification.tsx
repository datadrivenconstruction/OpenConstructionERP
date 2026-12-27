// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { FileText, Loader2, Paperclip, X } from 'lucide-react';
import {
  apiGet,
  API_BASE,
  extractErrorMessageFromBody,
  getAuthToken,
} from '@/shared/lib/api';
import { useToastStore } from '@/stores/useToastStore';
import { openDocumentWithAuth } from './openDocument';

/** What an invoice bills for. Mirrors the server enum; neutral across markets. */
export const INVOICE_CATEGORIES = ['material', 'equipment', 'subcontractor', 'other'] as const;
export type InvoiceCategory = (typeof INVOICE_CATEGORIES)[number];

const CATEGORY_DEFAULTS: Record<InvoiceCategory, string> = {
  material: 'Material',
  equipment: 'Equipment',
  subcontractor: 'Subcontractor',
  other: 'Other',
};

const selectCls =
  'h-10 w-full rounded-lg border border-border bg-surface-primary px-3 text-sm text-content-primary focus:outline-none focus:ring-2 focus:ring-oe-blue disabled:opacity-60';

export function useCategoryLabel() {
  const { t } = useTranslation();
  return (category: string | null | undefined): string =>
    category && category in CATEGORY_DEFAULTS
      ? t(`finance.category.${category}`, { defaultValue: CATEGORY_DEFAULTS[category as InvoiceCategory] })
      : '';
}

export function InvoiceCategorySelect({
  value,
  onChange,
  disabled,
  emptyLabel,
}: {
  value: string | null | undefined;
  onChange: (value: string) => void;
  disabled?: boolean;
  /** Label of the "no category" entry; filters pass "All categories". */
  emptyLabel?: string;
}) {
  const { t } = useTranslation();
  const label = useCategoryLabel();
  return (
    <select
      className={selectCls}
      value={value ?? ''}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value)}
      data-testid="invoice-category-select"
    >
      <option value="">{emptyLabel ?? t('finance.category.none', { defaultValue: 'Not classified' })}</option>
      {INVOICE_CATEGORIES.map((c) => (
        <option key={c} value={c}>
          {label(c)}
        </option>
      ))}
    </select>
  );
}

interface DocumentRow {
  id: string;
  name: string;
}

/** Upload one scan into the project's documents; returns the new document id. */
export async function uploadInvoiceDocument(projectId: string, file: File): Promise<DocumentRow> {
  const fd = new FormData();
  fd.append('file', file);
  const res = await fetch(
    `${API_BASE}/v1/documents/upload/?project_id=${encodeURIComponent(projectId)}&category=other`,
    { method: 'POST', headers: { Authorization: `Bearer ${getAuthToken() ?? ''}` }, body: fd },
  );
  if (!res.ok) {
    let detail = 'Upload failed';
    try {
      detail = extractErrorMessageFromBody(await res.json()) ?? detail;
    } catch {
      /* keep default */
    }
    throw new Error(detail);
  }
  const doc = (await res.json()) as { id: string; name?: string };
  return { id: doc.id, name: doc.name ?? file.name };
}

/** The supplier's scanned invoice (PDF or image): attach, view, download, detach. */
export function InvoiceDocuments({
  projectId,
  value,
  onChange,
  disabled,
}: {
  projectId: string;
  value: string[];
  onChange: (ids: string[]) => void;
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  const addToast = useToastStore((s) => s.addToast);
  const fileRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [names, setNames] = useState<Record<string, string>>({});

  // One query for every attached id, so the list changes together.
  const lookups = useQuery({
    queryKey: ['finance-invoice-documents', value.join(',')],
    queryFn: async () => {
      const rows = await Promise.all(
        value.map((id) =>
          apiGet<{ id: string; name: string }>(`/v1/documents/${id}`).catch(() => ({ id, name: '' })),
        ),
      );
      return Object.fromEntries(rows.map((r) => [r.id, r.name]));
    },
    enabled: value.length > 0,
    staleTime: 60_000,
    retry: false,
  });

  const attach = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setBusy(true);
    try {
      const added: string[] = [];
      for (const file of Array.from(files)) {
        const doc = await uploadInvoiceDocument(projectId, file);
        added.push(doc.id);
        setNames((n) => ({ ...n, [doc.id]: doc.name }));
      }
      onChange([...value, ...added]);
    } catch (e) {
      addToast({
        type: 'error',
        title: t('finance.documents.upload_failed', { defaultValue: 'Could not attach the document' }),
        message: (e as Error).message,
      });
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  const open = (id: string, name: string) =>
    openDocumentWithAuth(`${API_BASE}/v1/documents/${id}/download/`, name).catch((e: Error) =>
      addToast({
        type: 'error',
        title: t('common.download_failed', { defaultValue: 'Download failed' }),
        message: e.message,
      }),
    );

  return (
    <div className="space-y-2" data-testid="invoice-documents">
      {value.map((id) => {
        const name = lookups.data?.[id] || names[id] || id;
        return (
          <div
            key={id}
            className="flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm"
          >
            <FileText size={16} className="shrink-0 text-content-tertiary" />
            <button
              type="button"
              className="min-w-0 flex-1 truncate text-left text-oe-blue hover:underline"
              onClick={() => open(id, name)}
              title={t('finance.documents.open', { defaultValue: 'View or download' })}
            >
              {name}
            </button>
            {!disabled && (
              <button
                type="button"
                className="rounded p-1 text-content-tertiary hover:bg-surface-secondary"
                aria-label={t('finance.documents.detach', { defaultValue: 'Detach document' })}
                onClick={() => onChange(value.filter((d) => d !== id))}
              >
                <X size={14} />
              </button>
            )}
          </div>
        );
      })}
      {value.length === 0 && disabled && (
        <p className="text-xs text-content-tertiary">
          {t('finance.documents.none', { defaultValue: 'No document attached.' })}
        </p>
      )}
      {!disabled && (
        <>
          <input
            ref={fileRef}
            type="file"
            multiple
            accept="application/pdf,image/*,application/xml,text/xml,.xml"
            className="hidden"
            data-testid="invoice-documents-input"
            onChange={(e) => void attach(e.target.files)}
          />
          <button
            type="button"
            disabled={busy}
            onClick={() => fileRef.current?.click()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-dashed border-border px-3 py-2 text-sm text-content-secondary hover:bg-surface-secondary disabled:opacity-60"
          >
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Paperclip size={14} />}
            {t('finance.documents.attach', { defaultValue: 'Attach invoice (PDF or image)' })}
          </button>
        </>
      )}
    </div>
  );
}
