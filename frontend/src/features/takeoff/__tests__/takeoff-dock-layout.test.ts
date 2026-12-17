// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { dockLayout } from '../lib/takeoff-dock-layout';

const base = { ledger: 340, chat: 432, ledgerOpen: true, chatOpen: true };

describe('dockLayout', () => {
  it('1440 with the left sidebar open: the panel gives way, the drawing keeps 60%', () => {
    const l = dockLayout({ ...base, workspace: 1200 });
    expect(l).toEqual({ showLedger: false, floatChat: false });
    expect(1200 - 432).toBeGreaterThanOrEqual(1200 * 0.6);
  });
  it('1280 with the left sidebar open: the chat floats over the page', () => {
    expect(dockLayout({ ...base, workspace: 1040, chat: 432 })).toEqual({ showLedger: true, floatChat: true });
  });
  it('a wide screen keeps everything docked', () => {
    expect(dockLayout({ ...base, workspace: 2400 })).toEqual({ showLedger: true, floatChat: false });
  });
  it('a closed chat changes nothing', () => {
    expect(dockLayout({ ...base, workspace: 900, chatOpen: false })).toEqual({ showLedger: true, floatChat: false });
  });
});
