import { describe, expect, it } from 'vitest';
import { createHash } from 'node:crypto';
import schema from './web-bridge.schema.json';

/**
 * The bridge schema is the editor's (OpenConstructionDesign tools/web/web-bridge.schema.json). This copy is
 * editor commit 66d146b plus the optional AI chat fields (open.ai.chat/model, ai_request chat/models + request,
 * ai_result.reply) plus the hosted title row (open.ui, command, state) of the editor branch feat/web-hosted-bar, plus
 * the chat's ERP fields of the editor branch fix/web-ai-g2 (open.erp, erp_query, erp_result, create_revision,
 * ai_setup, ai_result.reply.usage.cost). Changing the copy means syncing it with the editor's
 * file and updating this pin in the same commit.
 */
const PINNED = '285d63671453eca4e8fbc68b47a6067e51bf7a59e39781ae109abf05d7baaf19';

describe('web-bridge schema copy', () => {
  it('matches the pinned editor version', () => {
    const digest = createHash('sha256').update(JSON.stringify(schema)).digest('hex');
    expect(digest).toBe(PINNED);
  });
});
