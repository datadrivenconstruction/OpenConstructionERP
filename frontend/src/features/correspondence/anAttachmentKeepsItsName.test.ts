// An attachment is stored under a server-owned prefix followed by the name the
// sender gave it; the list shows that name, and an older upload without one
// still shows its stored name.

import { describe, it, expect } from 'vitest';

import { attachmentDisplayName } from './api';

describe('attachmentDisplayName', () => {
  it('shows the sender file name kept after the stored prefix', () => {
    const path = 'correspondence/attachments/3f2a7c1e-0b9d-4e55-8a61-2c4d9e0f1a2b_1a2b3c4d__Письмо подрядчику.pdf';
    expect(attachmentDisplayName(path)).toBe('Письмо подрядчику.pdf');
  });

  it('falls back to the stored name for an older upload', () => {
    const path = 'correspondence/attachments/3f2a7c1e-0b9d-4e55-8a61-2c4d9e0f1a2b_1a2b3c4d.pdf';
    expect(attachmentDisplayName(path)).toBe('3f2a7c1e-0b9d-4e55-8a61-2c4d9e0f1a2b_1a2b3c4d.pdf');
  });
});
