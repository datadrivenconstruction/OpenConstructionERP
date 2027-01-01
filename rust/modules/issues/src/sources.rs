//! Where the issues of a project come from: one list out of the registers of fourteen modules.

use oe_core::{Ctx, Principal, Stop, moment, stored::failed, text};
use sqlx::AssertSqlSafe;
use time::Date;

/// Rows read of one source. A longer register loses its oldest rows, and the answer says so.
const MOST: usize = 2000;
const NONE: &str = "NULL::text";

/// How a module writes the urgency of a record.
enum Urgency {
    /// In one of the usual words.
    Words,
    /// In words of its own; what is not in the list is the last.
    Listed(&'static [(&'static str, &'static str)], &'static str),
}

/// One source. All but the lists are SQL on the record `x`.
pub struct Source {
    pub key: &'static str,
    permission: &'static str,
    from: &'static str,
    project: &'static str,
    /// More conditions on the records.
    only: &'static str,
    /// The records that are no issue, sorted out after the limit.
    keep: &'static str,
    /// The states that are not closed and what the list calls them.
    open: &'static [(&'static str, &'static str)],
    /// Set where a record in another state is no issue at all.
    closed: &'static [&'static str],
    status: &'static str,
    /// Which records are not closed.
    unfinished: &'static str,
    raw: Option<&'static str>,
    /// The title is the first of these four that is not blank.
    title: &'static str,
    /// A long text of which the first line counts.
    line: &'static str,
    number: &'static str,
    last: &'static str,
    reference: &'static str,
    urgency: Urgency,
    priority: &'static str,
    assignee: &'static str,
    raised_by: &'static str,
    due: &'static str,
    due_else: &'static str,
    created: &'static str,
    /// When it was closed, as a text the module keeps.
    told: &'static str,
    closed_at: &'static str,
    document: Option<&'static str>,
    version: &'static str,
    location: &'static str,
    link: &'static str,
}

const PLAIN: Source = Source {
    key: "",
    permission: "",
    from: "",
    project: "x.project_id",
    only: "true",
    keep: "true",
    open: &[],
    closed: &[],
    status: "x.status",
    unfinished: "x.status = ANY($2)",
    raw: None,
    title: NONE,
    line: NONE,
    number: NONE,
    last: NONE,
    reference: NONE,
    urgency: Urgency::Words,
    priority: NONE,
    assignee: NONE,
    raised_by: "x.created_by",
    due: NONE,
    due_else: NONE,
    created: moment!("x.created_at"),
    told: NONE,
    closed_at: moment!("x.updated_at"),
    document: None,
    version: NONE,
    location: NONE,
    link: NONE,
};

const DUE: &str = "to_char(x.due_date, 'YYYY-MM-DD')";

/// In the order the list names them.
pub static SOURCES: [Source; 14] = [
    Source {
        key: "punch",
        permission: "punchlist.read",
        from: "oe_punchlist_item x",
        open: &[("open", "open"), ("in_progress", "in_progress"), ("resolved", "resolved")],
        title: "x.title",
        last: "'Punch item'",
        priority: "x.priority",
        assignee: "x.assigned_to",
        // A day at midnight of another zone is read by Python alone.
        due: "CASE WHEN extract(epoch FROM x.due_date) % 86400 <> 0 \
              AND extract(epoch FROM x.due_date) % 900 = 0 THEN 'unsure' \
              ELSE to_char(x.due_date AT TIME ZONE 'UTC', 'YYYY-MM-DD') END",
        closed_at: moment!("coalesce(x.verified_at, x.resolved_at, x.updated_at)"),
        document: Some("x.document_id"),
        version: "x.file_version_id",
        location: "coalesce(nullif(btrim(x.area), ''), x.asset_label)",
        link: "'/punchlist?highlight=' || x.id",
        ..PLAIN
    },
    Source {
        key: "ncr",
        permission: "ncr.read",
        from: "oe_ncr_ncr x",
        open: &[
            ("identified", "open"),
            ("under_review", "in_progress"),
            ("corrective_action", "in_progress"),
            ("verification", "resolved"),
        ],
        title: "x.title",
        last: "'NCR-' || x.ncr_number",
        reference: "x.ncr_number",
        urgency: Urgency::Listed(
            &[("critical", "critical"), ("major", "high"), ("minor", "medium"), ("observation", "low")],
            "medium",
        ),
        priority: "x.severity",
        due: DUE,
        closed_at: moment!("coalesce(x.verified_at, x.updated_at)"),
        document: Some("x.document_id"),
        version: "x.file_version_id",
        location: "x.location_description",
        link: "'/ncr?highlight=' || x.id",
        ..PLAIN
    },
    Source {
        key: "rfi",
        permission: "rfi.read",
        from: "oe_rfi_rfi x",
        open: &[("draft", "open"), ("open", "open"), ("answered", "resolved")],
        title: "x.subject",
        number: "x.rfi_number",
        last: "'RFI'",
        reference: "x.rfi_number",
        priority: "x.priority",
        assignee: "coalesce(x.ball_in_court, x.assigned_to)",
        raised_by: "x.raised_by",
        due: "x.response_due_date",
        due_else: "x.date_required",
        told: "x.responded_at",
        document: Some("x.document_id"),
        version: "x.file_version_id",
        link: "'/rfi/' || x.id",
        ..PLAIN
    },
    Source {
        key: "clash",
        permission: "clash.read",
        from: "oe_clash_issue x",
        open: &[("new", "open"), ("persisted", "open"), ("active", "open"), ("reviewed", "in_progress")],
        title: "x.server_assigned_id",
        number: "CASE jsonb_typeof(x.tags::jsonb) WHEN 'array' THEN x.tags::jsonb ->> 0 END",
        last: "'Clash ' || left(x.signature_hash, 8)",
        reference: "x.server_assigned_id",
        priority: "x.priority",
        assignee: "x.assignee_id",
        raised_by: NONE,
        due: DUE,
        link: "'/clash?run=' || x.last_seen_run_id",
        ..PLAIN
    },
    Source {
        key: "bcf",
        permission: "bcf.read",
        from: "oe_bcf_topic x",
        status: "x.topic_status",
        unfinished: "lower(x.topic_status) NOT IN ('closed', 'done', 'completed')",
        raw: Some("coalesce(nullif(x.topic_status, ''), 'open')"),
        title: "x.title",
        last: "'Topic ' || left(x.guid, 8)",
        reference: "x.topic_index::text",
        priority: "x.priority",
        assignee: "x.assigned_to",
        raised_by: "coalesce(nullif(btrim(x.created_by), ''), x.creation_author)",
        due: "to_char(x.due_date AT TIME ZONE 'UTC', 'YYYY-MM-DD')",
        created: moment!("coalesce(x.creation_date, x.created_at)"),
        closed_at: moment!("coalesce(x.modified_date, x.updated_at)"),
        link: "'/bcf?topic=' || x.id",
        ..PLAIN
    },
    Source {
        key: "inspection",
        permission: "inspections.read",
        from: "oe_inspections_inspection x",
        only: "(x.status = 'failed' OR x.result IN ('fail', 'partial'))",
        open: &[("open", "open")],
        // A non-conformance that names the inspection takes it over.
        status: "CASE WHEN x.status = 'cancelled' OR EXISTS (SELECT 1 FROM oe_ncr_ncr n \
                 WHERE n.project_id = $1 AND n.linked_inspection_id = x.id) THEN 'closed' ELSE 'open' END",
        unfinished: "true",
        raw: Some("coalesce(nullif(x.result, ''), x.status)"),
        title: "x.title",
        number: "x.inspection_number",
        last: "'Inspection'",
        reference: "x.inspection_number",
        priority: "CASE WHEN x.result = 'fail' OR x.status = 'failed' THEN 'high' ELSE 'medium' END",
        assignee: "x.inspector_id",
        location: "x.location",
        link: "'/inspections?highlight=' || x.id",
        ..PLAIN
    },
    Source {
        key: "supervision",
        permission: "site_supervision.read",
        from: "oe_site_supervision_entry x",
        only: "x.category <> 'conformance'",
        open: &[("open", "open"), ("refused_motivated", "in_progress"), ("addressed", "resolved")],
        line: "x.observation",
        last: "'Remark ' || x.ordinal",
        reference: "x.ordinal",
        priority: "CASE WHEN x.category IN ('deviation', 'motivated_refusal') THEN 'high' ELSE 'medium' END",
        due: "x.structured_fields::jsonb ->> 'due_date'",
        closed_at: moment!("coalesce(x.resolved_at, x.updated_at)"),
        location: "x.structured_fields::jsonb ->> 'location'",
        link: "'/site-supervision?visit=' || x.visit_id",
        ..PLAIN
    },
    Source {
        key: "task",
        permission: "tasks.read",
        from: "oe_tasks_task x",
        // A private task is seen by who wrote it and who does it.
        only: "x.task_type IN ('topic', 'issue') AND (NOT x.is_private OR x.created_by = $4 OR x.responsible_id = $4)",
        open: &[("draft", "open"), ("open", "open"), ("in_progress", "in_progress")],
        title: "x.title",
        last: "'Task'",
        urgency: Urgency::Listed(
            &[("urgent", "critical"), ("high", "high"), ("normal", "medium"), ("low", "low")],
            "none",
        ),
        priority: "x.priority",
        assignee: "x.responsible_id",
        due: "x.due_date",
        link: "'/tasks?id=' || x.id",
        ..PLAIN
    },
    Source {
        key: "defect",
        permission: "defects_liability.read",
        from: "oe_dlp_defect x",
        only: "x.punchlist_id IS NULL AND x.ncr_id IS NULL",
        open: &[("open", "open"), ("rectifying", "in_progress"), ("rectified", "resolved")],
        line: "x.description",
        number: "x.reference",
        last: "'Defect'",
        reference: "x.reference",
        urgency: Urgency::Listed(&[("critical", "critical"), ("major", "high"), ("minor", "medium")], "medium"),
        priority: "x.severity",
        assignee: "x.responsible_party",
        due: DUE,
        created: concat!(
            "coalesce(to_char(x.raised_date, 'YYYY-MM-DD') || 'T00:00:00Z', ",
            moment!("x.created_at"),
            ")"
        ),
        closed_at: concat!(
            "coalesce(to_char(x.rectified_date, 'YYYY-MM-DD') || 'T00:00:00Z', ",
            moment!("x.updated_at"),
            ")"
        ),
        link: "'/defects-liability?highlight=' || x.id",
        ..PLAIN
    },
    Source {
        key: "commissioning",
        permission: "commissioning.read",
        from: "oe_commissioning_issue x JOIN oe_commissioning_system s ON s.id = x.system_id",
        project: "s.project_id",
        open: &[("open", "open")],
        line: "x.description",
        last: "'Commissioning issue'",
        priority: "x.severity",
        raised_by: "x.raised_by",
        told: "x.closed_at",
        location: "s.name",
        link: "'/commissioning?system=' || x.system_id",
        ..PLAIN
    },
    Source {
        key: "neighbour",
        permission: "site_logistics.read",
        from: "oe_site_logistics_neighbour_issue x",
        open: &[("received", "open"), ("acknowledged", "in_progress"), ("action_taken", "resolved")],
        status: "x.state",
        unfinished: "x.state = ANY($2)",
        line: "x.description",
        last: "'Neighbour complaint: ' || x.kind",
        priority: "CASE WHEN x.overdue_notified_on IS NULL THEN 'medium' ELSE 'high' END",
        assignee: "x.owner_user_id",
        raised_by: NONE,
        due: "CASE WHEN x.state = 'received' THEN to_char(x.response_due, 'YYYY-MM-DD') END",
        location: "coalesce(nullif(x.location::jsonb ->> 'label', ''), x.location::jsonb ->> 'address')",
        link: "'/site-logistics?neighbourIssue=' || x.id",
        ..PLAIN
    },
    Source {
        key: "markup",
        permission: "markups.read",
        from: "oe_markups_markup x",
        keep: "coalesce(x.assignee_id IS NOT NULL OR x.type = 'cloud' OR x.label ~ '\\S' OR x.text ~ '\\S', false)",
        open: &[("active", "open")],
        title: "x.label",
        line: "x.text",
        last: "upper(left(coalesce(nullif(x.type, ''), 'markup'), 1)) \
               || lower(substr(coalesce(nullif(x.type, ''), 'markup'), 2)) || ' call-out'",
        assignee: "x.assignee_id",
        raised_by: "coalesce(nullif(btrim(x.author_id), ''), x.created_by)",
        document: Some("x.document_id"),
        version: "x.file_version_id",
        location: "CASE WHEN x.page <> 0 THEN 'p. ' || x.page END",
        link: "CASE WHEN x.document_id <> '' THEN '/markups?openDoc=' || x.document_id || '&page=' || x.page \
               ELSE '/markups' END",
        ..PLAIN
    },
    Source {
        key: "opening",
        permission: "openings.read",
        from: "oe_openings_request x",
        open: &[
            ("draft", "open"),
            ("rejected", "open"),
            ("submitted", "in_progress"),
            ("under_review", "in_progress"),
            ("approved", "resolved"),
            ("approved_with_changes", "resolved"),
            ("built", "resolved"),
        ],
        title: "x.title",
        number: "x.number",
        last: "'Opening request'",
        reference: "x.number",
        priority: "CASE WHEN x.firestop_required OR x.fire_rating_required ~ '\\S' THEN 'high' ELSE 'medium' END",
        assignee: "x.reviewer_id",
        due: DUE,
        closed_at: moment!("coalesce(x.verified_at, x.decided_at, x.updated_at)"),
        document: Some("x.document_id"),
        location: "concat_ws(' / ', nullif(btrim(x.level), ''), nullif(btrim(x.host_element_name), ''))",
        link: "'/openings/' || x.id",
        ..PLAIN
    },
    Source {
        key: "site_notice",
        permission: "site_notices.read",
        from: "oe_site_notices_notice x",
        open: &[("issued", "open"), ("escalated", "in_progress"), ("responded", "in_progress")],
        // A draft was given to nobody yet.
        closed: &["closed", "withdrawn"],
        title: "x.subject",
        number: "x.notice_number",
        last: "'Site notice'",
        reference: "x.notice_number",
        priority: "CASE WHEN x.kind = 'stop_work_order' THEN 'critical' WHEN x.status = 'escalated' \
                   OR x.response_due_date < (now() AT TIME ZONE 'UTC')::date THEN 'high' ELSE 'medium' END",
        assignee: "CASE jsonb_typeof(x.recipient_user_ids::jsonb) WHEN 'array' \
                   THEN x.recipient_user_ids::jsonb ->> 0 END",
        raised_by: "coalesce(nullif(btrim(x.issued_by), ''), x.created_by)",
        due: "to_char(x.response_due_date, 'YYYY-MM-DD')",
        created: moment!("coalesce(x.issued_at, x.created_at)"),
        closed_at: moment!("coalesce(x.closed_at, x.updated_at)"),
        document: Some("x.document_id"),
        location: "(SELECT r.location FROM oe_site_notices_remark r WHERE r.notice_id = x.id AND r.location <> '' \
                   ORDER BY r.ordinal LIMIT 1)",
        link: "'/site-notices/' || x.id",
        ..PLAIN
    },
];

impl Source {
    /// `$1` project, `$2` the states asked for, `$3` the document, `$4` who asks.
    fn sql(&self) -> String {
        let text = |sql: &str, name: &str| format!("({sql})::text AS {name}");
        let columns = [
            text("x.id", "id"),
            format!("({}) AS keep", self.keep),
            text(self.status, "status"),
            text(self.raw.unwrap_or(self.status), "raw"),
            text(self.title, "title"),
            text(self.line, "line"),
            text(self.number, "number"),
            text(self.last, "last"),
            text(self.reference, "reference"),
            text(self.priority, "priority"),
            text(self.assignee, "assignee"),
            text(self.raised_by, "raised_by"),
            text(self.due, "due"),
            text(self.due_else, "due_else"),
            text(self.created, "created"),
            text(self.told, "told"),
            text(self.closed_at, "closed_at"),
            text(self.document.unwrap_or(NONE), "document_id"),
            text(self.version, "file_version_id"),
            text(self.location, "location"),
            text(self.link, "link"),
        ];
        format!(
            "SELECT {} FROM {} WHERE {} = $1 AND {} AND ($2::text[] IS NULL OR {}) \
             AND ($3::text IS NULL OR {} = $3) AND $4::text IS NOT NULL ORDER BY x.created_at DESC LIMIT {MOST}",
            columns.join(", "),
            self.from,
            self.project,
            self.only,
            self.unfinished,
            self.document.unwrap_or(NONE),
        )
    }

    fn states(&self, closed_too: bool) -> Option<Vec<&'static str>> {
        if closed_too && self.closed.is_empty() {
            return None;
        }
        let shut = if closed_too { self.closed } else { &[] };
        Some(self.open.iter().map(|(state, _)| *state).chain(shut.iter().copied()).collect())
    }

    fn bucket(&self, status: &str) -> &'static str {
        if self.key == "bcf" {
            return topic(status);
        }
        self.open.iter().find(|(state, _)| *state == status).map_or("closed", |(_, bucket)| bucket)
    }

    fn urgency(&self, word: Option<&str>) -> &'static str {
        match &self.urgency {
            Urgency::Words => usual(word.unwrap_or_default()),
            Urgency::Listed(words, other) => {
                words.iter().find(|(name, _)| Some(*name) == word).map_or(*other, |(_, rank)| rank)
            }
        }
    }
}

/// The state of a topic, which any program may have named.
fn topic(status: &str) -> &'static str {
    match text::py_strip(status).to_lowercase().as_str() {
        "closed" | "done" | "completed" => "closed",
        "resolved" | "fixed" => "resolved",
        "assigned" | "in progress" | "in_progress" | "inprogress" => "in_progress",
        _ => "open",
    }
}

fn usual(word: &str) -> &'static str {
    match text::py_strip(word).to_lowercase().as_str() {
        "critical" | "blocker" => "critical",
        "high" | "major" | "urgent" => "high",
        "medium" | "normal" => "medium",
        "low" | "minor" => "low",
        _ => "none",
    }
}

#[derive(sqlx::FromRow)]
struct Found {
    id: String,
    keep: bool,
    status: String,
    raw: String,
    title: Option<String>,
    line: Option<String>,
    number: Option<String>,
    last: String,
    reference: Option<String>,
    priority: Option<String>,
    assignee: Option<String>,
    raised_by: Option<String>,
    due: Option<String>,
    due_else: Option<String>,
    created: Option<String>,
    told: Option<String>,
    closed_at: Option<String>,
    document_id: Option<String>,
    file_version_id: Option<String>,
    location: Option<String>,
    link: String,
}

/// A moment as the answer writes it, and in microseconds to count with.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Instant {
    pub text: String,
    pub micros: i64,
}

/// One issue of any source.
pub struct Issue {
    pub source: &'static str,
    /// The source and the id of the record.
    pub id: String,
    pub raw_id: String,
    pub title: String,
    pub reference: Option<String>,
    pub status: &'static str,
    pub raw_status: String,
    pub priority: &'static str,
    pub assignee: Option<String>,
    pub raised_by: Option<String>,
    pub due: Option<Date>,
    pub created: Option<Instant>,
    pub closed: Option<Instant>,
    pub document_id: Option<String>,
    pub file_version_id: Option<String>,
    pub location: Option<String>,
    pub link: String,
}

fn clean(text: Option<String>) -> Option<String> {
    let text = text?;
    let bare = text::py_strip(&text);
    (!bare.is_empty()).then(|| bare.to_owned())
}

/// The day a stored text begins with, if it begins with one.
fn day_of(stored: Option<&str>) -> Result<Option<Date>, Stop> {
    const OTHER: Stop = Stop::Forward("a day in a form that Python reads");
    let Some(stored) = stored else { return Ok(None) };
    let start: String = stored.chars().take(10).collect();
    if let Some(day) = text::day(&start) {
        return Ok(Some(day));
    }
    let dated = start.len() >= 8 && start.bytes().take(4).all(|b| b.is_ascii_digit());
    let other = dated && (start.contains('W') || start.bytes().all(|b| b.is_ascii_digit()));
    if other || stored == "unsure" { Err(OTHER) } else { Ok(None) }
}

/// A moment in the forms the platform writes. One without a zone is meant in UTC.
fn instant(stored: &str) -> Result<Option<Instant>, Stop> {
    const OTHER: Stop = Stop::Forward("a moment in a form that Python reads");
    if stored.is_empty() {
        return Ok(None);
    }
    let Some(day) = stored.get(..10).and_then(text::day) else {
        return if stored.starts_with(|c: char| c.is_ascii_digit()) { Err(OTHER) } else { Ok(None) };
    };
    let rest = &stored[10..];
    let clock = rest.strip_suffix('Z').or_else(|| rest.strip_suffix("+00:00")).unwrap_or(rest);
    let clock = if clock.is_empty() && rest.is_empty() { "T00:00:00" } else { clock };
    let (whole, part) = clock.split_once('.').unwrap_or((clock, "000000"));
    let digits = |text: &str| text.bytes().all(|b| b.is_ascii_digit());
    let form = whole.bytes().enumerate().all(|(at, b)| match at {
        0 => b == b'T' || b == b' ',
        3 | 6 => b == b':',
        _ => b.is_ascii_digit(),
    });
    if whole.len() != 9 || !form || part.len() != 6 || !digits(part) {
        return Err(OTHER);
    }
    let number = |text: &str| text.parse::<i64>().map_err(|_| OTHER);
    let (hours, minutes, seconds) = (number(&whole[1..3])?, number(&whole[4..6])?, number(&whole[7..9])?);
    if hours > 23 || minutes > 59 || seconds > 59 {
        return Err(OTHER);
    }
    let micros = ((i64::from(day.to_julian_day()) * 24 + hours) * 60 + minutes) * 60 + seconds;
    let fraction = if part == "000000" { String::new() } else { format!(".{part}") };
    Ok(Some(Instant { text: format!("{day}T{}{fraction}Z", &whole[1..]), micros: micros * 1_000_000 + number(part)? }))
}

fn issue(source: &Source, row: Found) -> Result<Issue, Stop> {
    let status = source.bucket(&row.status);
    let line = clean(row.line).map(|text| text.split('\n').next().unwrap_or_default().chars().take(200).collect());
    let due = match day_of(row.due.as_deref())? {
        Some(day) => Some(day),
        None => day_of(row.due_else.as_deref())?,
    };
    let closed = if status == "closed" {
        let told = instant(row.told.as_deref().unwrap_or_default())?;
        if told.is_some() { told } else { instant(row.closed_at.as_deref().unwrap_or_default())? }
    } else {
        None
    };
    Ok(Issue {
        source: source.key,
        id: format!("{}:{}", source.key, row.id),
        raw_id: row.id,
        title: clean(row.title).or(line).or_else(|| clean(row.number)).unwrap_or(row.last),
        reference: clean(row.reference),
        status,
        raw_status: row.raw,
        priority: source.urgency(row.priority.as_deref()),
        assignee: clean(row.assignee),
        raised_by: clean(row.raised_by),
        due,
        created: instant(row.created.as_deref().unwrap_or_default())?,
        closed,
        document_id: clean(row.document_id),
        file_version_id: clean(row.file_version_id),
        location: clean(row.location),
        link: row.link,
    })
}

/// What became of a source: its name, its state and whether it was cut.
pub type Came = (&'static str, &'static str, bool);

/// The issues of the sources asked for that the reader may see.
pub async fn collect(
    ctx: &Ctx,
    user: &Principal,
    project: &str,
    wanted: &[&str],
    document: Option<&str>,
    closed_too: bool,
) -> Result<(Vec<Issue>, Vec<Came>), Stop> {
    let (mut issues, mut came) = (Vec::new(), Vec::new());
    for source in SOURCES.iter().filter(|source| wanted.is_empty() || wanted.contains(&source.key)) {
        if !ctx.holds(user, source.permission)? {
            came.push((source.key, "disabled", false));
            continue;
        }
        if document.is_some() && source.document.is_none() {
            came.push((source.key, "ok", false));
            continue;
        }
        let rows: Vec<Found> = sqlx::query_as(AssertSqlSafe(source.sql()))
            .bind(project)
            .bind(source.states(closed_too))
            .bind(document)
            .bind(&user.id)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
        let before = issues.len();
        for row in rows.into_iter().filter(|row| row.keep) {
            let found = issue(source, row)?;
            if closed_too || found.status != "closed" {
                issues.push(found);
            }
        }
        came.push((source.key, "ok", issues.len() - before >= MOST));
    }
    hide(ctx, user, project, &mut issues).await?;
    Ok((issues, came))
}

/// Takes out what hangs on a document the reader may not see: work in progress of another company.
async fn hide(ctx: &Ctx, user: &Principal, project: &str, issues: &mut Vec<Issue>) -> Result<(), Stop> {
    let mut linked: Vec<String> = issues.iter().filter_map(|issue| issue.document_id.clone()).collect();
    if linked.is_empty() {
        return Ok(());
    }
    linked.sort_unstable();
    linked.dedup();
    let seen: Vec<String> = sqlx::query_scalar(
        "SELECT w.id FROM unnest($3::text[]) AS w(id) \
         WHERE EXISTS (SELECT 1 FROM oe_users_user u WHERE u.id = $2 AND u.role = 'admin') \
            OR EXISTS (SELECT 1 FROM oe_projects_project p WHERE p.id = $1 AND p.owner_id = $2) \
            OR EXISTS (SELECT 1 FROM oe_documents_document d WHERE d.project_id = $1 AND d.id = w.id \
               AND (d.owner_org_id IS NULL \
                 OR (coalesce(d.cde_state, '') <> 'wip' AND d.id NOT IN (SELECT r.document_id FROM oe_cde_revision r \
                     JOIN oe_cde_container c ON c.id = r.container_id \
                     WHERE c.cde_state = 'wip' AND r.document_id IS NOT NULL)) \
                 OR d.owner_org_id IN (SELECT o.id FROM oe_cde_project_org o \
                     JOIN oe_teams_membership m ON m.team_id = o.team_id \
                     WHERE o.project_id = $1 AND o.status IN ('invited', 'active') AND m.user_id = $2)))",
    )
    .bind(project)
    .bind(&user.id)
    .bind(linked)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    issues.retain(|issue| issue.document_id.as_ref().is_none_or(|id| seen.contains(id)));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn days_and_moments() {
        let day = |text: &str| day_of(Some(text)).map(|day| day.map(|day| day.to_string()));
        assert_eq!(day("2026-05-01T10:00").ok(), Some(Some("2026-05-01".to_owned())));
        assert_eq!(day("soon").ok(), Some(None));
        assert_eq!(day("").ok(), Some(None));
        assert!(day("20260501").is_err() && day("2026-W01-1").is_err() && day("unsure").is_err());
        let at = |text: &str| instant(text).map(|at| at.map(|at| at.text));
        assert_eq!(at("2026-05-01T10:00:00.120000+00:00").ok(), Some(Some("2026-05-01T10:00:00.120000Z".to_owned())));
        assert_eq!(at("2026-05-01").ok(), Some(Some("2026-05-01T00:00:00Z".to_owned())));
        assert_eq!(at("n/a").ok(), Some(None));
        assert!(at("2026-05-01T10:00:00+02:00").is_err() && at("2026-05-01Z").is_err());
        let micros = |text: &str| instant(text).ok().flatten().map(|at| at.micros);
        assert_eq!(
            micros("2026-05-02T00:00:00Z").zip(micros("2026-05-01T00:00:00Z")).map(|(a, b)| a - b),
            Some(86_400_000_000)
        );
    }

    #[test]
    fn states_and_ranks() {
        assert_eq!((topic(" Done "), topic("In Progress"), topic("new")), ("closed", "in_progress", "open"));
        assert_eq!((usual("Blocker"), usual("major"), usual("x")), ("critical", "high", "none"));
        let of = |key: &str| SOURCES.iter().find(|source| source.key == key).unwrap();
        assert_eq!((of("ncr").urgency(Some("other")), of("task").urgency(None)), ("medium", "none"));
        assert_eq!((of("punch").bucket("resolved"), of("punch").bucket("verified")), ("resolved", "closed"));
        assert!(of("punch").states(true).is_none());
        assert_eq!(of("site_notice").states(true).map(|states| states.len()), Some(5));
    }
}
