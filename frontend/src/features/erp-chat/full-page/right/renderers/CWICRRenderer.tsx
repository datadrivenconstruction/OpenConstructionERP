// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { unwrapList, toNum } from './normalize';
import { getNumberLocale } from '@/stores/usePreferencesStore';

interface CWICRItem {
  code?: string;
  description?: string;
  unit?: string;
  rate?: number;
  currency?: string;
  region?: string;
  category?: string;
  /** Path of this row in the cost database. */
  link?: string;
}

export default function CWICRRenderer({ data }: { data: unknown }) {
  const { t } = useTranslation();
  // Backend `search_cwicr_database` returns `{ items: [...], total, query }`;
  // `rate` arrives as a string (Decimal serialized). Coerce to number so
  // the toLocaleString formatting below works.
  const items = (unwrapList(data, ['items']) as Record<string, unknown>[]).map((it) => ({
    ...it,
    rate: toNum(it.rate),
  })) as CWICRItem[];

  if (items.length === 0) {
    return (
      <div style={{ padding: 24, color: 'var(--chat-text-tertiary)', textAlign: 'center', fontFamily: 'var(--chat-font-body)' }}>
        No CWICR results found
      </div>
    );
  }

  return (
    <div style={{ overflow: 'auto', height: '100%', padding: 12, display: 'flex', flexDirection: 'column', gap: 6 }}>
      {items.map((item, i) => (
        <div
          key={item.code ?? i}
          style={{
            background: 'var(--chat-surface-1)',
            border: '1px solid var(--chat-border-subtle)',
            borderRadius: 'var(--chat-radius)',
            padding: '10px 12px',
            display: 'flex',
            flexDirection: 'column',
            gap: 4,
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
            <div style={{ flex: 1 }}>
              {item.code && (
                <Link
                  to={item.link?.startsWith('/costs') ? item.link : `/costs?q=${encodeURIComponent(item.code)}`}
                  title={t('ai.advisor_source_open', { defaultValue: 'Open {{code}} in the Cost Database', code: item.code })}
                  style={{
                    fontFamily: 'var(--chat-font-mono)',
                    fontSize: 12,
                    color: 'var(--chat-accent)',
                    fontWeight: 500,
                    marginRight: 8,
                  }}
                >
                  {item.code}
                </Link>
              )}
              <span style={{ fontSize: 13, color: 'var(--chat-text-primary)', fontFamily: 'var(--chat-font-body)' }}>
                {item.description ?? '-'}
              </span>
            </div>
            <div
              style={{
                fontSize: 16,
                fontWeight: 700,
                fontFamily: 'var(--chat-font-mono)',
                color: 'var(--chat-text-primary)',
                whiteSpace: 'nowrap',
                flexShrink: 0,
              }}
            >
              {item.rate != null
                ? item.rate.toLocaleString(getNumberLocale(), { minimumFractionDigits: 2 })
                : '-'}
              {item.currency && (
                <span style={{ fontSize: 11, color: 'var(--chat-text-tertiary)', marginLeft: 3 }}>
                  {item.currency}
                </span>
              )}
            </div>
          </div>
          <div style={{ display: 'flex', gap: 12, fontSize: 11, fontFamily: 'var(--chat-font-mono)', color: 'var(--chat-text-tertiary)' }}>
            {item.unit && <span>Unit: {item.unit}</span>}
            {item.region && <span>Region: {item.region}</span>}
            {item.category && <span>Category: {item.category}</span>}
          </div>
        </div>
      ))}
    </div>
  );
}
