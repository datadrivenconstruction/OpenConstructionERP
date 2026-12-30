//! Records of several registers that speak of one event, and what people decided about them.

mod signals;

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet, VecDeque};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    stored::{Fraction, Id, failed},
    text::py_strip,
};
use serde::Serialize;

use crate::signals::{Traits, codes, moment, score, subject};

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("reconciliation.read"), rule: Rule::Shared };
    Module::new("reconciliation")
        .get(
            "thread",
            "/api/v1/reconciliation/projects/{project_id}/events/{event_key}/thread",
            of_project,
            State::On,
            thread,
        )
        .get(
            "record_links",
            "/api/v1/reconciliation/projects/{project_id}/record-links",
            of_project,
            State::On,
            record_links,
        )
}

/// A stored decision about two records.
#[derive(sqlx::FromRow)]
struct Decision {
    id: Id,
    left_type: String,
    left_id: String,
    right_type: String,
    right_id: String,
    relation: String,
    confidence: Fraction,
    status: String,
    created_by: Option<String>,
    tied: bool,
}

const DECISIONS: &str = "SELECT id, left_type, left_id, right_type, right_id, relation, \
    confidence::float8 AS confidence, status, created_by, count(*) OVER (PARTITION BY created_at) > 1 AS tied \
    FROM oe_record_link WHERE project_id = $1 ORDER BY created_at";

async fn decisions(ctx: &Ctx, project: &str) -> Result<Vec<Decision>, Stop> {
    sqlx::query_as(DECISIONS).bind(project).fetch_all(&ctx.pool).await.map_err(failed)
}

const SUBJECTS: &str = "SELECT 'correspondence', id, subject FROM oe_correspondence_correspondence \
    WHERE project_id = $1 \
    UNION ALL SELECT 'change_order', id, title FROM oe_changeorders_order WHERE project_id = $1 \
    UNION ALL SELECT 'notice', id, title FROM oe_variations_notice WHERE project_id = $1 \
    UNION ALL SELECT 'variation_request', id, title FROM oe_variations_request WHERE project_id = $1 \
    UNION ALL SELECT 'variation_order', id, title FROM oe_variations_order WHERE project_id = $1 \
    UNION ALL SELECT 'moc', id, title FROM oe_moc_entry WHERE project_id = $1";

#[derive(Serialize)]
struct Link<'a> {
    id: Id,
    project_id: &'a str,
    left_type: String,
    left_id: String,
    left_subject: Option<String>,
    right_type: String,
    right_id: String,
    right_subject: Option<String>,
    relation: String,
    confidence: Fraction,
    status: String,
    created_by: Option<String>,
}

async fn record_links(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let rows = decisions(&ctx, project).await?;
    if rows.iter().any(|row| row.tied) {
        return Err(Stop::Forward("decisions of one moment have no order"));
    }
    if rows.is_empty() {
        return Reply::json(&[(); 0]);
    }
    let named: Vec<(String, Id, String)> =
        sqlx::query_as(SUBJECTS).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let named: HashMap<(&str, &str), &str> =
        named.iter().map(|(kind, id, subject)| ((kind.as_str(), id.0.as_str()), subject.as_str())).collect();
    let subject = |kind: &str, id: &str| {
        named.get(&(kind, id)).filter(|subject| !subject.is_empty()).map(|subject| (*subject).to_owned())
    };
    let links: Vec<Link> = rows
        .into_iter()
        .map(|row| Link {
            id: row.id,
            project_id: project,
            left_subject: subject(&row.left_type, &row.left_id),
            right_subject: subject(&row.right_type, &row.right_id),
            left_type: row.left_type,
            left_id: row.left_id,
            right_type: row.right_type,
            right_id: row.right_id,
            relation: if row.relation.is_empty() { "same_event".to_owned() } else { row.relation },
            confidence: row.confidence,
            status: row.status,
            created_by: row.created_by,
        })
        .collect();
    Reply::json(&links)
}

/// One row of a register, in the shape all of them are compared in.
#[derive(sqlx::FromRow)]
struct Candidate {
    kind: String,
    id: Id,
    subject: String,
    body: Option<String>,
    party: Option<String>,
    at: Option<String>,
    code: Option<String>,
    other_code: Option<String>,
}

const CANDIDATES: &str = "SELECT 'correspondence' AS kind, id, subject, notes AS body, \
    NULLIF(from_contact_id, '') AS party, COALESCE(NULLIF(date_sent, ''), date_received) AS at, \
    reference_number AS code, linked_rfi_id AS other_code \
    FROM oe_correspondence_correspondence WHERE project_id = $1 \
    UNION ALL SELECT 'change_order', id, title, description, \
    COALESCE(NULLIF(ball_in_court, ''), NULLIF(submitted_by, '')), \
    COALESCE(NULLIF(submitted_at, ''), approved_at), code, NULL FROM oe_changeorders_order WHERE project_id = $1 \
    UNION ALL SELECT 'notice', id, title, description, \
    COALESCE(NULLIF(ball_in_court, ''), NULLIF(raised_by, '')), raised_at, code, NULL \
    FROM oe_variations_notice WHERE project_id = $1 \
    UNION ALL SELECT 'variation_request', id, title, description, \
    COALESCE(NULLIF(ball_in_court, ''), NULLIF(requested_by, '')), \
    COALESCE(NULLIF(submitted_at, ''), requested_at), code, NULL FROM oe_variations_request WHERE project_id = $1 \
    UNION ALL SELECT 'variation_order', id, title, NULL, \
    COALESCE(NULLIF(ball_in_court, ''), NULLIF(signed_by, '')), agreed_at, code, NULL \
    FROM oe_variations_order WHERE project_id = $1 \
    UNION ALL SELECT 'moc', id, title, description, \
    COALESCE(NULLIF(ball_in_court, ''), NULLIF(proposed_by, '')), \
    COALESCE(NULLIF(proposed_at, ''), decided_at), code, NULL FROM oe_moc_entry WHERE project_id = $1";

/// A record is named by its register and its id.
type End<'a> = (&'a str, &'a str);

impl Candidate {
    fn end(&self) -> End<'_> {
        (&self.kind, &self.id.0)
    }

    fn refs(&self) -> Vec<&str> {
        [&self.code, &self.other_code]
            .into_iter()
            .flatten()
            .map(|code| py_strip(code))
            .filter(|c| !c.is_empty())
            .collect()
    }

    fn traits(&self) -> Result<Traits, Stop> {
        let mut found = BTreeSet::new();
        for text in self.refs().into_iter().chain([self.subject.as_str(), self.body.as_deref().unwrap_or_default()]) {
            codes(text, &mut found)?;
        }
        Ok(Traits {
            codes: found,
            subject: subject(&self.subject),
            party: py_strip(self.party.as_deref().unwrap_or_default()).to_lowercase(),
            at: moment(self.at.as_deref().unwrap_or_default())?,
        })
    }
}

#[derive(Serialize)]
struct Entry<'a> {
    record_type: &'a str,
    record_id: &'a str,
    subject: &'a str,
    party: Option<&'a str>,
    occurred_at: Option<String>,
    refs: Vec<&'a str>,
    is_seed: bool,
}

#[derive(Serialize)]
struct Tie<'a> {
    link_id: Option<&'a str>,
    left_type: &'a str,
    left_id: &'a str,
    right_type: &'a str,
    right_id: &'a str,
    relation: &'static str,
    confidence: f64,
    reasons: Vec<&'static str>,
    status: &'a str,
}

#[derive(Serialize)]
struct Thread<'a> {
    project_id: &'a str,
    event_key: &'a str,
    seed_type: Option<&'a str>,
    seed_id: Option<&'a str>,
    records: Vec<Entry<'a>>,
    links: Vec<Tie<'a>>,
    confirmed_count: usize,
    rejected_count: usize,
}

/// What Python keeps a link by: both ends, the smaller one first.
fn key<'a>(one: End<'a>, other: End<'a>) -> (End<'a>, End<'a>) {
    if one <= other { (one, other) } else { (other, one) }
}

/// The records that can score high enough with one another: those sharing a code, or both the
/// subject and the party.
struct Neighbours<'a> {
    by_code: HashMap<&'a str, Vec<usize>>,
    by_subject: HashMap<(&'a str, &'a str), Vec<usize>>,
}

impl<'a> Neighbours<'a> {
    fn new(traits: &'a [Traits]) -> Self {
        let (mut by_code, mut by_subject) = (HashMap::<_, Vec<usize>>::new(), HashMap::<_, Vec<usize>>::new());
        for (at, record) in traits.iter().enumerate() {
            for code in &record.codes {
                by_code.entry(code.as_str()).or_default().push(at);
            }
            if !record.subject.is_empty() && !record.party.is_empty() {
                by_subject.entry((record.subject.as_str(), record.party.as_str())).or_default().push(at);
            }
        }
        Self { by_code, by_subject }
    }

    fn of(&self, record: &'a Traits) -> BTreeSet<usize> {
        let same_code = record.codes.iter().filter_map(|code| self.by_code.get(code.as_str()));
        let same_subject = self.by_subject.get(&(record.subject.as_str(), record.party.as_str()));
        same_code.chain(same_subject).flatten().copied().collect()
    }
}

/// The records an event is named by, and whether the key named one of them.
fn seeds(event: &str, candidates: &[Candidate], traits: &[Traits]) -> (Vec<usize>, bool) {
    if let Some(end) = event.split_once(':')
        && let Some(at) = candidates.iter().position(|candidate| candidate.end() == end)
    {
        return (vec![at], true);
    }
    let wanted = subject(event);
    let same = traits.iter().enumerate().filter(|(_, record)| !wanted.is_empty() && record.subject == wanted);
    (same.map(|(at, _)| at).collect(), false)
}

async fn thread(ctx: Ctx, _: Principal) -> Outcome {
    let (project, event) = (ctx.project()?, ctx.word("event_key")?);
    let candidates: Vec<Candidate> =
        sqlx::query_as(CANDIDATES).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let stored = decisions(&ctx, project).await?;
    let mut decided: BTreeMap<(End, End), &Decision> = BTreeMap::new();
    for row in &stored {
        let ends = key((&row.left_type, &row.left_id), (&row.right_type, &row.right_id));
        if decided.insert(ends, row).is_some_and(|earlier| earlier.tied && row.tied) {
            return Err(Stop::Forward("decisions of one moment about the same records"));
        }
    }
    let traits = candidates.iter().map(Candidate::traits).collect::<Result<Vec<_>, _>>()?;
    let neighbours = Neighbours::new(&traits);
    let (seeds, is_named) = seeds(event, &candidates, &traits);

    let mut inside: BTreeSet<usize> = seeds.iter().copied().collect();
    let mut open: VecDeque<usize> = seeds.iter().copied().collect();
    let mut links = Vec::new();
    while let Some(at) = open.pop_front() {
        for other in neighbours.of(&traits[at]) {
            if other == at {
                continue;
            }
            let ends = key(candidates[at].end(), candidates[other].end());
            let decision = decided.get(&ends);
            if decision.is_some_and(|row| row.status == "rejected") {
                continue;
            }
            let (confidence, reasons) = score(&traits[at], &traits[other])?;
            if confidence < 0.5 {
                continue;
            }
            if inside.insert(other) {
                open.push_back(other);
            }
            // Every record of the thread is opened once, so each pair comes by twice.
            if ends.0 == candidates[at].end() {
                links.push(Tie {
                    link_id: decision.map(|row| row.id.0.as_str()),
                    left_type: ends.0.0,
                    left_id: ends.0.1,
                    right_type: ends.1.0,
                    right_id: ends.1.1,
                    relation: "same_event",
                    confidence,
                    reasons,
                    status: decision.map_or("suggested", |row| row.status.as_str()),
                });
            }
        }
    }
    links.sort_by(|a, b| {
        let ends = (a.left_type, a.left_id, a.right_type, a.right_id);
        let other_ends = (b.left_type, b.left_id, b.right_type, b.right_id);
        b.confidence.total_cmp(&a.confidence).then_with(|| ends.cmp(&other_ends))
    });

    let mut records: Vec<Entry> = inside
        .iter()
        .map(|&at| Entry {
            record_type: &candidates[at].kind,
            record_id: &candidates[at].id.0,
            subject: &candidates[at].subject,
            party: candidates[at].party.as_deref(),
            occurred_at: traits[at].at.map(signals::Moment::written),
            refs: candidates[at].refs(),
            is_seed: seeds.contains(&at),
        })
        .collect();
    records.sort_by(|a, b| {
        let undated = a.occurred_at.is_none().cmp(&b.occurred_at.is_none());
        undated.then_with(|| {
            (&a.occurred_at, a.record_type, a.record_id).cmp(&(&b.occurred_at, b.record_type, b.record_id))
        })
    });

    let present: HashSet<End> = inside.iter().map(|&at| candidates[at].end()).collect();
    let is_cut = |(ends, row): &(&(End, End), &&Decision)| {
        row.status == "rejected" && present.contains(&ends.0) && present.contains(&ends.1)
    };
    let seed = event.split_once(':').filter(|_| is_named);
    Reply::json(&Thread {
        project_id: project,
        event_key: event,
        seed_type: seed.map(|(kind, _)| kind),
        seed_id: seed.map(|(_, id)| id),
        records,
        confirmed_count: links.iter().filter(|link| link.status == "confirmed").count(),
        rejected_count: decided.iter().filter(is_cut).count(),
        links,
    })
}
