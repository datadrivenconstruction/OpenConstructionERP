//! The options beside each other: the comparison, the criteria with their weights and the scores.
//! Weighted totals are computed on every read and never stored.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State, Stop, body,
    new_id,
    write::{Update, Written},
};
use rust_decimal::{Decimal, RoundingStrategy};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    READ,
    items::{catalogue_of, list_of, text_of},
    write::{EDITABLE, activity, editing, given, model, quiet, refused},
};

pub(crate) fn routes(m: Module) -> Module {
    let read = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let edit = Access::Project { permission: Some("delivery_model.edit"), rule: Rule::Shared };
    m.get("comparison", "/api/v1/delivery-model/projects/{project_id}/comparison", read, State::On, comparison)
        .get("list_options", "/api/v1/delivery-model/projects/{project_id}/options", read, State::On, list_options)
        .get("list_criteria", "/api/v1/delivery-model/projects/{project_id}/criteria", read, State::On, list_criteria)
        .write_body(
            "add_option",
            Method::POST,
            "/api/v1/delivery-model/projects/{project_id}/options",
            edit,
            State::On,
            add_option,
        )
        .write_body(
            "update_option",
            Method::PATCH,
            "/api/v1/delivery-model/projects/{project_id}/options/{option_id}",
            edit,
            State::On,
            update_option,
        )
        .write_body(
            "patch_weights",
            Method::PATCH,
            "/api/v1/delivery-model/projects/{project_id}/criteria",
            edit,
            State::On,
            patch_weights,
        )
        .write_body(
            "put_scores",
            Method::PUT,
            "/api/v1/delivery-model/projects/{project_id}/scores",
            edit,
            State::On,
            put_scores,
        )
        .write(
            "prefill_scores",
            Method::POST,
            "/api/v1/delivery-model/projects/{project_id}/scores/prefill",
            edit,
            State::On,
            prefill,
        )
}

#[derive(FromRow)]
struct Candidate {
    id: String,
    form_code: String,
    overrides: String,
    notes: String,
}

#[derive(FromRow)]
struct Criterion {
    id: String,
    code: String,
    weight: Decimal,
}

#[derive(FromRow)]
struct Score {
    id: String,
    option_id: String,
    criterion_id: String,
    score: i32,
    rationale: String,
}

#[derive(Serialize)]
struct Shown {
    id: String,
    form_code: String,
    form: Option<Map<String, Value>>,
    overrides: Map<String, Value>,
    customised: Vec<String>,
    notes: String,
    weighted_total: Option<String>,
}

#[derive(Serialize)]
struct Weighed {
    id: String,
    code: String,
    weight: String,
    name_key: Option<Value>,
    rationale_key: Option<Value>,
}

#[derive(Serialize)]
struct Given {
    option_id: String,
    criterion_code: Option<String>,
    score: i32,
    rationale: String,
}

#[derive(Serialize)]
struct Comparison {
    options: Vec<Shown>,
    criteria: Vec<Weighed>,
    scores: Vec<Given>,
    weights_total: String,
}

async fn candidates(db: &mut PgConnection, project: &str) -> Result<Vec<Candidate>, Stop> {
    Ok(sqlx::query_as(
        "SELECT id, form_code, overrides::text AS overrides, notes FROM oe_delivery_model_option \
          WHERE project_id = $1 ORDER BY sort_order, created_at",
    )
    .bind(project)
    .fetch_all(db)
    .await?)
}

async fn criteria(db: &mut PgConnection, project: &str) -> Result<Vec<Criterion>, Stop> {
    Ok(sqlx::query_as(
        "SELECT id, code, weight FROM oe_delivery_model_criterion WHERE project_id = $1 ORDER BY sort_order, code",
    )
    .bind(project)
    .fetch_all(db)
    .await?)
}

async fn scores(db: &mut PgConnection, project: &str) -> Result<Vec<Score>, Stop> {
    Ok(sqlx::query_as(
        "SELECT id, option_id, criterion_id, score, rationale FROM oe_delivery_model_score \
          WHERE project_id = $1 ORDER BY created_at",
    )
    .bind(project)
    .fetch_all(db)
    .await?)
}

/// The catalogue form with the overrides of the option over it.
pub(crate) fn effective(form: &Value, overrides: &Map<String, Value>) -> Result<Map<String, Value>, Stop> {
    const ODD: Stop = Stop::Forward("overrides of another form");
    let mut out = form.as_object().ok_or(ODD)?.clone();
    for (name, value) in overrides {
        *out.get_mut(name).ok_or(ODD)? = value.clone();
    }
    Ok(out)
}

/// The score of each option on 1 to 5; none while a criterion is not scored.
fn total(criteria: &[Criterion], scores: &[Score], option: &str) -> Option<String> {
    let sum: Decimal = criteria.iter().map(|criterion| criterion.weight).sum();
    let mut weighted = Decimal::ZERO;
    for criterion in criteria {
        let found = scores.iter().rfind(|s| s.option_id == option && s.criterion_id == criterion.id)?;
        weighted += criterion.weight * Decimal::from(found.score);
    }
    let mut out = weighted.checked_div(sum)?.round_dp_with_strategy(2, RoundingStrategy::MidpointNearestEven);
    out.rescale(2);
    Some(out.to_string())
}

/// `comparison`. `weights` are the weights a write has just taken, which keep the form they were sent in.
async fn compared(ctx: &Ctx, db: &mut PgConnection, weights: &[(String, Decimal)]) -> Result<Comparison, Stop> {
    let project = ctx.project()?;
    let catalogue = catalogue_of(ctx).await?;
    let options = candidates(db, project).await?;
    let mut criteria = criteria(db, project).await?;
    for criterion in &mut criteria {
        if let Some((_, weight)) = weights.iter().find(|(code, _)| *code == criterion.code) {
            criterion.weight = *weight;
        }
    }
    let scores = scores(db, project).await?;
    let code_of = |id: &str| criteria.iter().find(|c| c.id == id).map(|c| c.code.clone());
    let mut shown = Vec::with_capacity(options.len());
    for option in options {
        let overrides: Option<Map<String, Value>> =
            serde_json::from_str(&option.overrides).map_err(|_| Stop::Forward("overrides of another form"))?;
        let overrides = overrides.unwrap_or_default();
        let form = list_of(&catalogue, "forms").iter().find(|f| text_of(f, "code") == Some(&option.form_code));
        let form = form.map(|form| effective(form, &overrides)).transpose()?;
        let mut customised: Vec<String> = overrides.keys().cloned().collect();
        customised.sort();
        shown.push(Shown {
            weighted_total: total(&criteria, &scores, &option.id),
            id: option.id,
            form_code: option.form_code,
            form,
            overrides,
            customised,
            notes: option.notes,
        });
    }
    let given = scores
        .iter()
        .map(|s| Given {
            option_id: s.option_id.clone(),
            criterion_code: code_of(&s.criterion_id),
            score: s.score,
            rationale: s.rationale.clone(),
        })
        .collect();
    let weights_total = criteria.iter().map(|c| c.weight).fold(Decimal::ZERO, |sum, weight| sum + weight);
    let weighed = criteria
        .into_iter()
        .map(|c| {
            let known = list_of(&catalogue, "criteria").iter().find(|x| text_of(x, "code") == Some(&c.code));
            Weighed {
                name_key: known.and_then(|x| x.get("name_key")).cloned(),
                rationale_key: known.and_then(|x| x.get("rationale_key")).cloned(),
                id: c.id,
                code: c.code,
                weight: c.weight.to_string(),
            }
        })
        .collect();
    Ok(Comparison { options: shown, criteria: weighed, scores: given, weights_total: weights_total.to_string() })
}

/// `_leading_form`: the form with the highest total, the first of them on a tie.
pub(crate) async fn leading_form(ctx: &Ctx, db: &mut PgConnection) -> Result<Option<String>, Stop> {
    let mut best: Option<(Decimal, String)> = None;
    for option in compared(ctx, db, &[]).await?.options {
        let Some(total) = option.weighted_total.and_then(|total| total.parse::<Decimal>().ok()) else { continue };
        if best.as_ref().is_none_or(|(high, _)| total > *high) {
            best = Some((total, option.form_code));
        }
    }
    Ok(best.map(|(_, code)| code))
}

/// The comparison of a project whose plan is there.
async fn read(ctx: &Ctx) -> Result<Comparison, Stop> {
    let mut db = ctx.pool.acquire().await?;
    compared(ctx, &mut db, &[]).await
}

async fn comparison(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&read(&ctx).await?)
}

async fn list_options(ctx: Ctx, _: Principal) -> Outcome {
    crate::page(read(&ctx).await?.options)
}

#[derive(Serialize)]
struct Criteria {
    items: Vec<Weighed>,
    total: usize,
    offset: usize,
    limit: usize,
    weights_total: String,
}

fn criteria_page(comparison: Comparison) -> Outcome {
    let total = comparison.criteria.len();
    Reply::json(&Criteria {
        items: comparison.criteria,
        total,
        offset: 0,
        limit: total,
        weights_total: comparison.weights_total,
    })
}

async fn list_criteria(ctx: Ctx, _: Principal) -> Outcome {
    criteria_page(read(&ctx).await?)
}

/// `_editable`: the plan is there, held, and open for changes. Returns its state.
async fn editable(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<String, Stop> {
    editing(ctx, user)?;
    let status = model(ctx, change).await?;
    if !EDITABLE.contains(&status.as_str()) {
        return Err(refused());
    }
    Ok(status)
}

#[derive(Serialize)]
struct Added {
    id: String,
    form_code: String,
    overrides: Value,
    notes: String,
}

struct NewOption {
    form_code: String,
    notes: String,
}

impl Input for NewOption {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["form_code", "overrides", "notes"])?;
        let changed = |value: &Value| value.as_object().map(|fields| !fields.is_empty());
        if fields.get("overrides", changed)?.or(false)? {
            return Err(Stop::Forward("Python checks the overrides of a form"));
        }
        Ok(Self {
            form_code: fields.get("form_code", body::stripped(1, 64))?.required()?,
            notes: fields.get("notes", body::stripped(0, 5000))?.or(String::new())?,
        })
    }
}

async fn add_option(ctx: Ctx, user: Principal, new: NewOption, mut change: Change) -> Result<Written, Stop> {
    let status = editable(&ctx, &user, &mut change).await?;
    let project = ctx.project()?;
    let catalogue = catalogue_of(&ctx).await?;
    if !list_of(&catalogue, "forms").iter().any(|f| text_of(f, "code") == Some(&new.form_code)) {
        return Err(refused());
    }
    let there = candidates(change.db(), project).await?;
    if there.iter().any(|option| option.form_code == new.form_code) {
        return Err(refused());
    }
    let order = i32::try_from(there.len()).map_err(|_| refused())?;
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_delivery_model_option (id, created_at, updated_at, project_id, form_code, overrides, notes, \
         sort_order) VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, '{}', $5, $6)",
    )
    .bind(&id)
    .bind(&now)
    .bind(project)
    .bind(&new.form_code)
    .bind(&new.notes)
    .bind(order)
    .execute(change.db())
    .await?;
    let mut history = Vec::new();
    if status == "draft" {
        let moved: String = sqlx::query_scalar(
            "UPDATE oe_delivery_model_model SET status = 'under_evaluation', version = version + 1, \
             updated_at = $2::text::timestamptz WHERE project_id = $1 RETURNING id",
        )
        .bind(project)
        .bind(&now)
        .fetch_one(change.db())
        .await?;
        let mut metadata = Map::new();
        metadata.insert("transition_description".to_owned(), Value::from("evaluation started"));
        metadata.insert("project_id".to_owned(), Value::from(project));
        let row = Activity {
            entity_type: "delivery_model",
            entity_id: moved,
            action: "status_changed",
            module: None,
            metadata,
        };
        history.push(History::Moved { row, from: status, to: "under_evaluation".to_owned() });
    }
    history.push(activity("delivery_option", &id, "option_added", json!({"form": new.form_code})));
    let added = Added { id, form_code: new.form_code, overrides: json!({}), notes: new.notes };
    Ok(change.done(Reply::json(&added)?.created(), History::Several(history), quiet()))
}

struct OptionPatch {
    notes: Option<String>,
    sort_order: Option<i32>,
}

impl Input for OptionPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["overrides", "notes", "sort_order"])?;
        if fields.get("overrides", |value| Some(value.clone()))?.sent().is_some() {
            return Err(Stop::Forward("Python checks the overrides of a form"));
        }
        Ok(Self {
            notes: given(fields.get("notes", body::stripped(0, 5000))?)?,
            sort_order: given(fields.get("sort_order", body::whole(i32::MIN.into(), i32::MAX.into()))?)?
                .and_then(|order| i32::try_from(order).ok()),
        })
    }
}

async fn update_option(ctx: Ctx, user: Principal, patch: OptionPatch, mut change: Change) -> Result<Written, Stop> {
    editable(&ctx, &user, &mut change).await?;
    let id = ctx.id("option_id")?;
    let old: Option<(String, String, String, i32)> = sqlx::query_as(
        "SELECT form_code, overrides::text, notes, sort_order FROM oe_delivery_model_option \
          WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await?;
    let (form_code, overrides, notes, order) = old.ok_or_else(refused)?;
    let mut update = Update::new("oe_delivery_model_option");
    if let Some(new) = &patch.notes {
        update.set("notes", &notes, new.clone());
    }
    if let Some(new) = patch.sort_order {
        update.set("sort_order", &order, new);
    }
    update.run(id, change.db()).await?;
    let overrides = serde_json::from_str(&overrides).map_err(|_| Stop::Forward("overrides of another form"))?;
    let reply = Reply::json(&Added { id: id.to_owned(), form_code, overrides, notes: patch.notes.unwrap_or(notes) })?;
    let history = activity("delivery_option", id, "option_updated", Value::Null);
    Ok(change.done(reply, history, quiet()))
}

/// A weight as the column holds it: 0 to 100 with at most four places.
fn weight(text: &str) -> Option<Decimal> {
    let (whole, part) = text.split_once('.').map_or((text, None), |(whole, part)| (whole, Some(part)));
    let digits = |text: &str, most| (1..=most).contains(&text.len()) && text.bytes().all(|b| b.is_ascii_digit());
    if !digits(whole, 3) || whole.len() > 1 && whole.starts_with('0') || !part.is_none_or(|part| digits(part, 4)) {
        return None;
    }
    text.parse().ok().filter(|weight| *weight <= Decimal::ONE_HUNDRED)
}

struct Weights(Vec<(String, String, Decimal)>);

impl Input for Weights {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["weights"])?;
        let sent = fields.get("weights", |value| value.as_object().cloned())?.required()?;
        let mut out = Vec::with_capacity(sent.len());
        for (code, value) in sent {
            let text = value.as_str().ok_or_else(refused)?.to_owned();
            let parsed = weight(&text).ok_or_else(refused)?;
            out.push((code, text, parsed));
        }
        Ok(Self(out))
    }
}

async fn patch_weights(ctx: Ctx, user: Principal, Weights(sent): Weights, mut change: Change) -> Result<Written, Stop> {
    editable(&ctx, &user, &mut change).await?;
    let project = ctx.project()?;
    let rows = criteria(change.db(), project).await?;
    let mut metadata = Map::new();
    let mut taken = Vec::with_capacity(sent.len());
    for (code, text, parsed) in sent {
        let row = rows.iter().find(|row| row.code == code).ok_or_else(refused)?;
        if row.weight != parsed {
            let now = change.now().await?;
            sqlx::query(
                "UPDATE oe_delivery_model_criterion SET weight = $2, updated_at = $3::text::timestamptz \
                  WHERE id = $1",
            )
            .bind(&row.id)
            .bind(parsed)
            .bind(now)
            .execute(change.db())
            .await?;
        }
        metadata.insert(code.clone(), Value::from(text));
        taken.push((code, parsed));
    }
    let reply = criteria_page(compared(&ctx, change.db(), &taken).await?)?;
    let history = activity("delivery_model", project, "weights_updated", json!({"weights": metadata}));
    Ok(change.done(reply, history, quiet()))
}

struct Scored {
    option_id: String,
    criterion_code: String,
    score: i32,
    rationale: String,
}

struct Scores(Vec<Scored>);

impl Input for Scores {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["scores"])?;
        let sent = fields.get("scores", |value| value.as_array().cloned())?.required()?;
        let mut out = Vec::with_capacity(sent.len());
        for value in &sent {
            let one = Fields::of(value).ok_or_else(refused)?;
            one.only_known(&["option_id", "criterion_code", "score", "rationale"])?;
            let score = one.get("score", body::whole(1, 5))?.required()?;
            out.push(Scored {
                option_id: one.get("option_id", body::id)?.required()?,
                criterion_code: one.get("criterion_code", body::stripped(0, 64))?.required()?,
                score: i32::try_from(score).map_err(|_| refused())?,
                rationale: one.get("rationale", body::stripped(0, 2000))?.or(String::new())?,
            });
        }
        Ok(Self(out))
    }
}

/// A new score, each with a moment of its own as Python writes them.
async fn add_score(
    change: &mut Change,
    project: &str,
    pair: (&str, &str),
    score: i32,
    rationale: &str,
) -> Result<String, Stop> {
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_delivery_model_score (id, created_at, updated_at, project_id, option_id, criterion_id, score, \
         rationale) VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7)",
    )
    .bind(&id)
    .bind(now)
    .bind(project)
    .bind(pair.0)
    .bind(pair.1)
    .bind(score)
    .bind(rationale)
    .execute(change.db())
    .await?;
    Ok(id)
}

async fn put_scores(ctx: Ctx, user: Principal, Scores(sent): Scores, mut change: Change) -> Result<Written, Stop> {
    editable(&ctx, &user, &mut change).await?;
    let project = ctx.project()?;
    let options = candidates(change.db(), project).await?;
    let criteria = criteria(change.db(), project).await?;
    let mut held = scores(change.db(), project).await?;
    let count = sent.len();
    for one in sent {
        if !options.iter().any(|option| option.id == one.option_id) {
            return Err(refused());
        }
        let criterion = criteria.iter().find(|c| c.code == one.criterion_code).ok_or_else(refused)?.id.clone();
        let old = held.iter_mut().find(|s| s.option_id == one.option_id && s.criterion_id == criterion);
        if let Some(old) = old {
            let mut update = Update::new("oe_delivery_model_score");
            update.set("score", &old.score, one.score);
            update.set("rationale", &old.rationale, one.rationale.clone());
            update.run(&old.id, change.db()).await?;
            old.score = one.score;
            old.rationale = one.rationale;
        } else {
            let pair = (one.option_id.as_str(), criterion.as_str());
            let id = add_score(&mut change, project, pair, one.score, &one.rationale).await?;
            held.push(Score {
                id,
                option_id: one.option_id,
                criterion_id: criterion,
                score: one.score,
                rationale: one.rationale,
            });
        }
    }
    let reply = Reply::json(&compared(&ctx, change.db(), &[]).await?)?;
    let history = activity("delivery_model", project, "scores_updated", json!({"count": count}));
    Ok(change.done(reply, history, quiet()))
}

async fn prefill(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    editable(&ctx, &user, &mut change).await?;
    let project = ctx.project()?;
    let catalogue = catalogue_of(&ctx).await?;
    let options = candidates(change.db(), project).await?;
    let criteria = criteria(change.db(), project).await?;
    let held = scores(change.db(), project).await?;
    let mut count = 0;
    for option in &options {
        for criterion in &criteria {
            let default = list_of(&catalogue, "criteria")
                .iter()
                .find(|x| text_of(x, "code") == Some(&criterion.code))
                .and_then(|x| x.get("scores")?.get(&option.form_code)?.as_i64())
                .filter(|score| *score != 0);
            let scored = held.iter().any(|s| s.option_id == option.id && s.criterion_id == criterion.id);
            if let Some(default) = default
                && !scored
            {
                let score = i32::try_from(default).map_err(|_| refused())?;
                add_score(&mut change, project, (&option.id, &criterion.id), score, "").await?;
                count += 1;
            }
        }
    }
    let reply = Reply::json(&compared(&ctx, change.db(), &[]).await?)?;
    let history = activity("delivery_model", project, "scores_prefilled", json!({"count": count}));
    Ok(change.done(reply, history, quiet()))
}
