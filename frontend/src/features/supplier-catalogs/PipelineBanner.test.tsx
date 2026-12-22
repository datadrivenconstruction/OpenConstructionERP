// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// <PipelineBanner />: the current stage is plain text, the other stages with a route are links.

import { describe, it, expect, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { PipelineBanner } from './PipelineBanner';

afterEach(cleanup);

describe('PipelineBanner', () => {
  it('links every stage that has a route except the current one', () => {
    render(
      <MemoryRouter>
        <PipelineBanner
          intro="Pick a vendor, then order."
          steps={[
            { label: 'Vendors', current: true, to: '/supplier-catalogs' },
            { label: 'Procurement', to: '/procurement' },
            { label: 'Costs' },
          ]}
        />
      </MemoryRouter>,
    );
    expect(screen.getByText('Pick a vendor, then order.')).toBeTruthy();
    expect(screen.getByText('Procurement').closest('a')?.getAttribute('href')).toBe('/procurement');
    expect(screen.getByText('Vendors').closest('a')).toBeNull();
    expect(screen.getByText('Costs').closest('a')).toBeNull();
  });
});
