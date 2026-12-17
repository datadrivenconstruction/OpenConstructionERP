// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// The DWG takeoff opens the one global chat, docked beside the page, bound to the
// open drawing: the drawing keeps 60%, the side panel gives way first.
import { existsSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { DWG_CHAT_OPEN_KEY, DWG_SIDE_PANEL_WIDTH, dwgChatDock, dwgChatState, readDwgChatOpen } from '../lib/dwgChatDock';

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

describe('dwgChatState', () => {
  it('reports units, hidden layers, the selection and BOQ links', () => {
    const state = dwgChatState({
      units: 'mm',
      layers: ['A-WALL', 'A-DOOR', 'S-GRID'],
      visibleLayers: new Set(['A-WALL', 'A-DOOR']),
      selected: [
        { type: 'LINE', layer: 'A-WALL' },
        { type: 'LINE', layer: 'A-WALL' },
        { type: 'INSERT', layer: 'A-DOOR' },
      ],
      annotations: [
        { measurement_value: 12.5, linked_boq_position_id: 'p1' },
        { measurement_value: 3, linked_boq_position_id: null },
        { measurement_value: null, linked_boq_position_id: null },
      ],
    });
    expect(state).toEqual({
      units: 'mm',
      layers_total: 3,
      layers_hidden: ['S-GRID'],
      selected_count: 3,
      selected_types: ['LINE', 'INSERT'],
      selected_layers: ['A-WALL', 'A-DOOR'],
      measurements_total: 2,
      measurements_linked_to_boq: 1,
    });
  });
  it('says the units are unknown and hides no layer before the layer list loads', () => {
    const state = dwgChatState({ units: null, layers: ['0'], visibleLayers: new Set(), selected: [], annotations: [] });
    expect(state.units).toBe('unknown');
    expect(state.layers_hidden).toEqual([]);
  });
});

describe('DWG takeoff page opens the global chat', () => {
  it('binds the drawing, its selection and live state, and maps its toolbar button to the dock', () => {
    expect(page).not.toMatch(/floating defaultOpen=\{false\}/);
    expect(page).toMatch(/kind: 'dwg',\s*id: selectedDrawingId,/);
    expect(page).toContain('selection: [...selectedEntityIds].slice(0, 50)');
    expect(page).toMatch(/open=\{showChat\}\s*onOpenChange=\{setShowChat\}\s*getState=\{\(\) =>\s*dwgChatState\(/);
    expect(page).toContain('data-testid="dwg-chat-toggle"');
    expect(page).toContain("onClick={() => setShowChat((v) => !v)}");
  });
  it('the side panel hides when the docked chat leaves the drawing too little room', () => {
    expect(page).toContain("chatDock.showLedger ? 'hidden md:flex' : 'hidden'");
    expect(page).toContain('ref={measureWorkspace}');
    expect(page).toMatch(/dwgChatDock\(\{\s*workspace: workspaceWidth,\s*chat: 0,/);
  });
});
