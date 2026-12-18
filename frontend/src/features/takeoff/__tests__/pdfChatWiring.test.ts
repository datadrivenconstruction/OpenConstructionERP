// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// The PDF takeoff opens the one global chat, docked beside the page and bound to
// the open document; its live state (page, scale, measurements) goes with every message.
import { existsSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { pdfChatState } from '@/modules/pdf-takeoff/pdfChatState';

const srcRoot = [resolve(process.cwd(), 'src'), resolve(process.cwd(), 'frontend/src')].find((p) =>
  existsSync(join(p, 'modules/pdf-takeoff/TakeoffViewerModule.tsx')),
) as string;
const page = readFileSync(join(srcRoot, 'modules/pdf-takeoff/TakeoffViewerModule.tsx'), 'utf8');

describe('pdfChatState', () => {
  it('counts measurements on the page and linked to the BOQ, leaving annotations out', () => {
    const state = pdfChatState({
      page: 2,
      pageCount: 5,
      isCalibrated: true,
      unit: 'm',
      scaleLabel: '1:100',
      displayUnits: 'metric',
      measurements: [
        { page: 2, type: 'area', linkedPositionId: 'p1' },
        { page: 2, type: 'distance' },
        { page: 3, type: 'area', linkedPositionId: 'p2' },
        { page: 2, type: 'cloud' },
      ],
    });
    expect(state).toEqual({
      page: 2,
      page_count: 5,
      calibrated: true,
      unit: 'm',
      scale: '1:100',
      display_units: 'metric',
      measurements_total: 3,
      measurements_on_page: 2,
      measurements_linked_to_boq: 2,
      measurement_types_on_page: ['area', 'distance'],
    });
  });
});

describe('PDF takeoff page opens the global chat', () => {
  it('binds the document and maps its AI Chat button to the dock', () => {
    expect(page).toMatch(/kind: 'pdf', id: documentId, page: currentPage, title: fileName \?\? undefined/);
    expect(page).toMatch(/open=\{showChat\}\s*onOpenChange=\{setShowChat\}\s*getState=\{\(\) =>\s*pdfChatState\(/);
    expect(page).toContain('data-testid="chat-toggle"');
    expect(page).not.toContain('floating={chatDock.floatChat}');
  });
  it('the measurements panel gives way when the docked chat leaves the drawing too little room', () => {
    expect(page).toMatch(/dockLayout\(\{\s*workspace: workspaceWidth,\s*ledger: 340,\s*chat: 0,/);
    expect(page).toContain("!chatDock.showLedger && 'hidden'");
  });
});
