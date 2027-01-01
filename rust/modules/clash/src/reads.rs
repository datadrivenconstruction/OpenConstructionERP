//! One run with its rules, the profiles of a project, the models to pick from and what is derived
//! from the clashes of a run: clusters, groupings, figures, comparisons and suggestions. The
//! arithmetic is `clash/service.py`.

use std::collections::{BTreeMap, BTreeSet, HashMap};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, moment, projects,
    stored::{Fraction, failed, plain},
    text::{day, is_id},
};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{Entry, entries, ids, write};

const REFUSED: Stop = Stop::Forward("Python words this refusal");
const OTHER: Stop = Stop::Forward("a stored value of another shape");
const OPEN: [&str; 3] = ["new", "active", "reviewed"];
const SEVERITIES: [&str; 4] = ["critical", "high", "medium", "low"];

pub(crate) fn routes(module: Module) -> Module {
    let of_project = Access::Project { permission: Some("clash.read"), rule: Rule::Shared };
    let by_run =
        Access::NoProject { permission: Some("clash.read"), reason: "the handler checks the project of the run" };
    module
        .get("list_models", "/api/v1/clash/projects/{project_id}/models", of_project, State::On, models)
        .get("list_profiles", "/api/v1/clash/projects/{project_id}/profiles", of_project, State::On, profiles)
        .get("get_profile", "/api/v1/clash/projects/{project_id}/profiles/{profile_id}", of_project, State::On, profile)
        .get("get_run", "/api/v1/clash/projects/{project_id}/runs/{run_id}", of_project, State::On, one_run)
        .get(
            "list_rules",
            "/api/v1/clash/projects/{project_id}/runs/{run_id}/rules",
            of_project,
            State::On,
            rules_of_run,
        )
        .get(
            "list_clusters",
            "/api/v1/clash/projects/{project_id}/runs/{run_id}/clusters",
            of_project,
            State::On,
            clusters,
        )
        .get(
            "cluster_action_proposal",
            "/api/v1/clash/projects/{project_id}/runs/{run_id}/clusters/{cluster_id}/action-proposal",
            of_project,
            State::On,
            proposal,
        )
        .get(
            "grouped_summary",
            "/api/v1/clash/projects/{project_id}/runs/{run_id}/summary",
            of_project,
            State::On,
            grouped,
        )
        .get("get_kpi", "/api/v1/clash/projects/{project_id}/runs/{run_id}/kpi", of_project, State::On, kpi)
        .get(
            "compare_runs",
            "/api/v1/clash/projects/{project_id}/runs/{run_id}/compare",
            of_project,
            State::On,
            compare,
        )
        .get(
            "list_rule_suggestions",
            "/api/v1/clash/projects/{project_id}/runs/{run_id}/rule-suggestions",
            of_project,
            State::On,
            suggestions,
        )
        .get("run_signature_diff", "/api/v1/clash/runs/{run_id}/diff", by_run, State::On, diff)
}

// ── Models and profiles ──────────────────────────────────────────────────────

#[derive(Serialize, FromRow)]
struct Model {
    id: String,
    name: String,
    element_count: i32,
    status: Option<String>,
}

async fn models(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Model> = sqlx::query_as(
        "SELECT id, COALESCE(NULLIF(name, ''), 'Model') AS name, element_count, status FROM oe_bim_model \
         WHERE project_id = $1 ORDER BY created_at DESC, id",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn profiles(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<write::ProfileRow> =
        sqlx::query_as(write::PROFILES).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let shown = rows.into_iter().map(write::shown).collect::<Result<Vec<_>, _>>()?;
    Reply::json(&shown)
}

async fn profile(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<write::ProfileRow> = sqlx::query_as(write::PROFILE)
        .bind(ctx.id("profile_id")?)
        .bind(ctx.project()?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&write::shown(row.ok_or(REFUSED)?)?)
}

// ── A run ────────────────────────────────────────────────────────────────────

/// Python answers 404 for a run that is not of this project.
async fn known(ctx: &Ctx, project: &str, run: &str) -> Result<(), Stop> {
    let found: bool =
        sqlx::query_scalar(crate::RUN_OF_PROJECT).bind(run).bind(project).fetch_one(&ctx.pool).await.map_err(failed)?;
    if found { Ok(()) } else { Err(REFUSED) }
}

async fn run_of_path(ctx: &Ctx) -> Result<&str, Stop> {
    let run = ctx.id("run_id")?;
    known(ctx, ctx.project()?, run).await?;
    Ok(run)
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct MatrixCell<K> {
    a: K,
    b: K,
    count: i64,
    open_count: i64,
}

/// `ClashRunSummary`
#[derive(Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
struct Summary {
    disciplines: Vec<String>,
    matrix: Vec<MatrixCell<String>>,
    storeys: Vec<i64>,
    level_matrix: Vec<MatrixCell<i64>>,
    by_status: Map<String, Value>,
    by_type: Map<String, Value>,
    by_severity: Map<String, Value>,
}

fn summary(stored: &str) -> Result<Summary, Stop> {
    let value: Value = serde_json::from_str(stored).map_err(|_| OTHER)?;
    if !value.is_object() {
        return Err(OTHER);
    }
    let summary: Summary = serde_json::from_value(value).map_err(|_| OTHER)?;
    let counts = [&summary.by_status, &summary.by_type, &summary.by_severity];
    if !counts.iter().all(|map| map.values().all(Value::is_i64)) {
        return Err(OTHER);
    }
    Ok(summary)
}

#[derive(FromRow)]
struct RunRow {
    id: String,
    project_id: String,
    name: String,
    description: Option<String>,
    model_ids: String,
    clash_type: String,
    ignore_same_model: bool,
    tolerance_m: f64,
    clearance_m: f64,
    mode: String,
    discipline_filter: Option<String>,
    set_a: Option<String>,
    set_b: Option<String>,
    status: String,
    error: Option<String>,
    element_count: i32,
    total_clashes: i32,
    summary: String,
    rules: String,
    federation_id: Option<String>,
    created_by: String,
    created_at: String,
    completed_at: Option<String>,
}

const RUN: &str = concat!(
    "SELECT id, project_id, name, description, model_ids::text AS model_ids, clash_type, ignore_same_model, ",
    "tolerance_m::float8 AS tolerance_m, clearance_m::float8 AS clearance_m, mode, ",
    "discipline_filter::text AS discipline_filter, set_a::text AS set_a, set_b::text AS set_b, status, error, ",
    "element_count, total_clashes, summary::text AS summary, rules::text AS rules, federation_id, created_by, ",
    moment!("created_at"),
    " AS created_at, ",
    moment!("completed_at"),
    " AS completed_at FROM oe_clash_run WHERE id = $1 AND project_id = $2"
);

async fn one_run(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<RunRow> = sqlx::query_as(RUN)
        .bind(ctx.id("run_id")?)
        .bind(ctx.project()?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let row = row.ok_or(REFUSED)?;
    let models: Vec<String> = serde_json::from_str(&row.model_ids).map_err(|_| OTHER)?;
    ids(&models)?;
    if !plain(row.tolerance_m) || !plain(row.clearance_m) || row.federation_id.as_deref().is_some_and(|id| !is_id(id)) {
        return Err(OTHER);
    }
    Reply::json(&json!({
        "id": row.id,
        "project_id": row.project_id,
        "name": row.name,
        "description": row.description,
        "model_ids": models,
        "clash_type": row.clash_type,
        "ignore_same_model": row.ignore_same_model,
        "tolerance_m": row.tolerance_m,
        "clearance_m": row.clearance_m,
        "mode": row.mode,
        "discipline_filter": write::filter(row.discipline_filter.as_deref())?,
        "set_a": write::set(row.set_a.as_deref())?,
        "set_b": write::set(row.set_b.as_deref())?,
        "status": row.status,
        "error": row.error,
        "element_count": row.element_count,
        "total_clashes": row.total_clashes,
        "summary": summary(&row.summary)?,
        "rules": write::rule_list(&row.rules)?,
        "federation_id": row.federation_id,
        "created_by": row.created_by,
        "created_at": row.created_at,
        "completed_at": row.completed_at,
    }))
}

async fn stored_rules(ctx: &Ctx) -> Result<String, Stop> {
    let rules: Option<String> =
        sqlx::query_scalar("SELECT rules::text FROM oe_clash_run WHERE id = $1 AND project_id = $2")
            .bind(ctx.id("run_id")?)
            .bind(ctx.project()?)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    rules.ok_or(REFUSED)
}

async fn rules_of_run(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&write::rule_list(&stored_rules(&ctx).await?)?)
}

// ── Its clashes ──────────────────────────────────────────────────────────────

#[derive(FromRow)]
struct Found {
    id: String,
    a_name: String,
    b_name: String,
    a_discipline: String,
    b_discipline: String,
    a_element_system: String,
    b_element_system: String,
    a_storey: Option<i32>,
    b_storey: Option<i32>,
    clash_type: String,
    severity: String,
    status: String,
    penetration_m: f64,
    distance_m: f64,
    assigned_to: Option<String>,
    signature: String,
    cluster_id: Option<i32>,
    history: String,
    meta: String,
}

/// Python reads them in no stated order; this is the order they were made in.
/// In the order the table holds them: Python asks for none, and its counts and texts follow that order.
async fn clashes(ctx: &Ctx, run: &str) -> Result<Vec<Found>, Stop> {
    sqlx::query_as(
        "SELECT id, a_name, b_name, a_discipline, b_discipline, a_element_system, b_element_system, a_storey, \
         b_storey, clash_type, severity, status, penetration_m::float8 AS penetration_m, \
         distance_m::float8 AS distance_m, assigned_to, signature, cluster_id, history::text AS history, \
         meta::text AS meta FROM oe_clash_result WHERE run_id = $1",
    )
    .bind(run)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)
}

fn discipline(name: &str) -> String {
    let name = name.trim();
    if name.is_empty() { "Unassigned".to_owned() } else { name.to_owned() }
}

fn ordered(a: String, b: String) -> (String, String) {
    if a <= b { (a, b) } else { (b, a) }
}

fn pair(row: &Found) -> (String, String) {
    ordered(discipline(&row.a_discipline), discipline(&row.b_discipline))
}

#[derive(Default, Clone, Copy)]
struct Count {
    count: i64,
    open: i64,
}

impl Count {
    fn add(&mut self, row: &Found) {
        self.count += 1;
        self.open += i64::from(OPEN.contains(&row.status.as_str()));
    }
}

fn cells(counts: &BTreeMap<(String, String), Count>) -> Vec<Value> {
    counts.iter().map(|((a, b), c)| json!({"a": a, "b": b, "count": c.count, "open_count": c.open})).collect()
}

/// The discipline pair and the storey most members have, ties by the larger pair and the lower storey.
fn dominant(members: &[&Found]) -> ((String, String), Option<i32>) {
    let mut pairs: BTreeMap<(String, String), usize> = BTreeMap::new();
    let mut storeys: BTreeMap<i32, usize> = BTreeMap::new();
    for member in members {
        *pairs.entry(pair(member)).or_default() += 1;
        for storey in [member.a_storey, member.b_storey].into_iter().flatten() {
            *storeys.entry(storey).or_default() += 1;
        }
    }
    let top = pairs.into_iter().max_by(|a, b| a.1.cmp(&b.1).then_with(|| a.0.cmp(&b.0)));
    let storey = storeys.into_iter().max_by(|a, b| a.1.cmp(&b.1).then_with(|| b.0.cmp(&a.0)));
    (top.map(|(pair, _)| pair).unwrap_or_default(), storey.map(|(storey, _)| storey))
}

async fn cluster_rows(ctx: &Ctx, run: &str) -> Result<Vec<(i32, Option<String>, Option<i32>)>, Stop> {
    sqlx::query_as("SELECT cluster_id, label, size FROM oe_clash_cluster WHERE run_id = $1 ORDER BY cluster_id")
        .bind(run)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)
}

async fn clusters(ctx: Ctx, _: Principal) -> Outcome {
    let run = run_of_path(&ctx).await?;
    let clusters = cluster_rows(&ctx, run).await?;
    let rows = if clusters.is_empty() { Vec::new() } else { clashes(&ctx, run).await? };
    let mut out = Vec::with_capacity(clusters.len());
    for (cluster, label, size) in clusters {
        let members: Vec<&Found> = rows.iter().filter(|row| row.cluster_id == Some(cluster)).collect();
        let ((a, b), storey) = dominant(&members);
        let size = match size {
            Some(size) if size != 0 => i64::from(size),
            _ => i64::try_from(members.len()).map_err(|_| OTHER)?,
        };
        out.push(json!({
            "cluster_id": cluster,
            "label": label.unwrap_or_default(),
            "size": size,
            "dominant_disciplines": [a, b],
            "storey": storey,
        }));
    }
    Reply::json(&out)
}

async fn proposal(ctx: Ctx, _: Principal) -> Outcome {
    let run = run_of_path(&ctx).await?;
    let target = ctx.query("target").unwrap_or("punchlist");
    let word = ctx.word("cluster_id")?;
    let cluster: i32 = word.parse().ok().filter(|n: &i32| n.to_string() == word).ok_or(REFUSED)?;
    if target != "punchlist" && target != "task" {
        return Err(REFUSED);
    }
    let rows = clashes(&ctx, run).await?;
    let members: Vec<&Found> = rows.iter().filter(|row| row.cluster_id == Some(cluster)).collect();
    if members.is_empty() {
        return Err(REFUSED);
    }
    let label = cluster_rows(&ctx, run).await?.into_iter().find(|c| c.0 == cluster).and_then(|c| c.1);
    let ((a, b), storey) = dominant(&members);
    let rank = |member: &&Found| SEVERITIES.iter().position(|s| *s == member.severity.trim()).unwrap_or(2);
    let worst = SEVERITIES[members.iter().map(rank).min().unwrap_or(3)];
    let n = members.len();
    let label = match label.as_deref().map(str::trim) {
        Some(label) if !label.is_empty() => label.to_owned(),
        _ => format!("{a} x {b}"),
    };
    let title: String = format!("Coordinate clash group: {label}").chars().take(255).collect();
    // The most frequent assignee, the first met on a tie.
    let mut assignees: Vec<(&str, usize)> = Vec::new();
    for name in members.iter().filter_map(|m| m.assigned_to.as_deref().map(str::trim)).filter(|n| !n.is_empty()) {
        match assignees.iter_mut().find(|known| known.0 == name) {
            Some(known) => known.1 += 1,
            None => assignees.push((name, 1)),
        }
    }
    let assignee = assignees.iter().rev().max_by_key(|known| known.1).map(|known| known.0);
    let named = |name: &str| {
        let name = name.trim();
        if name.is_empty() { "?".to_owned() } else { name.to_owned() }
    };
    let level = storey.map(|storey| format!(" on Level {storey}")).unwrap_or_default();
    let mut lines = vec![
        format!("Auto-drafted from a {n}-clash coordination group."),
        format!("Dominant interference: {a} vs {b}{level}"),
        format!("Highest severity in group: {worst}."),
        String::new(),
        "Representative element pairs:".to_owned(),
    ];
    for m in members.iter().take(5) {
        let kind = m.clash_type.trim();
        let kind = if kind.is_empty() { "hard" } else { kind };
        lines.push(format!("- {} vs {} ({kind})", named(&m.a_name), named(&m.b_name)));
    }
    if n > 5 {
        lines.push(format!("- ... and {} more", n - 5));
    }
    let description: String = lines.join("\n").chars().take(5000).collect();
    let mut confidence = 0.35_f64;
    if a != "Unassigned" && b != "Unassigned" {
        confidence += 0.25;
    }
    if storey.is_some() {
        confidence += 0.15;
    }
    if worst == "critical" || worst == "high" {
        confidence += 0.15;
    }
    if n >= 5 {
        confidence += 0.1;
    }
    let confidence: f64 = format!("{:.2}", confidence.min(1.0)).parse().map_err(|_| OTHER)?;
    let (mut linked, mut action, mut of_target) = (false, Value::Null, Value::Null);
    for member in &members {
        let meta: Value = serde_json::from_str(&member.meta).map_err(|_| OTHER)?;
        let Some(link) = meta.get("linked_action").and_then(Value::as_object) else { continue };
        let Some(id) = link.get("action_id").filter(|id| oe_core::json::truthy(id)) else { continue };
        let target = link.get("target").cloned().unwrap_or(Value::Null);
        if !id.is_string() || !(target.is_string() || target.is_null()) {
            return Err(OTHER);
        }
        (linked, action, of_target) = (true, id.clone(), target);
        break;
    }
    Reply::json(&json!({
        "cluster_id": cluster,
        "target": target,
        "title": title,
        "description": description,
        "priority": worst,
        "suggested_assignee": assignee,
        "member_count": n,
        "dominant_disciplines": [a, b],
        "storey": storey,
        "max_severity": worst,
        "confidence": confidence,
        "already_linked": linked,
        "existing_action_id": action,
        "existing_action_target": of_target,
    }))
}

async fn grouped(ctx: Ctx, _: Principal) -> Outcome {
    let run = run_of_path(&ctx).await?;
    let known = ["level", "level_discipline", "discipline_system"];
    let dimension = ctx.query("dimension").filter(|asked| known.contains(asked)).unwrap_or("discipline_pair");
    let rows = clashes(&ctx, run).await?;
    let has_system_data =
        rows.iter().any(|r| !r.a_element_system.trim().is_empty() || !r.b_element_system.trim().is_empty());
    let (mut disciplines, mut matrix) = (BTreeSet::new(), Vec::new());
    let (mut levels, mut level_disciplines) = (Vec::new(), Vec::new());
    let (mut systems, mut system_matrix) = (BTreeSet::new(), Vec::new());
    match dimension {
        "level" => {
            // `None` sorts first here and last in the answer.
            let mut buckets: BTreeMap<Option<i32>, Count> = BTreeMap::new();
            for row in &rows {
                let lowest = [row.a_storey, row.b_storey].into_iter().flatten().min();
                buckets.entry(lowest).or_default().add(row);
            }
            let without = buckets.remove(&None);
            let all = buckets.into_iter().chain(without.map(|count| (None, count)));
            levels = all
                .map(|(storey, c)| {
                    let key = storey.map_or_else(|| "(no level)".to_owned(), |storey| storey.to_string());
                    json!({"key": key, "count": c.count, "open_count": c.open})
                })
                .collect();
        }
        "level_discipline" => {
            let mut per_level: BTreeMap<i32, BTreeMap<(String, String), Count>> = BTreeMap::new();
            for row in &rows {
                let (Some(a), Some(b)) = (row.a_storey, row.b_storey) else { continue };
                per_level.entry(a.min(b)).or_default().entry(pair(row)).or_default().add(row);
            }
            level_disciplines =
                per_level.iter().map(|(level, counts)| json!({"level": level, "cells": cells(counts)})).collect();
        }
        "discipline_system" => {
            let joined = |name: &str, system: &str| {
                let (name, system) = (discipline(name), system.trim());
                if system.is_empty() { name } else { format!("{name} · {system}") }
            };
            let mut counts: BTreeMap<(String, String), Count> = BTreeMap::new();
            for row in &rows {
                let (a, b) = ordered(
                    joined(&row.a_discipline, &row.a_element_system),
                    joined(&row.b_discipline, &row.b_element_system),
                );
                systems.insert(a.clone());
                systems.insert(b.clone());
                counts.entry((a, b)).or_default().add(row);
            }
            system_matrix = cells(&counts);
        }
        _ => {
            let mut counts: BTreeMap<(String, String), Count> = BTreeMap::new();
            for row in &rows {
                let (a, b) = pair(row);
                disciplines.insert(a.clone());
                disciplines.insert(b.clone());
                counts.entry((a, b)).or_default().add(row);
            }
            matrix = cells(&counts);
        }
    }
    Reply::json(&json!({
        "dimension": dimension,
        "disciplines": disciplines,
        "matrix": matrix,
        "levels": levels,
        "level_disciplines": level_disciplines,
        "systems": systems,
        "system_matrix": system_matrix,
        "has_system_data": has_system_data,
    }))
}

/// A moment as the history writes it. Python reads other spellings too.
fn written(ts: &str) -> bool {
    let bytes = ts.as_bytes();
    let number = |at: usize| ts.get(at..at + 2).and_then(|part| part.parse::<u8>().ok());
    (bytes.len() == 25 || bytes.len() == 32 && bytes[19] == b'.')
        && ts.is_ascii()
        && ts.ends_with("+00:00")
        && day(&ts[..10]).is_some()
        && bytes[10] == b'T'
        && bytes[13] == b':'
        && bytes[16] == b':'
        && number(11).is_some_and(|h| h < 24)
        && number(14).is_some_and(|m| m < 60)
        && number(17).is_some_and(|s| s < 60)
        && bytes[20..bytes.len().max(26) - 6].iter().all(u8::is_ascii_digit)
}

/// The mean hours from a clash being made to its first move to resolved.
async fn hours_to_resolve(ctx: &Ctx, rows: &[Found]) -> Result<Option<f64>, Stop> {
    let (mut ids, mut moments) = (Vec::new(), Vec::new());
    for row in rows {
        let history: Vec<Entry> = entries(&row.history)?;
        let first = history
            .iter()
            .filter(|h| h.field.to_lowercase() == "status")
            .filter(|h| h.after.as_deref().is_some_and(|after| after.to_lowercase() == "resolved"))
            .map(|h| h.ts.as_str())
            .filter(|ts| !ts.is_empty())
            .min();
        if let Some(ts) = first {
            if !written(ts) {
                return Err(OTHER);
            }
            ids.push(row.id.clone());
            moments.push(ts.to_owned());
        }
    }
    if ids.is_empty() {
        return Ok(None);
    }
    let seconds: Vec<f64> = sqlx::query_scalar(
        "SELECT EXTRACT(EPOCH FROM (t.ts::timestamptz - r.created_at))::float8 \
         FROM unnest($1::text[], $2::text[]) WITH ORDINALITY AS t(id, ts, n) \
         JOIN oe_clash_result r ON r.id = t.id ORDER BY t.n",
    )
    .bind(&ids)
    .bind(&moments)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    // Python's `sum` of floats carries the rounding error along.
    let (mut sum, mut carried, mut samples) = (0.0_f64, 0.0_f64, 0_u32);
    for hours in seconds.into_iter().map(|s| s / 3600.0).filter(|hours| *hours >= 0.0) {
        let next = sum + hours;
        carried += if sum.abs() >= hours.abs() { (sum - next) + hours } else { (hours - next) + sum };
        sum = next;
        samples += 1;
    }
    if samples == 0 {
        return Ok(None);
    }
    let mean: f64 = format!("{:.3}", (sum + carried) / f64::from(samples)).parse().map_err(|_| OTHER)?;
    Ok(Some(mean))
}

#[derive(Serialize, Clone)]
struct PairStat {
    a: String,
    b: String,
    count: i64,
    open_count: i64,
    open_share: f64,
}

async fn kpi(ctx: Ctx, _: Principal) -> Outcome {
    let run = run_of_path(&ctx).await?;
    let rows = clashes(&ctx, run).await?;
    let (mut by_status, mut by_severity, mut by_type) = (Map::new(), Map::new(), Map::new());
    for severity in SEVERITIES {
        by_severity.insert(severity.to_owned(), Value::from(0));
    }
    let add = |counts: &mut Map<String, Value>, key: &str| {
        let count = counts.get(key).and_then(Value::as_i64).unwrap_or(0);
        counts.insert(key.to_owned(), Value::from(count + 1));
    };
    let or = |value: &str, other: &'static str| if value.is_empty() { other.to_owned() } else { value.to_owned() };
    let mut counts: BTreeMap<(String, String), Count> = BTreeMap::new();
    for row in &rows {
        add(&mut by_status, &or(&row.status, "new"));
        add(&mut by_severity, &or(&row.severity, "medium"));
        add(&mut by_type, &or(&row.clash_type, "hard"));
        let cell = counts.entry(pair(row)).or_default();
        cell.count += 1;
        cell.open += i64::from(OPEN.contains(&or(&row.status, "new").as_str()));
    }
    let mut pairs = Vec::with_capacity(counts.len());
    for ((a, b), c) in counts {
        let share = f64::from(u32::try_from(c.open).map_err(|_| OTHER)?)
            / f64::from(u32::try_from(c.count).map_err(|_| OTHER)?);
        let open_share = format!("{share:.4}").parse().map_err(|_| OTHER)?;
        pairs.push(PairStat { a, b, count: c.count, open_count: c.open, open_share });
    }
    let mut top = pairs.clone();
    // Stable, so pairs of one size stay in the order of their names.
    top.sort_by(|a, b| b.count.cmp(&a.count).then(b.open_count.cmp(&a.open_count)));
    top.truncate(5);
    Reply::json(&json!({
        "total": rows.len(),
        "by_status": by_status,
        "by_severity": by_severity,
        "by_type": by_type,
        "by_discipline_pair": pairs,
        "mttr_hours": hours_to_resolve(&ctx, &rows).await?,
        "top_clashing_pairs": top,
    }))
}

fn brief(row: &Found) -> Result<Value, Stop> {
    if !is_id(&row.id) {
        return Err(OTHER);
    }
    Ok(json!({
        "id": row.id,
        "a_name": row.a_name,
        "b_name": row.b_name,
        "clash_type": row.clash_type,
        "severity": if row.severity.is_empty() { "medium" } else { &row.severity },
        "penetration_m": Fraction(row.penetration_m),
        "distance_m": Fraction(row.distance_m),
        "status": row.status,
        "assigned_to": row.assigned_to,
    }))
}

fn by_signature(rows: &[Found]) -> BTreeMap<&str, &Found> {
    let mut found = BTreeMap::new();
    for row in rows.iter().filter(|row| !row.signature.is_empty()) {
        found.entry(row.signature.as_str()).or_insert(row);
    }
    found
}

async fn compare(ctx: Ctx, _: Principal) -> Outcome {
    let run = run_of_path(&ctx).await?;
    let base = ctx.query("base_run_id").filter(|id| is_id(id)).ok_or(REFUSED)?;
    known(&ctx, ctx.project()?, base).await?;
    let (now, before) = (clashes(&ctx, run).await?, clashes(&ctx, base).await?);
    let (current, earlier) = (by_signature(&now), by_signature(&before));
    let new = current
        .iter()
        .filter(|(signature, _)| !earlier.contains_key(*signature))
        .map(|(_, row)| brief(row))
        .collect::<Result<Vec<_>, _>>()?;
    let resolved = earlier
        .iter()
        .filter(|(signature, _)| !current.contains_key(*signature))
        .map(|(_, row)| brief(row))
        .collect::<Result<Vec<_>, _>>()?;
    let persistent = current
        .iter()
        .filter_map(|(signature, row)| earlier.get(signature).map(|old| (row, old)))
        .map(|(row, old)| Ok(json!({"current": brief(row)?, "base": brief(old)?})))
        .collect::<Result<Vec<_>, Stop>>()?;
    let stats = json!({
        "new": new.len(),
        "resolved": resolved.len(),
        "persistent": persistent.len(),
        "base_total": before.len(),
        "current_total": now.len(),
    });
    Reply::json(&json!({"new": new, "resolved": resolved, "persistent": persistent, "stats": stats}))
}

async fn suggestions(ctx: Ctx, _: Principal) -> Outcome {
    let stored = stored_rules(&ctx).await?;
    let stored: Value = serde_json::from_str(&stored).map_err(|_| OTHER)?;
    let mut covered = Vec::new();
    for rule in stored.as_array().into_iter().flatten().filter_map(Value::as_object) {
        let side = |name: &str| match rule.get(name) {
            None | Some(Value::Null) => Ok(String::new()),
            Some(Value::String(text)) => Ok(text.trim().to_lowercase()),
            Some(_) => Err(OTHER),
        };
        let (a, b) = (side("discipline_a")?, side("discipline_b")?);
        if !a.is_empty() && !b.is_empty() {
            covered.push(ordered(a, b));
        }
    }
    // Per pair: how many were set aside as false, and the deepest of them.
    let mut set_aside: BTreeMap<(String, String), (usize, f64)> = BTreeMap::new();
    for row in clashes(&ctx, ctx.id("run_id")?).await? {
        let mut false_positive = row.status == "ignored";
        if !false_positive {
            let history: Vec<Entry> = entries(&row.history)?;
            false_positive = history
                .iter()
                .any(|h| matches!(h.field.to_lowercase().as_str(), "fp_flag" | "flag_fp" | "false_positive"));
        }
        if false_positive {
            let seen = set_aside.entry(pair(&row)).or_insert((0, 0.0));
            *seen = (seen.0 + 1, seen.1.max(row.penetration_m));
        }
    }
    let top = set_aside
        .into_iter()
        .filter(|(pair, _)| !covered.contains(pair))
        .max_by(|a, b| a.1.0.cmp(&b.1.0).then_with(|| a.0.cmp(&b.0)));
    let Some(((a, b), (count, deepest))) = top.filter(|(_, seen)| seen.0 >= 3) else {
        return Reply::json(&Vec::<Value>::new());
    };
    let mut tolerance = 0.05_f64;
    if deepest > 0.0 {
        let widened: f64 = format!("{:.3}", deepest + 0.01).parse().map_err(|_| OTHER)?;
        tolerance = widened.clamp(0.05, 0.5);
    }
    let rule = json!({
        "id": format!("sugg-{a}-{b}"),
        "discipline_a": a,
        "discipline_b": b,
        "tolerance_m": tolerance,
        "severity_override": null,
        "enabled": true,
    });
    // The suggested rule is validated like a sent one.
    if a.chars().count() > 64 || b.chars().count() > 64 || a.chars().count() + b.chars().count() > 58 {
        return Err(OTHER);
    }
    let reason = format!("{count} false positives on {a} × {b} - widen tolerance to {tolerance} m");
    Reply::json(&[json!({"rule": rule, "reason": reason, "fp_count": count})])
}

// ── Against the issues of the project ────────────────────────────────────────

async fn signatures(ctx: &Ctx, run: &str) -> Result<Vec<String>, Stop> {
    sqlx::query_scalar("SELECT DISTINCT signature_hash FROM oe_clash_result WHERE run_id = $1 AND signature_hash <> ''")
        .bind(run)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)
}

async fn diff(ctx: Ctx, user: Principal) -> Outcome {
    let run = ctx.id("run_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_clash_run WHERE id = $1")
        .bind(run)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let project = project.ok_or(REFUSED)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let current = signatures(&ctx, run).await?;
    let issues: Vec<(String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT signature_hash, status, first_seen_run_id FROM oe_clash_issue \
         WHERE project_id = $1 AND signature_hash = ANY($2)",
    )
    .bind(&project)
    .bind(&current)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let previous: Option<String> = sqlx::query_scalar(
        "SELECT id FROM oe_clash_run WHERE project_id = $1 AND id <> $2 AND status = 'completed' \
         ORDER BY created_at DESC, id LIMIT 1",
    )
    .bind(&project)
    .bind(run)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let before: BTreeSet<String> = match &previous {
        Some(previous) => signatures(&ctx, previous).await?.into_iter().collect(),
        None => BTreeSet::new(),
    };
    let by_hash: HashMap<String, (Option<String>, Option<String>)> =
        issues.iter().map(|(hash, status, first)| (hash.clone(), (status.clone(), first.clone()))).collect();
    if by_hash.len() != issues.len() {
        return Err(Stop::Forward("two issues of one signature"));
    }
    let (mut new, mut persisted, mut reopened, mut ignored) = (0, 0, 0, 0);
    for (hash, (status, first)) in &by_hash {
        if status.as_deref().unwrap_or_default().eq_ignore_ascii_case("ignored") {
            ignored += 1;
        } else if first.as_deref() == Some(run) {
            new += 1;
        } else if before.contains(hash) {
            persisted += 1;
        } else if previous.is_some() {
            reopened += 1;
        }
    }
    let resolved: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_clash_issue WHERE project_id = $1 AND resolved_run_id = $2")
            .bind(&project)
            .bind(run)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
    Reply::json(&json!({
        "new": new,
        "persisted": persisted,
        "resolved": resolved,
        "reopened": reopened,
        "ignored": ignored,
    }))
}
