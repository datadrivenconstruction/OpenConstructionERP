import { describe, expect, it } from 'vitest';
import { createHash } from 'node:crypto';
import schema from './web-bridge.schema.json';

/**
 * The bridge schema is the editor's (OpenConstructionDesign tools/web/web-bridge.schema.json). This copy is
 * editor commit 66d146b plus the optional AI chat fields (open.ai.chat/model, ai_request chat/models + request,
 * ai_result.reply) the editor adopts in the same release. Changing the copy means syncing it with the editor's
 * file and updating this pin in the same commit.
 */
const PINNED = '4337e1ef822a7a4dd493bf398890040d9902d1ee259e353a80100ea15767e68a';

describe('web-bridge schema copy', () => {
  it('matches the pinned editor version', () => {
    const digest = createHash('sha256').update(JSON.stringify(schema)).digest('hex');
    expect(digest).toBe(PINNED);
  });
});
