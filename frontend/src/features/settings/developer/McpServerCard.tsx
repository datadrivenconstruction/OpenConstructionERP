// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Settings, Developer: the MCP server. Shows whether it is on, the endpoint and a
 * copy-paste client configuration, and the AI drafts waiting for a person.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Bot, Check, Copy, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Badge, Button, Card } from '@/shared/ui';
import { copyToClipboard } from '@/shared/lib/browser';
import { useAuthStore } from '@/stores/useAuthStore';
import { useToastStore } from '@/stores/useToastStore';
import {
  clientConfig,
  decideDraft,
  defaultEndpoint,
  getMcpStatus,
  listPendingDrafts,
  mcpKeys,
  setMcpEnabled,
} from './mcpServerApi';

export function McpServerCard() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const addToast = useToastStore((s) => s.addToast);
  const isAdmin = useAuthStore((s) => s.userRole) === 'admin';

  // A 404 means the module is switched off: its routes are not mounted.
  const statusQ = useQuery({ queryKey: mcpKeys.status, queryFn: getMcpStatus, retry: false });
  const enabled = statusQ.data?.enabled === true;
  const draftsQ = useQuery({ queryKey: mcpKeys.drafts, queryFn: listPendingDrafts, enabled, retry: false });

  const endpoint = statusQ.data?.endpoint ?? defaultEndpoint(window.location.origin);
  const config = clientConfig(endpoint);

  const toggle = useMutation({
    mutationFn: (on: boolean) => setMcpEnabled(on),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['mcp-server'] }),
    onError: () => addToast({ type: 'error', title: t('mcpServer.saveFailed', { defaultValue: 'Could not save the change.' }) }),
  });

  const decide = useMutation({
    mutationFn: ({ id, decision }: { id: string; decision: 'accept' | 'reject' }) => decideDraft(id, decision),
    onSuccess: () => qc.invalidateQueries({ queryKey: mcpKeys.drafts }),
    onError: () => addToast({ type: 'error', title: t('mcpServer.saveFailed', { defaultValue: 'Could not save the change.' }) }),
  });

  const copy = async (text: string) => {
    if (await copyToClipboard(text)) {
      addToast({ type: 'success', title: t('mcpServer.copy', { defaultValue: 'Copy' }) });
    }
  };

  const drafts = draftsQ.data?.items ?? [];

  return (
    <Card padding="md" data-testid="developer-mcp">
      <div className="flex items-start gap-3">
        <div className="mt-0.5 rounded-lg bg-oe-blue/10 p-2 text-oe-blue">
          <Bot size={20} aria-hidden="true" />
        </div>
        <div className="min-w-0 flex-1">
          <h3 className="oe-section-title flex items-center gap-2">
            {t('mcpServer.title', { defaultValue: 'MCP server for AI agents' })}
            <Badge variant={enabled ? 'success' : 'neutral'}>
              <span data-testid="developer-mcp-state">
                {enabled ? t('mcpServer.on', { defaultValue: 'On' }) : t('mcpServer.off', { defaultValue: 'Off' })}
              </span>
            </Badge>
          </h3>
          <p className="mt-0.5 text-sm text-content-secondary">
            {t('mcpServer.subtitle', {
              defaultValue:
                'Connect any MCP client. Agents read with your permissions and can only leave drafts that a person accepts.',
            })}
          </p>
        </div>
        {isAdmin && !statusQ.isLoading && (
          <Button
            size="sm"
            variant={enabled ? 'secondary' : 'primary'}
            onClick={() => toggle.mutate(!enabled)}
            loading={toggle.isPending}
            data-testid="developer-mcp-toggle"
          >
            {enabled ? t('mcpServer.turnOff', { defaultValue: 'Turn off' }) : t('mcpServer.turnOn', { defaultValue: 'Turn on' })}
          </Button>
        )}
      </div>

      {!isAdmin && !enabled && (
        <p className="mt-3 text-sm text-content-tertiary">
          {t('mcpServer.adminOnly', { defaultValue: 'Only an administrator can turn the MCP server on or off.' })}
        </p>
      )}

      {enabled && (
        <div className="mt-4 space-y-4">
          <div>
            <div className="text-xs font-medium uppercase tracking-wide text-content-tertiary">
              {t('mcpServer.endpoint', { defaultValue: 'Endpoint' })}
            </div>
            <div className="mt-1 flex items-center gap-2">
              <code className="min-w-0 flex-1 truncate rounded-md bg-surface-secondary px-2 py-1 text-sm" data-testid="developer-mcp-endpoint">
                {endpoint}
              </code>
              <Button size="sm" variant="ghost" icon={<Copy size={14} />} onClick={() => copy(endpoint)}>
                {t('mcpServer.copy', { defaultValue: 'Copy' })}
              </Button>
            </div>
            <p className="mt-1 text-xs text-content-tertiary">
              {t('mcpServer.tokenHint', {
                defaultValue:
                  'Create an API key above and use it as the bearer token. Give the key only the scopes the agent needs.',
              })}
            </p>
          </div>

          <div>
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium uppercase tracking-wide text-content-tertiary">
                {t('mcpServer.config', { defaultValue: 'Client configuration' })}
              </span>
              <Button size="sm" variant="ghost" icon={<Copy size={14} />} onClick={() => copy(config)} data-testid="developer-mcp-copy-config">
                {t('mcpServer.copy', { defaultValue: 'Copy' })}
              </Button>
            </div>
            <pre className="mt-1 overflow-x-auto rounded-md bg-surface-secondary p-2 text-xs">{config}</pre>
            <p className="mt-1 text-xs text-content-tertiary">
              {t('mcpServer.tools', {
                defaultValue: 'Tools: {{count}}',
                count: statusQ.data?.tools.length ?? 0,
              })}
            </p>
          </div>

          <div>
            <div className="text-xs font-medium uppercase tracking-wide text-content-tertiary">
              {t('mcpServer.drafts', { defaultValue: 'AI drafts awaiting review' })}
            </div>
            {drafts.length === 0 ? (
              <p className="mt-1 text-sm text-content-tertiary" data-testid="developer-mcp-no-drafts">
                {t('mcpServer.noDrafts', { defaultValue: 'No drafts are waiting.' })}
              </p>
            ) : (
              <ul className="mt-1 divide-y divide-border-light">
                {drafts.map((d) => (
                  <li key={d.id} className="flex items-center gap-3 py-2" data-testid="developer-mcp-draft">
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-sm">{d.title}</div>
                      <div className="truncate text-xs text-content-tertiary">
                        {t('mcpServer.confidence', { defaultValue: 'Confidence {{value}}', value: d.confidence })}
                        {d.rationale ? ` · ${d.rationale}` : ''}
                      </div>
                    </div>
                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<X size={14} />}
                      onClick={() => decide.mutate({ id: d.id, decision: 'reject' })}
                    >
                      {t('mcpServer.reject', { defaultValue: 'Reject' })}
                    </Button>
                    <Button
                      size="sm"
                      icon={<Check size={14} />}
                      onClick={() => decide.mutate({ id: d.id, decision: 'accept' })}
                      data-testid="developer-mcp-accept"
                    >
                      {t('mcpServer.accept', { defaultValue: 'Accept' })}
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </Card>
  );
}
