// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { unwrapList, toNum } from './normalize';
import { projectPath } from './deepLink';
import { getNumberLocale } from '@/stores/usePreferencesStore';

interface ProjectInfo {
  id?: string;
  name?: string;
  code?: string;
  region?: string;
  currency?: string;
  contract_value?: string | number | null;
  status?: string;
}

const STATUS_COLORS: Record<string, { bg: string; text: string }> = {
  active: { bg: 'rgba(63, 185, 80, 0.15)', text: 'var(--chat-tool-done)' },
  planning: { bg: 'rgba(56, 139, 253, 0.15)', text: 'var(--chat-tool-running)' },
  completed: { bg: 'rgba(139, 148, 158, 0.15)', text: 'var(--chat-text-secondary)' },
  on_hold: { bg: 'rgba(0, 113, 227, 0.12)', text: 'var(--chat-accent)' },
  cancelled: { bg: 'rgba(248, 81, 73, 0.15)', text: 'var(--chat-tool-error)' },
};

function formatCurrency(raw: unknown, currency?: string | null): string {
  const value = toNum(raw);
  if (value == null) return '-';
  const formatted = value.toLocaleString(getNumberLocale(), { maximumFractionDigits: 0 });
  return currency ? `${formatted} ${currency}` : formatted;
}

export default function ProjectsGridRenderer({ data }: { data: unknown }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  // Backend `get_all_projects` returns `{ projects: [...], total }`; older
  // callers may pass a bare array. unwrapList handles both.
  const projects = unwrapList(data, ['projects']) as ProjectInfo[];

  if (projects.length === 0) {
    return (
      <div style={{ padding: 24, color: 'var(--chat-text-tertiary)', textAlign: 'center', fontFamily: 'var(--chat-font-body)' }}>
        No projects found
      </div>
    );
  }

  return (
    <div
      style={{
        overflow: 'auto',
        height: '100%',
        padding: 12,
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))',
        gap: 10,
        alignContent: 'start',
      }}
    >
      {projects.map((p, i) => {
        const statusStyle = STATUS_COLORS[p.status ?? ''] ?? STATUS_COLORS.active;
        const path = projectPath(p.id);
        return (
          <div
            key={p.id ?? i}
            role={path ? 'link' : undefined}
            tabIndex={path ? 0 : undefined}
            onClick={path ? () => navigate(path) : undefined}
            onKeyDown={
              path
                ? (e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      navigate(path);
                    }
                  }
                : undefined
            }
            title={path ? t('chat.open_project', { defaultValue: 'Open project' }) : undefined}
            style={{
              background: 'var(--chat-surface-1)',
              border: '1px solid var(--chat-border-subtle)',
              borderRadius: 'var(--chat-radius)',
              padding: 14,
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
              cursor: path ? 'pointer' : undefined,
              transition: 'border-color 0.15s',
            }}
            onMouseEnter={
              path
                ? (e) => {
                    e.currentTarget.style.borderColor = 'var(--chat-accent)';
                  }
                : undefined
            }
            onMouseLeave={
              path
                ? (e) => {
                    e.currentTarget.style.borderColor = 'var(--chat-border-subtle)';
                  }
                : undefined
            }
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
              <div>
                <div style={{ fontWeight: 600, fontSize: 14, color: 'var(--chat-text-primary)', fontFamily: 'var(--chat-font-body)' }}>
                  {p.name ?? 'Untitled'}
                </div>
                {p.code && (
                  <div style={{ fontSize: 12, fontFamily: 'var(--chat-font-mono)', color: 'var(--chat-text-tertiary)', marginTop: 2 }}>
                    {p.code}
                  </div>
                )}
              </div>
              {p.status && (
                <span
                  style={{
                    padding: '2px 8px',
                    fontSize: 11,
                    fontFamily: 'var(--chat-font-mono)',
                    fontWeight: 500,
                    borderRadius: 10,
                    background: statusStyle?.bg,
                    color: statusStyle?.text,
                    textTransform: 'uppercase',
                    letterSpacing: '0.03em',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {p.status}
                </span>
              )}
            </div>
            {p.region && (
              <div style={{ fontSize: 12, color: 'var(--chat-text-secondary)', fontFamily: 'var(--chat-font-body)' }}>
                {p.region}
              </div>
            )}
            <div
              style={{
                fontSize: 18,
                fontWeight: 700,
                fontFamily: 'var(--chat-font-mono)',
                color: 'var(--chat-accent)',
                marginTop: 'auto',
              }}
            >
              {formatCurrency(p.contract_value, p.currency)}
            </div>
          </div>
        );
      })}
    </div>
  );
}
