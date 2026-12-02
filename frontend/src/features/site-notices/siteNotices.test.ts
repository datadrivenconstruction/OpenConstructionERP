import { describe, expect, it } from 'vitest';
import { mapSiteNotice } from '../issues/issueSources';
import { problemKey, type Notice } from './api';

function notice(over: Partial<Notice> = {}): Notice {
  return {
    id: 'n1',
    project_id: 'p1',
    notice_number: 'SI-0001',
    kind: 'site_instruction',
    preset: 'ISO',
    language: 'en',
    status: 'issued',
    subject: 'Fire stopping',
    recipient_name: 'Builder Ltd',
    recipient_email: null,
    sender_name: 'Inspector',
    require_photo_evidence: true,
    response_due_date: '2026-12-10',
    issued_at: '2026-12-01T10:00:00Z',
    document_id: 'd1',
    docx_document_id: 'd2',
    cde_container_id: null,
    transmittal_id: null,
    response_text: null,
    escalation_level: 0,
    closed_at: null,
    created_at: '2026-12-01T09:00:00Z',
    updated_at: '2026-12-01T09:00:00Z',
    is_overdue: false,
    open_remarks: 1,
    remarks: [],
    ...over,
  };
}

describe('mapSiteNotice', () => {
  it('maps a live notice onto the issue hub', () => {
    const m = mapSiteNotice(notice());
    expect(m).toMatchObject({
      id: 'site_notice:n1',
      source: 'site_notice',
      title: 'SI-0001 Fire stopping',
      status: 'open',
      priority: 'medium',
      assignee: 'Builder Ltd',
      dueDate: '2026-12-10',
      deepLink: '/site-notices/n1',
    });
  });

  it('ranks stop-work orders critical and overdue or escalated notices high', () => {
    expect(mapSiteNotice(notice({ kind: 'stop_work_order' }))?.priority).toBe('critical');
    expect(mapSiteNotice(notice({ is_overdue: true }))?.priority).toBe('high');
    expect(mapSiteNotice(notice({ status: 'escalated' }))?.priority).toBe('high');
    expect(mapSiteNotice(notice({ status: 'responded' }))?.status).toBe('in_progress');
  });

  it('leaves drafts, closed and withdrawn notices out', () => {
    for (const status of ['draft', 'closed', 'withdrawn'] as const) {
      expect(mapSiteNotice(notice({ status }))).toBeNull();
    }
  });
});

describe('problemKey', () => {
  it('gives every issue blocker a translatable message', () => {
    expect(problemKey({ code: 'no_recipient' }).key).toBe('site_notices.problem.no_recipient');
    expect(problemKey({ code: 'missing_field', field: 'norm_ref', remark: 1 }).def).toMatch(/preset/);
  });
});
