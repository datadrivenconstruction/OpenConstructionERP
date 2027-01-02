//! Certification targets and their credits.

use super::*;

const TARGET: &str = "oe_qconcept_cert_target";
const CREDIT: &str = "oe_qconcept_credit";
const SCOPES: &[&str] = &["building", "plant", "operation"];
/// The actions of `fsm.CERTIFICATION` and of `fsm.CREDIT`, sorted.
const STEPS: &[&str] = &["abandon", "assess_design", "assess_post_construction", "certify", "miss_level", "register"];
const CREDIT_STEPS: &[&str] = &["achieve", "drop", "not_achieve", "reinstate", "return", "submit_evidence"];

pub(super) fn routes(m: Module, manage: Access, edit: Access) -> Module {
    let read = Access::Project { permission: Some("quality_concept.read"), rule: Rule::Shared };
    let m = m.get(
        "list_certifications",
        "/api/v1/quality-concept/projects/{project_id}/certifications",
        read,
        State::On,
        list,
    );
    let m = m.write_body(
        "create_certification",
        Method::POST,
        "/api/v1/quality-concept/projects/{project_id}/certifications",
        manage,
        State::On,
        create,
    );
    let m = m.write_body(
        "patch_certification",
        Method::PATCH,
        "/api/v1/quality-concept/projects/{project_id}/certifications/{row_id}",
        manage,
        State::On,
        patch,
    );
    let m = m.write_body(
        "transition_certification",
        Method::POST,
        "/api/v1/quality-concept/projects/{project_id}/certifications/{row_id}/transition",
        manage,
        State::On,
        transition,
    );
    let m = m.write(
        "delete_certification",
        Method::DELETE,
        "/api/v1/quality-concept/projects/{project_id}/certifications/{row_id}",
        manage,
        State::On,
        delete,
    );
    let m = m.write_body(
        "add_credits",
        Method::POST,
        "/api/v1/quality-concept/projects/{project_id}/certifications/{row_id}/credits",
        manage,
        State::On,
        add_credits,
    );
    let m = m.write_body(
        "patch_credit",
        Method::PATCH,
        "/api/v1/quality-concept/projects/{project_id}/credits/{row_id}",
        edit,
        State::On,
        patch_credit,
    );
    m.write(
        "delete_credit",
        Method::DELETE,
        "/api/v1/quality-concept/projects/{project_id}/credits/{row_id}",
        manage,
        State::On,
        delete_credit,
    )
}

/// `fsm.CERTIFICATION`.
fn next(state: &str, action: &str) -> Option<&'static str> {
    match (state, action) {
        ("planned", "register") => Some("registered"),
        ("registered", "assess_design") => Some("design_assessed"),
        ("registered" | "design_assessed", "assess_post_construction") => Some("post_construction_assessed"),
        ("post_construction_assessed", "certify") => Some("certified"),
        ("post_construction_assessed", "miss_level") => Some("level_missed"),
        ("planned" | "registered" | "design_assessed" | "post_construction_assessed", "abandon") => Some("abandoned"),
        _ => None,
    }
}

/// `fsm.CREDIT`.
fn next_credit(state: &str, action: &str) -> Option<&'static str> {
    match (state, action) {
        ("targeted" | "not_achieved", "submit_evidence") => Some("evidence_submitted"),
        ("targeted" | "evidence_submitted", "drop") => Some("dropped"),
        ("evidence_submitted", "achieve") => Some("achieved"),
        ("evidence_submitted", "not_achieve") => Some("not_achieved"),
        ("evidence_submitted", "return") | ("dropped", "reinstate") => Some("targeted"),
        _ => None,
    }
}

#[derive(sqlx::FromRow, Serialize)]
struct Target {
    project_id: String,
    scheme_code: String,
    scheme_version: String,
    scope: String,
    target_level: String,
    achieved_level: Option<String>,
    assessor_contact_id: Option<String>,
    registration_no: String,
    points_available: Option<String>,
    certificate_cde_id: Option<String>,
    state: String,
    rationale: String,
    registered_on: Option<String>,
    certified_on: Option<String>,
    id: String,
    created_at: String,
    updated_at: String,
}

#[derive(sqlx::FromRow, Serialize)]
struct Credit {
    project_id: String,
    target_id: String,
    credit_code: String,
    category: String,
    points_targeted: String,
    points_achieved: Option<String>,
    owner_user_id: Option<String>,
    state: String,
    id: String,
    created_at: String,
    updated_at: String,
}

macro_rules! targets {
    ($filter:literal) => {
        concat!(
            "SELECT project_id, scheme_code, scheme_version, scope, target_level, achieved_level, \
             assessor_contact_id, registration_no, points_available::text AS points_available, certificate_cde_id, \
             state, rationale, registered_on, certified_on, id, ",
            iso!("created_at"),
            " AS created_at, ",
            iso!("updated_at"),
            " AS updated_at FROM oe_qconcept_cert_target WHERE project_id = $1 ",
            $filter
        )
    };
}

async fn target(ctx: &Ctx, db: &mut PgConnection, id: &str) -> Result<Target, Stop> {
    let row: Option<Target> =
        sqlx::query_as(targets!("AND id = $2 FOR UPDATE")).bind(ctx.project()?).bind(id).fetch_optional(db).await?;
    row.ok_or(Stop::Forward("Python translates this refusal"))
}

macro_rules! credits {
    ($filter:literal) => {
        concat!(
            "SELECT project_id, target_id, credit_code, category, points_targeted::text AS points_targeted, \
             points_achieved::text AS points_achieved, owner_user_id, state, id, ",
            iso!("created_at"),
            " AS created_at, ",
            iso!("updated_at"),
            " AS updated_at FROM oe_qconcept_credit WHERE project_id = $1 AND ",
            $filter,
            " ORDER BY oe_qconcept_credit.created_at"
        )
    };
}

async fn one_credit(ctx: &Ctx, db: &mut PgConnection, id: &str) -> Result<Credit, Stop> {
    let row: Option<Credit> =
        sqlx::query_as(credits!("id = $2")).bind(ctx.project()?).bind(id).fetch_optional(db).await?;
    row.ok_or(Stop::Forward("Python translates this refusal"))
}

/// `caps.credit`.
fn shown(row: Credit, edit: bool, manage: bool) -> Flagged<Credit> {
    let needs_edit = (!edit).then_some("edit_required");
    let needs_manage = (!manage).then_some("manage_required");
    let mut checks = vec![("edit", needs_edit), ("delete", needs_manage), ("link_evidence", needs_edit)];
    for action in CREDIT_STEPS {
        let decision = *action == "achieve" || *action == "not_achieve";
        let needed = if decision { needs_manage } else { needs_edit };
        let code = needed.or_else(|| next_credit(&row.state, action).is_none().then_some("invalid_transition"));
        checks.push((*action, code));
    }
    let flags = flags(&checks);
    Flagged { row, flags }
}

#[derive(Serialize)]
struct WithCredits {
    #[serde(flatten)]
    target: Flagged<Target>,
    credits: Vec<Flagged<Credit>>,
    points_targeted: String,
    points_achieved: String,
}

/// `_certification_out` of a caller who may manage. `available` are the points as they were sent.
async fn certification(
    ctx: &Ctx,
    change: &mut Change,
    id: &str,
    available: Option<Option<Num>>,
) -> Result<Reply, Stop> {
    let mut row = target(ctx, change.db(), id).await?;
    if let Some(sent) = available {
        row.points_available = sent.map(|number| number.to_string());
    }
    let project = ctx.project()?;
    let credits: Vec<Credit> =
        sqlx::query_as(credits!("target_id = $2")).bind(project).bind(id).fetch_all(change.db()).await?;
    let (targeted, achieved): (String, String) = sqlx::query_as(
        "SELECT COALESCE(sum(points_targeted)::text, '0'), COALESCE(sum(points_achieved)::text, '0') \
           FROM oe_qconcept_credit WHERE target_id = $1 AND state <> 'dropped'",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    let credits = credits.into_iter().map(|credit| shown(credit, true, true)).collect();
    Reply::json(&with_credits(row, true, credits, (targeted, achieved)))
}

/// `caps.certification` around a target and its credits.
fn with_credits(row: Target, manage: bool, credits: Vec<Flagged<Credit>>, points: (String, String)) -> WithCredits {
    let needs_manage = (!manage).then_some("manage_required");
    let mut checks = vec![("edit", needs_manage), ("delete", needs_manage), ("add_credits", needs_manage)];
    for action in STEPS {
        let code = needs_manage.or_else(|| next(&row.state, action).is_none().then_some("invalid_transition"));
        checks.push((*action, code));
    }
    let flags = flags(&checks);
    WithCredits { target: Flagged { row, flags }, credits, points_targeted: points.0, points_achieved: points.1 }
}

#[derive(Serialize)]
struct Certified {
    #[serde(flatten)]
    row: WithCredits,
    assessor_contact_label: Option<String>,
}

/// `$1` points against the floor `$2`, as a share of the points `$3` when the floor is one. The share
/// is written as Python's `Decimal` would, and `odd` says where that is more than this query knows.
const SHARE: &str = "SELECT q < $2::text::numeric, round(q, GREATEST(scale(trim_scale(q)), scale(t) - scale(a)))::text, \
     trim_scale(q) * a <> t * 100 OR (scale(a) > scale(t) AND mod(q, 10) = 0) \
     FROM (SELECT $1::text::numeric AS t, $3::text::numeric AS a) AS x, LATERAL (SELECT t * 100 / a AS q) AS y";

/// The points to show when they fall short of the floor.
async fn below(ctx: &Ctx, target: &Target, targeted: &str, floor: &str, percent: bool) -> Result<Option<String>, Stop> {
    if !percent {
        let short: bool = sqlx::query_scalar("SELECT $1::text::numeric < $2::text::numeric")
            .bind(targeted)
            .bind(floor)
            .fetch_one(&ctx.pool)
            .await?;
        return Ok(short.then(|| targeted.to_owned()));
    }
    // Without a total a share has no meaning.
    let Some(available) = target.points_available.as_deref() else { return Ok(None) };
    if available.starts_with('-') || available.bytes().all(|b| b == b'0' || b == b'.') {
        return Ok(None);
    }
    let (short, share, odd): (bool, String, bool) =
        sqlx::query_as(SHARE).bind(targeted).bind(floor).bind(available).fetch_one(&ctx.pool).await?;
    if odd && short {
        return Err(Stop::Forward("a share Python writes with its own digits"));
    }
    Ok(short.then_some(share))
}

/// Rule 18: a target whose tracked credits stay below the floor of its level.
async fn at_risk(ctx: &Ctx, rows: &[Certified]) -> Result<Vec<Finding>, Stop> {
    let pin = catalogues::pin(ctx, "oe_qconcept_concept").await?;
    let pin = pin.ok_or(Stop::Forward("Python refuses without a concept"))?;
    let body = catalogues::pinned(ctx, KIND, &pin, NAMED)?;
    let schemes = body.get("certification_schemes").and_then(Value::as_array).map(Vec::as_slice).unwrap_or_default();
    let mut found = Vec::new();
    for Certified { row, .. } in rows {
        let target = &row.target.row;
        if matches!(target.state.as_str(), "abandoned" | "certified" | "level_missed") {
            continue;
        }
        let of_scheme = |item: &&Value| item.get("code").and_then(Value::as_str) == Some(&target.scheme_code);
        let levels = schemes.iter().find(of_scheme).and_then(|scheme| scheme.get("levels")?.as_array());
        let of_level = |item: &&Value| item.get("code").and_then(Value::as_str) == Some(&target.target_level);
        let Some(level) = levels.and_then(|levels| levels.iter().find(of_level)) else { continue };
        let Some(floor) = level.get("min_score").and_then(Value::as_str) else { continue };
        if row.credits.iter().all(|credit| credit.row.state == "dropped") {
            continue;
        }
        if floor.is_empty() || !floor.bytes().all(|b| b.is_ascii_digit()) {
            return Err(Stop::Forward("a floor Python reads in its own way"));
        }
        let percent = level.get("score_unit").and_then(Value::as_str) != Some("points");
        let Some(targeted) = below(ctx, target, &row.points_targeted, floor, percent).await? else { continue };
        let status = level.get("review_status").and_then(Value::as_str).unwrap_or("unconfirmed");
        let named: Vec<&str> =
            [target.scheme_code.as_str(), &target.target_level].into_iter().filter(|part| !part.is_empty()).collect();
        found.push(Finding {
            code: "certification_target_at_risk",
            severity: "warning",
            on: target.id.clone(),
            params: json!({"targeted": targeted, "min_score": floor, "review_status": status}),
            label: Some(if named.is_empty() { target.id.clone() } else { named.join(" ") }),
        });
    }
    Ok(found)
}

async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let manage = manages(&ctx, &user).await?;
    let edit = ctx.holds(&user, "quality_concept.edit")?;
    let project = ctx.project()?;
    let targets: Vec<Target> = sqlx::query_as(targets!("ORDER BY oe_qconcept_cert_target.created_at"))
        .bind(project)
        .fetch_all(&ctx.pool)
        .await?;
    let credits: Vec<Credit> = sqlx::query_as(credits!("TRUE")).bind(project).fetch_all(&ctx.pool).await?;
    let sums: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT target_id, COALESCE(sum(points_targeted)::text, '0'), COALESCE(sum(points_achieved)::text, '0') \
           FROM oe_qconcept_credit WHERE project_id = $1 AND state <> 'dropped' GROUP BY target_id",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let wanted = targets.iter().filter_map(|target| target.assessor_contact_id.clone()).collect();
    let names = contact_names(&ctx.pool, wanted).await?;
    let mut credits: Vec<Option<Credit>> = credits.into_iter().map(Some).collect();
    let rows: Vec<Certified> = targets
        .into_iter()
        .map(|target| {
            let own = credits
                .iter_mut()
                .filter_map(|credit| credit.take_if(|credit| credit.target_id == target.id))
                .map(|credit| shown(credit, edit, manage))
                .collect();
            let points = sums
                .iter()
                .find(|(id, ..)| *id == target.id)
                .map_or_else(|| ("0".to_owned(), "0".to_owned()), |(_, a, b)| (a.clone(), b.clone()));
            let label = target.assessor_contact_id.as_ref().and_then(|id| names.get(id)).cloned();
            Certified { row: with_credits(target, manage, own, points), assessor_contact_label: label }
        })
        .collect();
    let findings = if rows.is_empty() { Vec::new() } else { at_risk(&ctx, &rows).await? };
    Found::answer(rows, findings)
}

/// The level codes of a scheme in the pinned catalogue. No concept and an unknown scheme are refusals.
async fn levels(ctx: &Ctx, db: &mut PgConnection, scheme: &str) -> Result<Vec<String>, Stop> {
    let pin: Option<Pin> = sqlx::query_as(
        "SELECT catalogue_source, catalogue_id, catalogue_version FROM oe_qconcept_concept WHERE project_id = $1",
    )
    .bind(ctx.project()?)
    .fetch_optional(db)
    .await?;
    let pin = pin.ok_or(Stop::Forward("Python refuses without a concept"))?;
    let body = catalogues::pinned(ctx, KIND, &pin, NAMED)?;
    let of_code = |item: &&Value| item.get("code").and_then(Value::as_str) == Some(scheme);
    let found = body.get("certification_schemes").and_then(Value::as_array).and_then(|all| all.iter().find(of_code));
    let found = found.ok_or(Stop::Forward("a scheme Python does not know"))?;
    let levels = found.get("levels").and_then(Value::as_array).map(Vec::as_slice).unwrap_or_default();
    Ok(levels.iter().filter_map(|level| level.get("code").and_then(Value::as_str)).map(str::to_owned).collect())
}

/// `Decimal` with `gt=0, max_digits=12, decimal_places=4`.
fn available(value: &Value) -> Option<Num> {
    body::amount(value).filter(|number| {
        !number.is_zero()
            && !number.is_negative()
            && number.places() <= 4
            && number.compare(Num::new(100_000_000, 0)).is_ok_and(std::cmp::Ordering::is_lt)
    })
}

struct New {
    scheme: String,
    version: String,
    scope: String,
    level: String,
    assessor: Option<String>,
    registration: String,
    available: Option<Num>,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "scheme_code",
            "scheme_version",
            "scope",
            "target_level",
            "assessor_contact_id",
            "registration_no",
            "points_available",
        ])?;
        Ok(Self {
            scheme: fields.get("scheme_code", code(64))?.required()?,
            version: fields.get("scheme_version", body::stripped(0, 40))?.or(String::new())?,
            scope: fields.get("scope", word(SCOPES))?.or("building".to_owned())?,
            level: fields.get("target_level", code(40))?.required()?,
            assessor: fields.get("assessor_contact_id", body::id)?.optional(),
            registration: fields.get("registration_no", body::stripped(0, 120))?.or(String::new())?,
            available: fields.get("points_available", available)?.optional(),
        })
    }
}

async fn create(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    managed(&ctx, &user)?;
    let known = levels(&ctx, change.db(), &new.scheme).await?;
    if !known.is_empty() && !known.contains(&new.level) {
        return Err(Stop::Forward("a level Python does not know"));
    }
    contact(change.db(), &user, new.assessor.as_deref()).await?;
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_qconcept_cert_target (id, created_at, updated_at, project_id, scheme_code, scheme_version, \
         scope, target_level, assessor_contact_id, registration_no, points_available, state, rationale) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, $9, $10::text::numeric, \
         'planned', '')",
    )
    .bind(&id)
    .bind(&now)
    .bind(ctx.project()?)
    .bind(new.scheme)
    .bind(new.version)
    .bind(new.scope)
    .bind(new.level)
    .bind(new.assessor)
    .bind(new.registration)
    .bind(new.available.map(|number| number.to_string()))
    .execute(change.db())
    .await?;
    let reply = certification(&ctx, &mut change, &id, Some(new.available)).await?.created();
    Ok(silent(change, reply))
}

struct Patch {
    sets: Sets,
    level: Option<String>,
    assessor: Option<String>,
    available: Option<Option<Num>>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "scheme_version",
            "target_level",
            "assessor_contact_id",
            "registration_no",
            "points_available",
            "certificate_cde_id",
        ])?;
        let mut sets = Sets::default();
        sets.text("scheme_version", fields.get("scheme_version", body::stripped(0, 40))?)?;
        let level = fields.get("target_level", code(40))?;
        let named = level.clone().optional();
        sets.text("target_level", level)?;
        let contact = fields.get("assessor_contact_id", body::id)?;
        let assessor = contact.clone().optional();
        sets.nullable("assessor_contact_id", contact, "");
        sets.text("registration_no", fields.get("registration_no", body::stripped(0, 120))?)?;
        let sent = fields.get("points_available", available)?.sent();
        if let Some(number) = sent {
            sets.0.push(Set { column: "points_available", value: number.map(|n| n.to_string()), cast: "::numeric" });
        }
        let document = fields.get("certificate_cde_id", body::id)?;
        if document.clone().optional().is_some() {
            return Err(Stop::Forward("Python looks the document up"));
        }
        sets.nullable("certificate_cde_id", document, "");
        Ok(Self { sets, level: named, assessor, available: sent })
    }
}

async fn patch(ctx: Ctx, user: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    managed(&ctx, &user)?;
    let id = ctx.id("row_id")?;
    let row = target(&ctx, change.db(), id).await?;
    if let Some(level) = &patch.level {
        let known = levels(&ctx, change.db(), &row.scheme_code).await?;
        if !known.is_empty() && !known.contains(level) {
            return Err(Stop::Forward("a level Python does not know"));
        }
    }
    contact(change.db(), &user, patch.assessor.as_deref()).await?;
    patch.sets.apply(change.db(), TARGET, id).await?;
    let reply = certification(&ctx, &mut change, id, patch.available).await?;
    Ok(silent(change, reply))
}

struct Step {
    action: &'static str,
    achieved: Option<String>,
    rationale: String,
    on: Option<Date>,
}

impl Input for Step {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["action", "achieved_level", "rationale", "on"])?;
        let action = fields.get("action", |value| STEPS.iter().copied().find(|a| value.as_str() == Some(*a)))?;
        Ok(Self {
            action: action.required()?,
            achieved: fields.get("achieved_level", code(40))?.optional(),
            rationale: fields.get("rationale", body::stripped(0, 5000))?.or(String::new())?,
            on: fields.get("on", body::day)?.optional(),
        })
    }
}

async fn transition(ctx: Ctx, user: Principal, step: Step, mut change: Change) -> Result<Written, Stop> {
    managed(&ctx, &user)?;
    let id = ctx.id("row_id")?;
    let row = target(&ctx, change.db(), id).await?;
    let refused = || Stop::Forward("Python refuses this step");
    let Some(state) = next(&row.state, step.action) else { return Err(refused()) };
    let today = today(change.db()).await?;
    let on = step.on.map(|day| day.to_string());
    if (step.action == "abandon" && step.rationale.is_empty()) || on.as_ref().is_some_and(|on| *on > today) {
        return Err(refused());
    }
    let on = on.unwrap_or(today);
    let levels = levels(&ctx, change.db(), &row.scheme_code).await?;
    let at = |code: &str| levels.iter().position(|level| level == code);
    let mut sets = Sets::default();
    sets.text("state", Field::Is(state.to_owned()))?;
    match step.action {
        "certify" => {
            let achieved = step.achieved.ok_or_else(refused)?;
            let enough =
                levels.is_empty() || matches!((at(&row.target_level), at(&achieved)), (Some(t), Some(a)) if a >= t);
            if !enough {
                return Err(Stop::Forward("Python refuses a level below the target"));
            }
            sets.text("achieved_level", Field::Is(achieved))?;
            sets.text("certified_on", Field::Is(on))?;
        }
        "miss_level" => sets.text("achieved_level", Field::Is(step.achieved.ok_or_else(refused)?))?,
        "register" => sets.text("registered_on", Field::Is(on))?,
        _ => {}
    }
    if !step.rationale.is_empty() {
        sets.text("rationale", Field::Is(step.rationale))?;
    }
    sets.apply(change.db(), TARGET, id).await?;
    let reply = certification(&ctx, &mut change, id, None).await?;
    Ok(silent(change, reply))
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    managed(&ctx, &user)?;
    let id = ctx.id("row_id")?;
    held(change.db(), TARGET, ctx.project()?, id).await?;
    sqlx::query(
        "DELETE FROM oe_qconcept_evidence_link l USING oe_qconcept_credit c \
          WHERE l.owner_kind = 'credit' AND l.owner_id = c.id AND c.target_id = $1",
    )
    .bind(id)
    .execute(change.db())
    .await?;
    sqlx::query("DELETE FROM oe_qconcept_credit WHERE target_id = $1").bind(id).execute(change.db()).await?;
    remove(change.db(), TARGET, id).await?;
    Ok(silent(change, Reply::empty()))
}

/// `Decimal12_4` of a field that takes no float and nothing below zero.
fn points(value: &Value) -> Option<Num> {
    let number = (!value.is_f64()).then(|| body::decimal(12, 4)(value)).flatten();
    number.filter(|number| !number.is_negative())
}

struct NewCredit {
    code: String,
    category: String,
    targeted: Num,
    owner: Option<String>,
}

fn credit(value: &Value) -> Option<NewCredit> {
    let fields = Fields::of(value)?;
    fields.only_known(&["credit_code", "category", "points_targeted", "owner_user_id"]).ok()?;
    Some(NewCredit {
        code: fields.get("credit_code", body::stripped(1, 64)).ok()?.required().ok()?,
        category: fields.get("category", body::stripped(0, 64)).ok()?.or(String::new()).ok()?,
        targeted: fields.get("points_targeted", points).ok()?.or(Num::new(0, 0)).ok()?,
        owner: fields.get("owner_user_id", body::id).ok()?.optional(),
    })
}

struct Bulk(Vec<NewCredit>);

impl Input for Bulk {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["items"])?;
        Ok(Self(fields.get("items", body::list(1, 200, credit))?.required()?))
    }
}

async fn add_credits(ctx: Ctx, user: Principal, bulk: Bulk, mut change: Change) -> Result<Written, Stop> {
    managed(&ctx, &user)?;
    let project = ctx.project()?;
    let id = ctx.id("row_id")?;
    held(change.db(), TARGET, project, id).await?;
    let owners: Vec<&str> = bulk.0.iter().filter_map(|item| item.owner.as_deref()).collect();
    people(change.db(), project, &owners).await?;
    let mut added = Vec::with_capacity(bulk.0.len());
    for item in bulk.0 {
        let row = new_id();
        let now = change.now().await?;
        // A code the target already has is a refusal of Python's.
        let stored = sqlx::query(
            "INSERT INTO oe_qconcept_credit (id, created_at, updated_at, project_id, target_id, credit_code, \
             category, points_targeted, owner_user_id, state) \
             VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7::text::numeric, $8, \
             'targeted') ON CONFLICT (target_id, credit_code) DO NOTHING",
        )
        .bind(&row)
        .bind(&now)
        .bind(project)
        .bind(id)
        .bind(item.code)
        .bind(item.category)
        .bind(item.targeted.to_string())
        .bind(item.owner)
        .execute(change.db())
        .await?;
        if stored.rows_affected() == 0 {
            return Err(Stop::Forward("Python refuses a code twice"));
        }
        let mut credit = one_credit(&ctx, change.db(), &row).await?;
        credit.points_targeted = item.targeted.to_string();
        added.push(shown(credit, true, true));
    }
    let total = added.len();
    let reply = Reply::json(&Paged { items: added, total, offset: 0, limit: total.max(1) })?.created();
    Ok(silent(change, reply))
}

struct CreditPatch {
    sets: Sets,
    owner: Option<String>,
    targeted: Option<Num>,
    achieved: Option<Option<Num>>,
    action: Option<&'static str>,
}

impl Input for CreditPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["category", "points_targeted", "points_achieved", "owner_user_id", "action"])?;
        let mut sets = Sets::default();
        sets.text("category", fields.get("category", body::stripped(0, 64))?)?;
        let targeted = fields.get("points_targeted", points)?;
        let number = targeted.clone().optional();
        let text = match targeted {
            Field::Is(number) => Field::Is(number.to_string()),
            Field::Null => Field::Null,
            Field::Absent => Field::Absent,
        };
        sets.given("points_targeted", text, "::numeric")?;
        let achieved = fields.get("points_achieved", points)?.sent();
        if let Some(number) = achieved {
            sets.0.push(Set { column: "points_achieved", value: number.map(|n| n.to_string()), cast: "::numeric" });
        }
        let owner = fields.get("owner_user_id", body::id)?;
        let named = owner.clone().optional();
        sets.nullable("owner_user_id", owner, "");
        let action =
            fields.get("action", |value| CREDIT_STEPS.iter().copied().find(|a| value.as_str() == Some(*a)))?.optional();
        Ok(Self { sets, owner: named, targeted: number, achieved, action })
    }
}

async fn patch_credit(ctx: Ctx, user: Principal, mut patch: CreditPatch, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let manage = ctx.holds(&user, "quality_concept.manage")?;
    let decision = matches!(patch.action, Some("achieve" | "not_achieve"));
    if !manage && (decision || modelled(change.db(), project).await?) {
        return Err(Stop::Forward("the areas of the phase model decide who manages"));
    }
    let id = ctx.id("row_id")?;
    held(change.db(), CREDIT, project, id).await?;
    people(change.db(), project, &patch.owner.iter().map(String::as_str).collect::<Vec<_>>()).await?;
    if let Some(action) = patch.action {
        let row = one_credit(&ctx, change.db(), id).await?;
        let state = next_credit(&row.state, action).ok_or(Stop::Forward("Python refuses this step"))?;
        patch.sets.text("state", Field::Is(state.to_owned()))?;
    }
    patch.sets.apply(change.db(), CREDIT, id).await?;
    let mut row = one_credit(&ctx, change.db(), id).await?;
    if let Some(number) = patch.targeted {
        row.points_targeted = number.to_string();
    }
    if let Some(number) = patch.achieved {
        row.points_achieved = number.map(|n| n.to_string());
    }
    let reply = Reply::json(&shown(row, true, manage))?;
    Ok(silent(change, reply))
}

async fn delete_credit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    managed(&ctx, &user)?;
    let id = ctx.id("row_id")?;
    held(change.db(), CREDIT, ctx.project()?, id).await?;
    drop_links(change.db(), "credit", id).await?;
    remove(change.db(), CREDIT, id).await?;
    Ok(silent(change, Reply::empty()))
}
