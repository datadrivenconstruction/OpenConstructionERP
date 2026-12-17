import { describe, expect, it } from 'vitest';
import { communityUrl, problemReportUrl, sanitizeErrorMessage, sanitizeRoute } from './community';
import { APP_VERSION } from './version';

describe('communityUrl', () => {
  it('deep-links the composer for a topic type', () => {
    expect(communityUrl('question')).toBe('https://openconstructionerp.com/community?type=question&product=erp#ask');
    expect(communityUrl('idea')).toContain('type=idea');
  });
  it('opens all topics without a type', () => {
    expect(communityUrl()).toBe('https://openconstructionerp.com/community?product=erp');
  });
});

describe('sanitizeRoute', () => {
  it('drops ids, query and hash', () => {
    expect(sanitizeRoute('/projects/3f2b8c1e-9a4d-4b7e-8c21-0f1e2d3c4b5a/boq/42?tab=x#row')).toBe(
      '/projects/:id/boq/:id',
    );
  });
  it('masks emails, file names and long tokens in segments', () => {
    expect(sanitizeRoute('/users/jane.doe@example.com')).toBe('/users/:id');
    expect(sanitizeRoute('/files/My%20Tender%20Plan.pdf')).toBe('/files/:id');
    expect(sanitizeRoute('/share/AbCdEfGhIjKlMnOpQrStUvWx')).toBe('/share/:id');
    expect(sanitizeRoute('/settings')).toBe('/settings');
  });
});

describe('sanitizeErrorMessage', () => {
  it('masks emails, urls, quoted values, ids and long numbers', () => {
    const out = sanitizeErrorMessage(
      'Failed for jane@site.com at https://x.io/a?token=1 on "Client Tower B" id 3f2b8c1e-9a4d-4b7e-8c21-0f1e2d3c4b5a invoice 123456',
    );
    expect(out).not.toMatch(/jane|x\.io|token|Client Tower|3f2b8c1e|123456/);
    expect(out).toContain('[email]');
    expect(out).toContain('[url]');
  });
  it('truncates to the limit with an ellipsis', () => {
    const out = sanitizeErrorMessage('word '.repeat(200), 50);
    expect(out.length).toBeLessThanOrEqual(50);
    expect(out.endsWith('…')).toBe(true);
  });
});

describe('problemReportUrl', () => {
  it('prefills a bug with version, route shape and masked error only', () => {
    const url = new URL(
      problemReportUrl({
        pathname: '/projects/123/import?file=secret.xlsx',
        message: 'Parse error in "Budget Smith 2026.xlsx" for bob@corp.com',
        context: 'Import',
      }),
    );
    expect(url.origin + url.pathname).toBe('https://openconstructionerp.com/community');
    expect(url.hash).toBe('#ask');
    expect(url.searchParams.get('type')).toBe('bug');
    expect(url.searchParams.get('product')).toBe('erp');
    const title = url.searchParams.get('title') ?? '';
    const details = url.searchParams.get('details') ?? '';
    expect(title.startsWith('Import: Parse error')).toBe(true);
    expect(title.length).toBeLessThanOrEqual(120);
    expect(details).toContain(`App version: ${APP_VERSION}`);
    expect(details).toContain('Page: /projects/:id/import');
    expect(url.href).not.toMatch(/secret|Smith|bob|corp\.com|123\b/);
  });
  it('falls back to the route when there is no message', () => {
    const url = new URL(problemReportUrl({ pathname: '/boq' }));
    expect(url.searchParams.get('title')).toBe('Error on /boq');
    expect(url.searchParams.get('details')).not.toContain('Error:');
  });
});
