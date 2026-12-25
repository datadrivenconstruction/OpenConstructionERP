// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { afterEach, describe, expect, it, vi } from 'vitest';
import { passkeysSupported } from '../passkey';

describe('passkeysSupported', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('offers passkeys on a domain name and never on an IP address', () => {
    vi.stubGlobal('PublicKeyCredential', class {});
    vi.stubGlobal('navigator', { credentials: {} });
    expect(passkeysSupported('erp.example.com')).toBe(true);
    expect(passkeysSupported('localhost')).toBe(true);
    expect(passkeysSupported('127.0.0.1')).toBe(false);
    expect(passkeysSupported('[::1]')).toBe(false);
  });
});
