import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

import { PortalBrandHeader } from '../PortalBrandHeader';
import { logoForTheme, useBrandingStore } from '@/stores/useBrandingStore';
import { useThemeStore } from '@/stores/useThemeStore';

const LIGHT = 'data:image/png;base64,bGlnaHQ=';
const DARK = 'data:image/png;base64,ZGFyaw==';

describe('logoForTheme', () => {
  it('uses the dark variant only in dark mode and only when one is set', () => {
    expect(logoForTheme(LIGHT, DARK, true)).toBe(DARK);
    expect(logoForTheme(LIGHT, DARK, false)).toBe(LIGHT);
    expect(logoForTheme(LIGHT, null, true)).toBe(LIGHT);
    expect(logoForTheme(null, null, true)).toBeNull();
  });
});

describe('PortalBrandHeader theme', () => {
  beforeEach(() => {
    useBrandingStore.setState({
      mode: 'logo',
      logoDataUrl: LIGHT,
      companyName: 'Builder Co',
      options: { logoDarkDataUrl: DARK, showLogoEdit: false, showCompanyName: false, showCommunityLinks: true },
      hydrateFromServer: async () => {},
    });
  });

  it('draws the main logo in light mode', () => {
    useThemeStore.setState({ resolved: 'light' });
    render(<PortalBrandHeader />);
    expect(screen.getByRole('img').getAttribute('src')).toBe(LIGHT);
  });

  it('draws the dark variant in dark mode', () => {
    useThemeStore.setState({ resolved: 'dark' });
    render(<PortalBrandHeader />);
    expect(screen.getByRole('img').getAttribute('src')).toBe(DARK);
  });
});
