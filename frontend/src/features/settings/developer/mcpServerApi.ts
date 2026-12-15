// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Wire types and calls for Settings, Developer: the MCP server card. */
import { apiGet, apiPost } from '@/shared/lib/api';

export const MCP_MODULE = 'oe_mcp_server';

export interface McpTool {
  name: string;
  title: string;
  read_only: boolean;
  description: string;
}

export interface McpStatus {
  enabled: boolean;
  endpoint: string;
  transport: string;
  auth: string[];
  protocol_version: string;
  tools: McpTool[];
  resources: string[];
  prompts: string[];
}

export interface McpDraft {
  id: string;
  project_id: string;
  kind: 'boq_position' | 'rfi' | 'note';
  status: 'pending' | 'accepted' | 'rejected';
  title: string;
  confidence: string;
  rationale: string;
  client_name: string;
  created_at: string | null;
}

export const mcpKeys = {
  status: ['mcp-server', 'status'] as const,
  drafts: ['mcp-server', 'drafts', 'pending'] as const,
};

export const getMcpStatus = () => apiGet<McpStatus>('/v1/mcp-server/status');

export const listPendingDrafts = () =>
  apiGet<{ items: McpDraft[]; total: number }>('/v1/mcp-server/drafts?status=pending&limit=20');

export const decideDraft = (id: string, decision: 'accept' | 'reject') =>
  apiPost<McpDraft>(`/v1/mcp-server/drafts/${id}/${decision}`);

export const setMcpEnabled = (enabled: boolean) =>
  apiPost<{ name: string; status: string }>(`/v1/modules/${MCP_MODULE}/${enabled ? 'enable' : 'disable'}`);

/** Generic MCP client configuration: the remote endpoint with a bearer key. */
export function clientConfig(endpoint: string): string {
  return JSON.stringify(
    {
      mcpServers: {
        openconstructionerp: {
          type: 'http',
          url: endpoint,
          headers: { Authorization: 'Bearer oe_YOUR_API_KEY' },
        },
      },
    },
    null,
    2,
  );
}

/** Endpoint for this browser origin when the server cannot be asked (module off). */
export function defaultEndpoint(origin: string): string {
  return `${origin.replace(/\/$/, '')}/mcp`;
}
