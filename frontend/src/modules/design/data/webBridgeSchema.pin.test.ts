import { describe, expect, it } from 'vitest';
import { createHash } from 'node:crypto';
import schema from './web-bridge.schema.json';

/**
 * The bridge schema is the editor's (OpenConstructionDesign tools/web/web-bridge.schema.json). This copy is
 * editor commit 66d146b plus the optional AI chat fields (open.ai.chat/model, ai_request chat/models + request,
 * ai_result.reply) plus the hosted title row (open.ui, command, state), equal to the editor branch
 * feat/web-hosted-bar. Changing the copy means syncing it with the editor's
 * file and updating this pin in the same commit.
 */
const PINNED = 'cb1fc500fb2bd0cefd227902940b5c73b3eeb5bc9ec92380c82e53a1fd656256';

describe('web-bridge schema copy', () => {
  it('matches the pinned editor version', () => {
    const digest = createHash('sha256').update(JSON.stringify(schema)).digest('hex');
    expect(digest).toBe(PINNED);
  });
});
