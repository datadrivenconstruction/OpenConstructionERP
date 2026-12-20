// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The system-status dots on the dashboard told healthy, offline and failing
// services apart by colour alone. Each dot now carries its state as text.

import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';

import { StatusDot } from '../DashboardPage';

describe('StatusDot', () => {
  it.each([
    ['healthy', 'Online'],
    ['connected', 'Online'],
    ['offline', 'Offline'],
    ['error', 'Error'],
  ])('names the %s state as %s', (status, label) => {
    render(<StatusDot status={status} />);
    expect(screen.getByRole('img', { name: label })).toHaveAttribute('title', label);
  });
});
