import { describe, expect, it } from 'vitest';

import { adminGuide } from './adminGuide';
import { canViewAuditLog } from './auditAccess';
import en from './locales/en';

const locales = import.meta.glob<{ default: { translation: Record<string, string> } }>('./locales/*.ts', {
  eager: true,
});

const KEYS = ['admin_audit_log.intro_body', 'guide.admin.access.body', 'guide.admin.intro'];

describe('audit log access text', () => {
  it('names administrators, which is who the server answers', () => {
    expect(canViewAuditLog('manager')).toBe(false);
    for (const key of KEYS) {
      const text = (en.translation as Record<string, string>)[key]!;
      expect(text).toMatch(/administrators/i);
      expect(text).not.toMatch(/manager/i);
    }
  });

  it('keeps the guide defaults equal to the English overlay', () => {
    const strings = en.translation as Record<string, string>;
    expect(adminGuide.introDefault).toBe(strings['guide.admin.intro']);
    const access = adminGuide.sections.find((s) => s.bodyKey === 'guide.admin.access.body');
    expect(access?.bodyDefault).toBe(strings['guide.admin.access.body']);
  });

  it('replaces the three strings in every language that has a file', () => {
    for (const [path, mod] of Object.entries(locales)) {
      // pt-BR and the regional Spanish bundles carry no guide of their own.
      if (/(pt-BR|es-(CL|CO|MX))\.ts$/.test(path)) continue;
      expect(Object.keys(mod.default.translation).sort(), path).toEqual(KEYS);
    }
  });
});
