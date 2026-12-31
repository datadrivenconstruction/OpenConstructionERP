//! The register of stakeholders with what the last assessments say, and the grid of one method.

use std::collections::HashMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::Date;

use crate::{
    framework::{Context, Framework, NAMED, context, missing},
    organisation::{contacts, today},
};

#[derive(FromRow)]
pub(crate) struct Person {
    id: Id,
    project_id: Id,
    pub code: String,
    display_name: String,
    pub category: String,
    contact_id: Option<Id>,
    is_group: bool,
    group_size_estimate: Option<i32>,
    parent_stakeholder_id: Option<Id>,
    user_id: Option<Id>,
    interests: String,
    expectations: String,
    concerns: String,
    relationship_owner_user_id: Option<Id>,
    geo: Option<Stored<Value>>,
    is_confidential: bool,
    pub status: String,
    risk_id: Option<Id>,
}

impl Person {
    pub fn id(&self) -> &str {
        &self.id.0
    }
}

const PEOPLE: &str = "SELECT id, project_id, code, display_name, category, contact_id, is_group, group_size_estimate, \
     parent_stakeholder_id, user_id, interests, expectations, concerns, relationship_owner_user_id, geo::text AS geo, \
     is_confidential, status, risk_id FROM oe_stakeholders_stakeholder WHERE project_id = $1 ORDER BY code";

pub(crate) async fn people(ctx: &Ctx) -> Result<Vec<Person>, Stop> {
    sqlx::query_as(PEOPLE).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)
}

#[derive(FromRow)]
pub(crate) struct Assessed {
    id: Id,
    stakeholder_id: Id,
    method_code: String,
    pub classification: Option<String>,
    engagement_current: Option<String>,
    engagement_desired: Option<String>,
    attitude: Option<i32>,
    scores: Stored<Value>,
    at: String,
    day: Date,
}

/// The newest first, so the first one that fits is the latest.
const ASSESSED: &str = "\
    SELECT id, stakeholder_id, method_code, classification, engagement_current, engagement_desired, attitude, \
           scores::text AS scores, (assessed_at AT TIME ZONE 'UTC')::date AS day, \
           replace(to_char(assessed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
                   '.000000+', '+') AS at \
      FROM oe_stakeholders_assessment WHERE project_id = $1 ORDER BY assessed_at DESC, created_at DESC";

/// The assessments of a project by stakeholder.
pub(crate) struct History(HashMap<String, Vec<Assessed>>);

pub(crate) async fn history(ctx: &Ctx) -> Result<History, Stop> {
    let rows: Vec<Assessed> =
        sqlx::query_as(ASSESSED).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut out: HashMap<String, Vec<Assessed>> = HashMap::new();
    for row in rows {
        out.entry(row.stakeholder_id.0.clone()).or_default().push(row);
    }
    Ok(History(out))
}

impl History {
    fn of(&self, person: &Person) -> &[Assessed] {
        self.0.get(&person.id.0).map_or(&[], Vec::as_slice)
    }

    pub fn knows(&self, person: &Person) -> bool {
        !self.of(person).is_empty()
    }

    pub fn by_method(&self, person: &Person, method: &str) -> Option<&Assessed> {
        self.of(person).iter().find(|row| row.method_code == method)
    }

    pub fn gap(&self, person: &Person, framework: &Framework) -> Option<i64> {
        let latest = self.of(person).first()?;
        framework.gap(latest.engagement_current.as_deref(), latest.engagement_desired.as_deref())
    }

    /// Of several attitudes of the very same time the one written first counts.
    fn attitude(&self, person: &Person) -> Option<i32> {
        let mut told = self.of(person).iter().filter_map(|row| Some((row.at.as_str(), row.attitude?)));
        let (newest, first) = told.next()?;
        Some(told.take_while(|(at, _)| *at == newest).last().map_or(first, |(_, attitude)| attitude))
    }

    pub fn review_due(&self, person: &Person, external: bool, interval: i32, today: Date) -> bool {
        person.status == "active"
            && self.of(person).first().map_or(external, |latest| (today - latest.day).whole_days() > interval.into())
    }
}

#[derive(Serialize)]
pub(crate) struct View {
    id: Id,
    project_id: Id,
    code: String,
    display_name: String,
    category: String,
    contact_id: Option<Id>,
    is_group: bool,
    group_size_estimate: Option<i32>,
    parent_stakeholder_id: Option<Id>,
    user_id: Option<Id>,
    interests: String,
    expectations: String,
    concerns: String,
    relationship_owner_user_id: Option<Id>,
    geo: Option<Value>,
    is_confidential: bool,
    status: String,
    risk_id: Option<Id>,
    name: Option<String>,
    masked: bool,
    anonymised: bool,
    classification: Option<String>,
    method_code: String,
    engagement_current: Option<String>,
    engagement_desired: Option<String>,
    engagement_gap: Option<i64>,
    attitude: Option<i32>,
    last_assessed_at: Option<String>,
    review_due: bool,
    external: bool,
    open_commitments: i64,
}

/// `_resolve_name`: the name, whether it is hidden, whether the contact is gone.
fn named(person: &Person, contacts: &HashMap<String, String>, personal: bool) -> (Option<String>, bool, bool) {
    let own = Some(person.display_name.clone()).filter(|name| !name.is_empty());
    let (name, gone) = match &person.contact_id {
        None => (own, false),
        Some(contact) => match contacts.get(&contact.0).filter(|name| !name.is_empty()) {
            None => (None, true),
            Some(name) if person.is_group && own.is_some() => {
                (Some(format!("{} ({name})", person.display_name)), false)
            }
            Some(name) => (Some(name.clone()), false),
        },
    };
    let masked = person.is_confidential && !personal && !gone;
    (name.filter(|_| !masked), masked, gone)
}

const NONE: &str = "not_assessed";

/// How many open commitments name each stakeholder. A name that stands twice in one counts twice.
const OPEN: &str = "SELECT stakeholder_ids::text FROM oe_stakeholders_commitment \
     WHERE project_id = $1 AND status IN ('proposed', 'agreed', 'in_progress', 'breached')";

/// `stakeholder_views`, together with the assessments behind it.
async fn views(
    ctx: &Ctx,
    found: &Context,
    personal: bool,
    today: Date,
    method: &str,
) -> Result<(Vec<View>, History), Stop> {
    let people = people(ctx).await?;
    let history = history(ctx).await?;
    let linked = people.iter().filter_map(|person| person.contact_id.as_ref()).map(|id| id.0.clone()).collect();
    let contacts = contacts(ctx, linked).await?;
    let promised = promised(ctx).await?;
    let out =
        people.into_iter().map(|person| view(person, found, personal, today, method, &contacts, &history, &promised));
    Ok((out.collect(), history))
}

const ONE: &str = "SELECT id, project_id, code, display_name, category, contact_id, is_group, group_size_estimate, \
     parent_stakeholder_id, user_id, interests, expectations, concerns, relationship_owner_user_id, geo::text AS geo, \
     is_confidential, status, risk_id FROM oe_stakeholders_stakeholder WHERE project_id = $1 AND id = $2";

/// `_stakeholder_detail` after a write: the row as the transaction sees it, with what the write
/// does not touch. `geo` is what was sent, which Python still holds in the order it came.
pub(crate) async fn after_write(
    ctx: &Ctx,
    db: &mut PgConnection,
    found: &Context,
    id: &str,
    personal: bool,
    geo: Option<Value>,
) -> Result<View, Stop> {
    let person: Person = sqlx::query_as(ONE).bind(ctx.project()?).bind(id).fetch_one(db).await.map_err(failed)?;
    let history = history(ctx).await?;
    let linked = person.contact_id.iter().map(|id| id.0.clone()).collect();
    let contacts = contacts(ctx, linked).await?;
    let promised = promised(ctx).await?;
    let method = found.settings.analysis_method.clone();
    let day = time::OffsetDateTime::now_utc().date();
    let mut row = view(person, found, personal, day, &method, &contacts, &history, &promised);
    if geo.is_some() && !row.masked {
        row.geo = geo;
    }
    Ok(row)
}

async fn promised(ctx: &Ctx) -> Result<HashMap<String, i64>, Stop> {
    let open: Vec<Stored<Option<Vec<String>>>> =
        sqlx::query_scalar(OPEN).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut promised: HashMap<String, i64> = HashMap::new();
    for id in open.into_iter().filter_map(|ids| ids.0).flatten() {
        *promised.entry(id).or_default() += 1;
    }
    Ok(promised)
}

#[allow(clippy::too_many_arguments)]
fn view(
    person: Person,
    found: &Context,
    personal: bool,
    today: Date,
    method: &str,
    contacts: &HashMap<String, String>,
    history: &History,
    promised: &HashMap<String, i64>,
) -> View {
    let interval = found.settings.review_interval_days;
    let external = found.framework.external(&person.category);
    let (name, masked, anonymised) = named(&person, contacts, personal);
    let latest = history.of(&person).first();
    View {
        classification: history
            .by_method(&person, method)
            .map_or_else(|| Some(NONE.to_owned()), |row| row.classification.clone()),
        method_code: method.to_owned(),
        engagement_current: latest.and_then(|row| row.engagement_current.clone()),
        engagement_desired: latest.and_then(|row| row.engagement_desired.clone()),
        engagement_gap: history.gap(&person, &found.framework),
        attitude: history.attitude(&person),
        last_assessed_at: latest.map(|row| row.at.clone()),
        review_due: history.review_due(&person, external, interval, today),
        external,
        open_commitments: promised.get(&person.id.0).copied().unwrap_or_default(),
        name,
        masked,
        anonymised,
        display_name: if masked { String::new() } else { person.display_name },
        geo: person.geo.map(|geo| geo.0).filter(|_| !masked),
        id: person.id,
        project_id: person.project_id,
        code: person.code,
        category: person.category,
        contact_id: person.contact_id,
        is_group: person.is_group,
        group_size_estimate: person.group_size_estimate,
        parent_stakeholder_id: person.parent_stakeholder_id,
        user_id: person.user_id,
        interests: person.interests,
        expectations: person.expectations,
        concerns: person.concerns,
        relationship_owner_user_id: person.relationship_owner_user_id,
        is_confidential: person.is_confidential,
        status: person.status,
        risk_id: person.risk_id,
    }
}

const PERSONAL: &str = "stakeholders.read_personal";

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let (category, class) = (ctx.query("category"), ctx.query("classification"));
    let due = ask::flag(&ctx, "review_due")?;
    let archived = ask::flag(&ctx, "include_archived")?.unwrap_or(false);
    let day = today(&ctx)?;
    let offset = ask::whole(&ctx, "offset", 0, i64::from(i32::MAX))?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 1000)?.unwrap_or(200);
    let personal = ctx.holds(&user, PERSONAL)?;
    let found = context(&ctx).await?;
    let (mut rows, _) = views(&ctx, &found, personal, day, &found.settings.analysis_method).await?;
    rows.retain(|row| {
        (archived || row.status != "archived")
            && category.is_none_or(|category| row.category == category)
            && class.is_none_or(|class| row.classification.as_deref() == Some(class))
            && due.is_none_or(|due| row.review_due == due)
    });
    let total = rows.len();
    let (first, most) = (usize::try_from(offset).unwrap_or(usize::MAX), usize::try_from(limit).unwrap_or(0));
    let items: Vec<View> = rows.into_iter().skip(first).take(most).collect();
    Reply::json(&json!({"items": items, "total": total, "offset": offset, "limit": limit}))
}

/// The day in the query is not a parameter of this route.
pub(crate) async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let wanted = ctx.id("stakeholder_id")?;
    let personal = ctx.holds(&user, PERSONAL)?;
    let sql = "SELECT 1 FROM oe_stakeholders_stakeholder WHERE project_id = $1 AND id = $2";
    let known: Option<i32> =
        sqlx::query_scalar(sql).bind(ctx.project()?).bind(wanted).fetch_optional(&ctx.pool).await?;
    if known.is_none() {
        return Err(NAMED.not_found(&ctx, "stakeholder_not_found"));
    }
    let day = time::OffsetDateTime::now_utc().date();
    let found = context(&ctx).await?;
    let (rows, _) = views(&ctx, &found, personal, day, &found.settings.analysis_method).await?;
    let row = rows.into_iter().find(|row| row.id.0 == wanted).ok_or_else(|| missing("stakeholder_not_found"))?;
    Reply::json(&row)
}

/// `grid_position`: the two axes, the traits that are there, or the one scale.
fn position(dimensions: &[(&str, bool)], scores: &Record) -> Option<Value> {
    let of = |code: &str| scores.get(code).cloned().unwrap_or(Value::Null);
    let scales: Vec<&str> = dimensions.iter().filter(|(_, flag)| !flag).map(|(code, _)| *code).collect();
    if let [y, x, ..] = scales.as_slice() {
        return Some(json!({"x": of(x), "y": of(y), "x_dim": x, "y_dim": y}));
    }
    let traits: Vec<&str> = dimensions.iter().filter(|(_, flag)| *flag).map(|(code, _)| *code).collect();
    if !traits.is_empty() {
        let there: Vec<&str> = traits.into_iter().filter(|code| of(code) == Value::Bool(true)).collect();
        return Some(json!({"sets": there}));
    }
    scales.first().map(|x| json!({"x": of(x), "x_dim": x}))
}

pub(crate) async fn grid(ctx: Ctx, user: Principal) -> Outcome {
    let day = today(&ctx)?;
    let personal = ctx.holds(&user, PERSONAL)?;
    let found = context(&ctx).await?;
    let code = ctx.query("method").filter(|code| !code.is_empty()).unwrap_or(&found.settings.analysis_method);
    let unknown = Stop::Forward("a method the framework does not know");
    let Some(method) = found.framework.analysis_methods.iter().find(|method| method.code == code) else {
        return Err(unknown);
    };
    let whole = found.method(code).ok_or(unknown)?;
    let dimensions: Vec<(&str, bool)> = method.dimensions.iter().map(|d| (d.code.as_str(), d.form == "bool")).collect();
    let (rows, history) = views(&ctx, &found, personal, day, code).await?;
    let mut items = Vec::with_capacity(rows.len());
    for row in rows.into_iter().filter(|row| row.status != "archived") {
        let latest = history.0.get(&row.id.0).and_then(|all| all.iter().find(|a| a.method_code == code));
        let scores = latest.map(|a| &a.scores.0);
        let place = match scores {
            None => None,
            Some(Value::Object(scores)) => position(&dimensions, scores),
            Some(_) => return Err(Stop::Forward("scores of another form")),
        };
        let mut item = Map::new();
        for (name, value) in [
            ("stakeholder_id", json!(row.id)),
            ("code", json!(row.code)),
            ("name", json!(row.name)),
            ("masked", json!(row.masked)),
            ("anonymised", json!(row.anonymised)),
            ("category", json!(row.category)),
            ("classification", latest.map_or_else(|| json!(NONE), |a| json!(a.classification))),
            ("position", json!(place)),
            ("scores", json!(scores)),
            ("assessment_id", json!(latest.map(|a| &a.id))),
        ] {
            item.insert(name.to_owned(), value);
        }
        items.push(Value::Object(item));
    }
    Reply::json(&json!({
        "method_code": whole.get("code"),
        "method_version": whole.get("version"),
        "dimensions": whole.get("dimensions"),
        "classes": whole.get("classes"),
        "items": items,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn where_a_stakeholder_stands() {
        let scores = json!({"power": 4, "interest": 2, "urgency": true, "legitimacy": 1}).as_object().unwrap().clone();
        assert_eq!(
            position(&[("power", false), ("interest", false)], &scores),
            Some(json!({"x": 2, "y": 4, "x_dim": "interest", "y_dim": "power"}))
        );
        let traits = [("power", true), ("legitimacy", true), ("urgency", true)];
        assert_eq!(position(&traits, &scores), Some(json!({"sets": ["urgency"]})));
        assert_eq!(position(&[("influence", false)], &scores), Some(json!({"x": null, "x_dim": "influence"})));
        assert_eq!(position(&[], &scores), None);
    }
}
