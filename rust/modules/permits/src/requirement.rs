//! The requirements of a roadmap as they stand, and the change of one.

use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Reply, Stop, Update, Written,
    body::{day, flag, id, one_of, stripped},
    catalogues::Named,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::Date;

use crate::{
    Page,
    applications::{Needed, edges, needs},
    caller, conditions, guards, register,
    requirements::unframed,
    types::types,
};

const REFUSED: Stop = Stop::Forward("a change of a requirement Python refuses");

/// `requirement_out`
#[derive(Serialize, FromRow)]
struct Requirement {
    id: Id,
    project_id: Id,
    permit_type_code: String,
    title: String,
    applicable: bool,
    applicability_rationale: String,
    applicant_role: String,
    applicant_source: String,
    applicant_rationale: String,
    applicant_party: String,
    applicant_contact_id: Option<Id>,
    responsible_user_id: Option<Id>,
    planned_submit_date: Option<String>,
    needed_by_activity_id: Option<Id>,
    needed_by_date: Option<String>,
    clock_variant: String,
    expected_decision_date: Option<String>,
    schedule_activity_id: Option<Id>,
    governance_area_code: String,
    conflict_accepted: bool,
    follow_up_of_id: Option<Id>,
    proposed_from_route: String,
    sort_order: i32,
}

macro_rules! requirements {
    ($rest:literal) => {
        concat!(
            "SELECT id, project_id, permit_type_code, title, applicable, applicability_rationale, applicant_role, \
                    applicant_source, applicant_rationale, applicant_party, applicant_contact_id, \
                    responsible_user_id, planned_submit_date::text AS planned_submit_date, needed_by_activity_id, \
                    needed_by_date::text AS needed_by_date, clock_variant, \
                    expected_decision_date::text AS expected_decision_date, schedule_activity_id, \
                    governance_area_code, conflict_accepted, follow_up_of_id, proposed_from_route, sort_order \
               FROM oe_permits_requirement WHERE project_id = $1 ",
            $rest
        )
    };
}

#[derive(Serialize)]
struct Waits<'a> {
    id: &'a str,
    on: &'a str,
}

#[derive(Serialize)]
struct Row<'a> {
    #[serde(flatten)]
    requirement: &'a Requirement,
    state: &'static str,
    category: Option<&'a str>,
    name_key: Option<&'a str>,
    depends_on: Vec<Waits<'a>>,
    can: guards::RequirementCan,
}

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let (project, caller) = (ctx.project()?, caller(&ctx, &user)?);
    let category = ctx.query("category").filter(|category| !category.is_empty());
    let named = Named { module: "permits", prefix: "permits.errors" };
    let types = types(&ctx).await?.ok_or_else(|| named.not_found(&ctx, "roadmap_missing"))?;
    let rows: Vec<Requirement> = sqlx::query_as(requirements!("ORDER BY sort_order, created_at"))
        .bind(project)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut db = ctx.pool.acquire().await?;
    let (needs, edges) = (needs(&mut db, project).await?, edges(&mut db, project).await?);
    drop(db);
    let filed: Vec<String> = sqlx::query_scalar(
        "SELECT DISTINCT requirement_id::text FROM oe_permits_application \
          WHERE project_id = $1 AND status NOT IN ('planned', 'withdrawn')",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let binding = register::binding(&ctx).await?;
    let mut items = Vec::with_capacity(rows.len());
    for requirement in &rows {
        let id = requirement.id.0.as_str();
        let kind = types.get(&requirement.permit_type_code);
        if category.is_some_and(|wanted| kind.is_none_or(|kind| kind.category != wanted)) {
            continue;
        }
        let waits = edges.iter().filter(|edge| edge.requirement == id);
        let met = waits.clone().all(|edge| needs.get(&edge.other).is_some_and(|need| need.satisfies(&edge.on)));
        items.push(Row {
            requirement,
            state: needs.get(id).map_or("not_started", |need| need.state(met)),
            category: kind.map(|kind| kind.category.as_str()),
            name_key: kind.map(|kind| kind.name_key.as_str()),
            depends_on: waits.map(|edge| Waits { id: &edge.other, on: &edge.on }).collect(),
            can: guards::requirement(
                requirement.responsible_user_id.as_ref().map(|id| id.0.as_str()),
                filed.iter().any(|filed| filed == id),
                binding,
                &caller,
            ),
        });
    }
    Reply::json(&Page { total: items.len(), offset: 0, limit: items.len(), items })
}

async fn held(db: &mut PgConnection, project: &str, id: &str) -> Result<Requirement, Stop> {
    sqlx::query_as(requirements!("AND id = $2 FOR UPDATE"))
        .bind(project)
        .bind(id)
        .fetch_optional(db)
        .await
        .map_err(failed)?
        .ok_or(REFUSED)
}

const TEXTS: [(&str, usize); 6] = [
    ("title", 255),
    ("applicability_rationale", usize::MAX),
    ("applicant_rationale", usize::MAX),
    ("applicant_party", 255),
    ("clock_variant", 40),
    ("governance_area_code", 64),
];
const IDS: [&str; 4] = ["applicant_contact_id", "responsible_user_id", "needed_by_activity_id", "schedule_activity_id"];
const DAYS: [&str; 3] = ["planned_submit_date", "needed_by_date", "expected_decision_date"];
/// The fields in the order of the schema, which the history keeps.
const ORDER: [&str; 16] = [
    "title",
    "applicable",
    "applicability_rationale",
    "applicant_role",
    "applicant_rationale",
    "applicant_party",
    "applicant_contact_id",
    "responsible_user_id",
    "planned_submit_date",
    "needed_by_activity_id",
    "needed_by_date",
    "clock_variant",
    "expected_decision_date",
    "schedule_activity_id",
    "governance_area_code",
    "conflict_accepted",
];

pub(crate) struct Patch {
    texts: Vec<(&'static str, String)>,
    flags: Vec<(&'static str, bool)>,
    ids: Vec<(&'static str, Option<String>)>,
    days: Vec<(&'static str, Option<Date>)>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut known = ORDER.to_vec();
        known.push("change_request_id");
        fields.only_known(&known)?;
        // Only a roadmap that is bound looks at it.
        fields.get("change_request_id", id)?;
        let mut patch = Self { texts: Vec::new(), flags: Vec::new(), ids: Vec::new(), days: Vec::new() };
        for (name, most) in TEXTS {
            if let Some(text) = fields.get(name, stripped(0, most))?.sent() {
                patch.texts.push((name, text.ok_or(REFUSED)?));
            }
        }
        if let Some(role) =
            fields.get("applicant_role", one_of(&["owner", "designer", "contractor", "operator"]))?.sent()
        {
            patch.texts.push(("applicant_role", role.ok_or(REFUSED)?));
        }
        for name in ["applicable", "conflict_accepted"] {
            if let Some(value) = fields.get(name, flag)?.sent() {
                patch.flags.push((name, value.ok_or(REFUSED)?));
            }
        }
        for name in IDS {
            patch.ids.extend(fields.get(name, id)?.sent().map(|id| (name, id)));
        }
        for name in DAYS {
            patch.days.extend(fields.get(name, day)?.sent().map(|day| (name, day)));
        }
        Ok(patch)
    }
}

impl Patch {
    fn text(&self, name: &str) -> Option<&str> {
        self.texts.iter().find(|(held, _)| *held == name).map(|(_, text)| text.as_str())
    }

    fn sent(&self) -> Map<String, Value> {
        let mut sent: Map<String, Value> = Map::new();
        for name in ORDER {
            let text = self.texts.iter().find(|(held, _)| *held == name).map(|(_, text)| json!(text));
            let flag = self.flags.iter().find(|(held, _)| *held == name).map(|(_, flag)| json!(flag));
            let id = self.ids.iter().find(|(held, _)| *held == name).map(|(_, id)| json!(id));
            let day = self.days.iter().find(|(held, _)| *held == name);
            let day = day.map(|(_, day)| json!(day.map(|day| day.to_string())));
            if let Some(value) = text.or(flag).or(id).or(day) {
                sent.insert(name.to_owned(), value);
            }
        }
        sent
    }
}

/// `update_requirement`
pub(crate) async fn patch(ctx: Ctx, user: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("requirement_id")?);
    let status: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_permits_roadmap WHERE project_id = $1 FOR UPDATE")
            .bind(project)
            .fetch_optional(change.db())
            .await?;
    let status = status.ok_or(REFUSED)?;
    let row = held(change.db(), project, id).await?;
    let manages = ctx.holds(&user, "permits.manage")?;
    if !manages && row.responsible_user_id.as_ref().is_none_or(|owner| owner.0 != user.id) {
        return Err(REFUSED);
    }
    let was = |id: &Option<Id>| id.as_ref().map(|id| id.0.clone());
    let turned = |name: &str, old: bool| patch.flags.iter().any(|(held, new)| *held == name && *new != old);
    let (applicable, accepted) =
        (turned("applicable", row.applicable), turned("conflict_accepted", row.conflict_accepted));
    let named = patch.ids.iter().find(|(held, _)| *held == "responsible_user_id").map(|(_, id)| id);
    let named = named.filter(|id| **id != was(&row.responsible_user_id));
    if !manages && (applicable || accepted || named.is_some()) {
        return Err(REFUSED);
    }
    if applicable {
        let moved: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT FROM oe_permits_application WHERE project_id = $1 AND requirement_id = $2 \
                               AND status NOT IN ('planned', 'withdrawn'))",
        )
        .bind(project)
        .bind(id)
        .fetch_one(change.db())
        .await?;
        if moved {
            return Err(REFUSED);
        }
        unframed(&ctx, &mut change, &status).await?;
    }
    for (name, link) in &patch.ids {
        if let Some(link) = link.as_ref().filter(|_| name.ends_with("_activity_id")) {
            conditions::linked(change.db(), "activity", link, project).await?;
        }
    }
    if let Some(Some(person)) = named {
        conditions::member(&ctx, project, person).await?;
    }
    let mut update = Update::new("oe_permits_requirement");
    if patch.text("applicant_role").is_some_and(|role| role != row.applicant_role) {
        if patch.text("applicant_rationale").is_none_or(str::is_empty) {
            return Err(REFUSED);
        }
        update.set("applicant_source", &row.applicant_source, "override".to_owned());
    }
    let variant = patch.text("clock_variant").unwrap_or(&row.clock_variant);
    if !variant.is_empty() {
        let types = types(&ctx).await?.ok_or(REFUSED)?;
        if !types.get(&row.permit_type_code).ok_or(REFUSED)?.clock.has(variant) {
            return Err(REFUSED);
        }
    }
    let reason = patch.text("applicability_rationale").unwrap_or(&row.applicability_rationale);
    let applies = row.applicable != applicable;
    if !applies && reason.trim().is_empty() {
        return Err(REFUSED);
    }
    let mut metadata = patch.sent();
    metadata.insert("change_request_id".to_owned(), Value::Null);
    for (name, text) in patch.texts {
        let old = match name {
            "title" => &row.title,
            "applicability_rationale" => &row.applicability_rationale,
            "applicant_role" => &row.applicant_role,
            "applicant_rationale" => &row.applicant_rationale,
            "applicant_party" => &row.applicant_party,
            "clock_variant" => &row.clock_variant,
            _ => &row.governance_area_code,
        };
        update.set(name, old, text);
    }
    for (name, flag) in patch.flags {
        update.set(name, if name == "applicable" { &row.applicable } else { &row.conflict_accepted }, flag);
    }
    for (name, link) in patch.ids {
        let old = match name {
            "applicant_contact_id" => &row.applicant_contact_id,
            "responsible_user_id" => &row.responsible_user_id,
            "needed_by_activity_id" => &row.needed_by_activity_id,
            _ => &row.schedule_activity_id,
        };
        update.set(name, &was(old), link);
    }
    for (name, day) in patch.days {
        let old = match name {
            "planned_submit_date" => &row.planned_submit_date,
            "needed_by_date" => &row.needed_by_date,
            _ => &row.expected_decision_date,
        };
        if day.map(|day| day.to_string()) != *old {
            update.put(name, day, "");
        }
    }
    update.run(id, change.db()).await?;
    let reply = Reply::json(&held(change.db(), project, id).await?)?;
    let history = History::Rows(vec![Activity {
        entity_type: "permit_requirement",
        entity_id: id.to_owned(),
        action: "requirement_updated",
        module: Some("permits"),
        metadata,
    }]);
    let events = if applicable || accepted {
        Events::Send(vec![conditions::readiness(project)])
    } else {
        Events::Silent("no gate reads the change")
    };
    Ok(change.done(reply, history, events))
}
