// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Settings, Developer: API keys, signed webhooks, and the MCP server for AI agents. */
import { ApiKeysCard } from './developer/ApiKeysCard';
import { McpServerCard } from './developer/McpServerCard';
import { WebhooksCard } from './developer/WebhooksCard';

export default function DeveloperTab() {
  return (
    <div className="space-y-6">
      <ApiKeysCard />
      <WebhooksCard />
      <McpServerCard />
    </div>
  );
}
