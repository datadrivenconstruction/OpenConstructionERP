//! Where deadlines are kept: one entry for each register, in the words of its table.

use std::fmt::Write;

/// How a register stores the day something is due.
#[derive(Clone, Copy, PartialEq)]
pub enum Due {
    /// A text somebody or something wrote.
    Text,
    Day,
    /// A moment, of which the day in UTC counts.
    Moment,
    /// A moment that stands for a day of the calendar. One at another full quarter of an hour
    /// than midnight in UTC may be midnight where the Python server runs.
    CalendarDay,
}

#[derive(Clone, Copy, PartialEq)]
pub enum Title {
    AsStored,
    /// The first 200 characters without blank ends, or `other_title` when nothing is left.
    Cut,
    /// Both titles, joined with a dash.
    Joined,
}

#[derive(Clone, Copy, PartialEq)]
pub enum Owner {
    AsStored,
    /// The first of the two columns that carries an id.
    FirstId,
}

pub struct Source {
    pub module: &'static str,
    pub entity: &'static str,
    /// The table as `t`, and what is joined to it.
    from: &'static str,
    /// Which rows are open, `$1` being the project.
    open: &'static str,
    due: &'static str,
    pub due_kind: Due,
    title: &'static str,
    other_title: &'static str,
    pub title_kind: Title,
    reference: &'static str,
    owner: &'static str,
    other_owner: &'static str,
    pub owner_kind: Owner,
    status: &'static str,
    /// Statuses that are over in any mix of capitals.
    pub over: &'static [&'static str],
    /// An address that ends in `=` or `/` is followed by the linked id.
    pub url: &'static str,
    pub url_end: &'static str,
    link: &'static str,
    /// Days between the stored day and the deadline: a fixed lag, and a JSON value.
    lag: &'static str,
    pub window: &'static str,
}

const PLAIN: Source = Source {
    module: "",
    entity: "",
    from: "",
    open: "",
    due: "t.due_date",
    due_kind: Due::Text,
    title: "t.title",
    other_title: "NULL",
    title_kind: Title::AsStored,
    reference: "NULL",
    owner: "NULL",
    other_owner: "NULL",
    owner_kind: Owner::AsStored,
    status: "t.status",
    over: &[],
    url: "",
    url_end: "",
    link: "NULL",
    lag: "NULL",
    window: "NULL",
};

/// The module under which every module of the builder reports.
pub const BUILT: &str = "built_modules";

pub const SOURCES: [Source; 21] = [
    Source {
        module: "correspondence",
        entity: "correspondence",
        from: "oe_correspondence_correspondence t",
        open: "t.project_id = $1 AND t.status NOT IN ('responded', 'closed')",
        due: "t.response_required_by",
        title: "t.subject",
        reference: "t.reference_number",
        owner: "t.created_by",
        url: "/correspondence",
        ..PLAIN
    },
    Source {
        module: "qms_ncr_action",
        entity: "qms_ncr_action",
        from: "oe_qms_ncr_action t JOIN oe_qms_ncr n ON n.id = t.ncr_id",
        open: "n.project_id = $1 AND t.status NOT IN ('done', 'cancelled')",
        title: "t.description",
        other_title: "'NCR corrective action'",
        title_kind: Title::Cut,
        owner: "NULLIF(t.responsible_user_id, '')",
        url: "/ncr?highlight=",
        link: "t.ncr_id",
        ..PLAIN
    },
    Source {
        module: "punchlist",
        entity: "punch_item",
        from: "oe_punchlist_item t",
        open: "t.project_id = $1 AND t.status NOT IN ('closed', 'verified')",
        due_kind: Due::CalendarDay,
        owner: "t.assigned_to",
        url: "/punchlist?highlight=",
        link: "t.id",
        ..PLAIN
    },
    Source {
        module: "openings",
        entity: "opening_request",
        from: "oe_openings_request t",
        open: "t.project_id = $1 AND t.status IN ('submitted', 'under_review')",
        due_kind: Due::Day,
        title: "t.number || ' ' || t.title",
        owner: "t.reviewer_id",
        url: "/openings/",
        link: "t.id",
        ..PLAIN
    },
    Source {
        module: "site_notices",
        entity: "site_notice_remark",
        from: "oe_site_notices_remark t JOIN oe_site_notices_notice n ON n.id = t.notice_id",
        open: "n.project_id = $1 AND n.status IN ('issued', 'responded', 'escalated') AND t.status = 'open'",
        due_kind: Due::Day,
        title: "COALESCE(n.notice_number, 'None') || ' #' || t.ordinal || ': ' || left(t.description, 120)",
        owner: "n.issued_by",
        url: "/site-notices?highlight=",
        link: "n.id",
        ..PLAIN
    },
    Source {
        module: "rfi",
        entity: "rfi",
        from: "oe_rfi_rfi t",
        open: "t.project_id = $1 AND t.status NOT IN ('answered', 'closed', 'void')",
        due: "t.response_due_date",
        title: "t.subject",
        reference: "t.rfi_number",
        owner: "t.assigned_to",
        other_owner: "t.ball_in_court",
        owner_kind: Owner::FirstId,
        url: "/rfi/",
        link: "t.id",
        ..PLAIN
    },
    Source {
        module: "submittals",
        entity: "submittal",
        from: "oe_submittals_submittal t",
        open: "t.project_id = $1 AND t.status NOT IN ('approved', 'approved_as_noted', 'rejected', 'closed')",
        due: "t.date_required",
        reference: "t.submittal_number",
        owner: "t.reviewer_id",
        other_owner: "t.ball_in_court",
        owner_kind: Owner::FirstId,
        url: "/submittals",
        ..PLAIN
    },
    Source {
        module: "variations",
        entity: "variation_request",
        from: "oe_variations_request t",
        open: "t.project_id = $1 AND t.status NOT IN ('approved', 'rejected', 'converted_to_vo')",
        due: "t.response_due_date",
        title: "COALESCE(NULLIF(t.title, ''), t.code)",
        reference: "t.code",
        owner: "t.ball_in_court",
        owner_kind: Owner::FirstId,
        url: "/variations",
        ..PLAIN
    },
    Source {
        module: "temporary_works",
        entity: "temporary_works_item",
        from: "oe_temp_works_item t",
        open: "t.project_id = $1 AND t.status NOT IN ('design_checked', 'approved_to_load', 'loaded', 'in_use', \
               'approved_to_strike', 'struck', 'removed')",
        due: "t.design_due_date",
        due_kind: Due::Day,
        owner: "t.twc_user_id",
        owner_kind: Owner::FirstId,
        url: "/temporary-works",
        ..PLAIN
    },
    Source {
        module: "temporary_works_permit",
        entity: "temporary_works_permit",
        from: "oe_temp_works_permit t",
        open: "t.project_id = $1 AND t.status NOT IN ('draft', 'expired', 'closed')",
        due: "t.valid_to",
        due_kind: Due::Day,
        title: "t.permit_number || ' (' || t.permit_type || ')'",
        url: "/temporary-works",
        ..PLAIN
    },
    Source {
        module: "defects_liability",
        entity: "dlp_defect",
        from: "oe_dlp_defect t",
        open: "t.project_id = $1 AND t.status NOT IN ('rectified', 'rejected', 'closed')",
        due_kind: Due::Day,
        title: "t.description",
        other_title: "t.reference",
        title_kind: Title::Cut,
        url: "/defects-liability",
        ..PLAIN
    },
    Source {
        module: "inspections",
        entity: "quality_inspection",
        from: "oe_inspections_inspection t",
        open: "t.project_id = $1 AND t.status NOT IN ('completed', 'failed', 'cancelled')",
        due: "t.inspection_date",
        owner: "t.inspector_id",
        owner_kind: Owner::FirstId,
        url: "/inspections?highlight=",
        link: "t.id",
        ..PLAIN
    },
    Source {
        module: "ncr",
        entity: "ncr",
        from: "oe_ncr_ncr t",
        open: "t.project_id = $1 AND t.status NOT IN ('closed', 'void')",
        due_kind: Due::Day,
        reference: "t.ncr_number",
        owner: "NULLIF(t.created_by, '')",
        over: &["closed", "void"],
        url: "/ncr?highlight=",
        link: "t.id",
        ..PLAIN
    },
    Source {
        module: "clash",
        entity: "clash_issue",
        from: "oe_clash_issue t",
        open: "t.project_id = $1 AND t.status NOT IN ('resolved', 'ignored', 'archived')",
        due_kind: Due::Day,
        title: "COALESCE(NULLIF(t.server_assigned_id, ''), 'Clash ' || left(t.signature_hash, 8))",
        owner: "NULLIF(t.assignee_id, '')",
        over: &["resolved", "ignored", "archived"],
        url: "/clash?run=",
        link: "t.last_seen_run_id",
        ..PLAIN
    },
    Source {
        module: "bcf",
        entity: "bcf_topic",
        from: "oe_bcf_topic t",
        open: "t.project_id = $1 \
               AND lower(t.topic_status) NOT IN ('closed', 'done', 'completed', 'resolved', 'fixed')",
        due_kind: Due::Moment,
        title: "COALESCE(NULLIF(t.title, ''), 'Topic ' || left(t.guid, 8))",
        owner: "t.assigned_to",
        owner_kind: Owner::FirstId,
        status: "COALESCE(NULLIF(t.topic_status, ''), 'Open')",
        over: &["closed", "done", "completed", "resolved", "fixed"],
        url: "/bcf?topic=",
        link: "t.id",
        ..PLAIN
    },
    Source {
        module: "issue_tasks",
        entity: "task",
        from: "oe_tasks_task t",
        open: "t.project_id = $1 AND t.task_type IN ('topic', 'issue') AND t.status NOT IN ('completed', 'cancelled')",
        title: "CASE WHEN t.is_private THEN '' ELSE t.title END",
        owner: "COALESCE(NULLIF(t.responsible_id, ''), NULLIF(t.created_by, ''))",
        over: &["completed", "cancelled"],
        url: "/tasks?id=",
        link: "t.id",
        ..PLAIN
    },
    Source {
        module: "compliance_docs",
        entity: "compliance_doc",
        from: "oe_compliance_docs_doc t",
        open: "t.project_id = $1 AND t.status NOT IN ('cancelled', 'void')",
        due: "t.expires_at",
        due_kind: Due::Day,
        title: "t.name",
        owner: "t.created_by",
        owner_kind: Owner::FirstId,
        url: "/projects/",
        url_end: "?tab=compliance",
        link: "t.project_id",
        ..PLAIN
    },
    Source {
        module: "bid_management",
        entity: "bid_package",
        from: "oe_bid_management_package t",
        open: "t.project_id = $1 AND t.legacy_source IS NULL AND t.status NOT IN ('closed', 'cancelled', 'awarded')",
        due: "t.submission_deadline",
        title: "COALESCE(NULLIF(t.title, ''), t.code)",
        owner: "t.created_by",
        owner_kind: Owner::FirstId,
        url: "/bid-management",
        ..PLAIN
    },
    Source {
        module: "signing",
        entity: "signing_session",
        from: "oe_signing_session t",
        open: "t.project_id = $1 AND t.status NOT IN ('fully_signed', 'declined', 'expired')",
        due: "t.expires_at",
        due_kind: Due::Moment,
        title: "t.document_ref",
        title_kind: Title::Cut,
        owner: "t.created_by",
        owner_kind: Owner::FirstId,
        url: "/signing",
        ..PLAIN
    },
    Source {
        module: "contracts_payment_plan_claim",
        entity: "contract_milestone",
        from: "oe_contracts_milestone t JOIN oe_contracts_contract c ON c.id = t.contract_id",
        open: "c.project_id = $1 AND t.status = 'reached' AND c.status = 'active' \
               AND NOT EXISTS (SELECT 1 FROM oe_contracts_progress_claim p \
               WHERE p.milestone_id = t.id AND p.status <> 'rejected')",
        due: "t.reached_at",
        title: "c.code",
        other_title: "COALESCE(NULLIF(t.name, ''), t.code)",
        title_kind: Title::Joined,
        url: "/contracts?highlight=",
        link: "t.contract_id",
        lag: "t.lag_days",
        window: "COALESCE(c.terms::jsonb -> 'payment_plan' -> 'claim_within_days', 'null')",
        ..PLAIN
    },
    Source {
        module: "contracts_payment_plan",
        entity: "contract_milestone",
        from: "oe_contracts_milestone t JOIN oe_contracts_contract c ON c.id = t.contract_id",
        open: "c.project_id = $1 AND t.status IN ('reached', 'invoiced') AND c.status IN ('active', 'completed')",
        due: "t.forecast_due_date",
        title: "c.code",
        other_title: "COALESCE(NULLIF(t.name, ''), t.code)",
        title_kind: Title::Joined,
        url: "/contracts?highlight=",
        link: "t.contract_id",
        ..PLAIN
    },
];

/// How many rows Python reads of each register, the earliest first.
pub const CAP: i64 = 500;

/// One query over the registers, each with one row more than Python reads.
pub fn query(asked: &[(usize, &Source)]) -> String {
    let mut sql = String::with_capacity(1024 * asked.len());
    for (number, source) in asked {
        let Source { from, open, due, title, other_title, reference, owner, other_owner, status, link, lag, .. } =
            source;
        let day = match source.due_kind {
            Due::Text => (*due).to_owned(),
            Due::Day => format!("{due}::text"),
            Due::Moment => format!("to_char({due} AT TIME ZONE 'UTC', 'YYYY-MM-DD')"),
            Due::CalendarDay => format!(
                "CASE WHEN extract(epoch FROM {due}) % 900 = 0 AND extract(epoch FROM {due}) % 86400 <> 0 \
                 THEN '?' ELSE to_char({due} AT TIME ZONE 'UTC', 'YYYY-MM-DD') END"
            ),
        };
        let and = if sql.is_empty() { "" } else { " UNION ALL " };
        // Writing to a text cannot fail.
        let _ = write!(
            sql,
            "{and}(SELECT {number}::int8 AS source, t.id::text AS id, ({title})::text AS title, \
             ({other_title})::text AS other_title, ({reference})::text AS reference, ({owner})::text AS owner, \
             ({other_owner})::text AS other_owner, ({status})::text AS status, {day} AS due, {due}::text AS sorted, \
             ({link})::text AS link, ({lag})::int8 AS lag, ({})::text AS claim_window \
             FROM {from} WHERE {open} AND {due} IS NOT NULL ORDER BY {due} LIMIT {})",
            source.window,
            CAP + 1,
        );
    }
    sql
}
