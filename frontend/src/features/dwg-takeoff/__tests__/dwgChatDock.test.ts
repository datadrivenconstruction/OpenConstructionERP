// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// The document chat on the DWG takeoff docks beside the drawing like the PDF
// takeoff: the drawing keeps 60%, the side panel gives way first.
import { existsSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { DWG_CHAT_OPEN_KEY, DWG_SIDE_PANEL_WIDTH, dwgChatDock, readDwgChatOpen } from '../lib/dwgChatDock';

const srcRoot = [resolve(process.cwd(), 'src'), resolve(process.cwd(), 'frontend/src')].find((p) =>
  existsSync(join(p, 'features/dwg-takeoff/DwgTakeoffPage.tsx')),
) as string;
const page = readFileSync(join(srcRoot, 'features/dwg-takeoff/DwgTakeoffPage.tsx'), 'utf8');

describe('dwgChatDock', () => {
  const base = { chat: 432, panelOpen: true, chatOpen: true };

  it('a wide screen keeps drawing, panel and chat side by side', () => {
    expect(dwgChatDock({ ...base, workspace: 2400 })).toEqual({ showLedger: true, floatChat: false });
  });
  it('1440 with the sidebar open: the panel gives way, the drawing keeps 60%', () => {
    const workspace = 1200;
    expect(workspace - DWG_SIDE_PANEL_WIDTH - 432).toBeLessThan(workspace * 0.6);
    expect(dwgChatDock({ ...base, workspace })).toEqual({ showLedger: false, floatChat: false });
  });
  it('a narrow workspace floats the chat over the page', () => {
    expect(dwgChatDock({ ...base, workspace: 1000 })).toEqual({ showLedger: true, floatChat: true });
  });
  it('a closed chat leaves the panel where it was', () => {
    expect(dwgChatDock({ ...base, workspace: 900, chatOpen: false })).toEqual({ showLedger: true, floatChat: false });
  });
});

describe('readDwgChatOpen', () => {
  afterEach(() => localStorage.removeItem(DWG_CHAT_OPEN_KEY));
  it('is closed until the person opened it', () => {
    expect(readDwgChatOpen()).toBe(false);
    localStorage.setItem(DWG_CHAT_OPEN_KEY, 'true');
    expect(readDwgChatOpen()).toBe(true);
  });
});

describe('DWG takeoff page mounts the chat docked', () => {
  it('is controlled by the toolbar button, not a floating edge tab', () => {
    expect(page).not.toMatch(/floating defaultOpen=\{false\}/);
    expect(page).toMatch(/kind: 'dwg', id: selectedDrawingId \}\}\s*open=\{showChat\}\s*onOpenChange=\{setShowChat\}\s*floating=\{chatDock\.floatChat\}/);
    expect(page).toContain('data-testid="dwg-chat-toggle"');
    expect(page).toContain("onClick={() => setShowChat((v) => !v)}");
  });
  it('the side panel hides when the chat needs its room', () => {
    expect(page).toContain("chatDock.showLedger ? 'hidden md:flex' : 'hidden'");
    expect(page).toContain('ref={measureWorkspace}');
  });
});
