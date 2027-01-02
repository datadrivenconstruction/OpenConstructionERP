//! The register of licences and certificates, what a project demands, and who falls short.
//!
//! Personnel documents share the table and are read through the staffing file only, so every
//! query here leaves them out. Which status a credential has follows from the day it is asked on.

use std::collections::{HashMap, HashSet};

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, projects,
    stored::{Id, Record, Stored},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

mod checks;
mod generated;
mod write;

use generated::*;

const READ: &str = "credentials.read";

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let of_record =
        Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the credential" };
    let by_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let new = Access::ProjectInBody { permission: Some("credentials.create"), rule: Rule::Shared };
    let checking = Access::NoProject {
        permission: Some("credentials.update"),
        reason: "the handler checks the project of the credential",
    };
    generated::declare(Module::new("credentials"))
        .write_body(
            "create_requirement",
            Method::POST,
            "/api/v1/credentials/requirements/",
            new,
            State::On,
            write::create_requirement,
        )
        .write_body(
            "update_requirement",
            Method::PATCH,
            "/api/v1/credentials/requirements/{requirement_id}/",
            by_record("credentials.update"),
            State::On,
            write::update_requirement,
        )
        .write(
            "delete_requirement",
            Method::DELETE,
            "/api/v1/credentials/requirements/{requirement_id}/",
            by_record("credentials.delete"),
            State::On,
            write::delete_requirement,
        )
        .write(
            "delete_credential",
            Method::DELETE,
            "/api/v1/credentials/{credential_id}/",
            by_record("credentials.delete"),
            State::On,
            write::delete_credential,
        )
        .write_body(
            "create_credential",
            Method::POST,
            "/api/v1/credentials/",
            Access::ProjectInBody { permission: Some("credentials.create"), rule: Rule::Shared },
            State::On,
            alerts::create_credential,
        )
        .write_body(
            "update_credential",
            Method::PATCH,
            "/api/v1/credentials/{credential_id}/",
            by_record("credentials.update"),
            State::On,
            alerts::update_credential,
        )
        .write(
            "refresh_statuses",
            Method::POST,
            "/api/v1/credentials/refresh-statuses/",
            Access::Project { permission: Some("credentials.update"), rule: Rule::Shared },
            State::On,
            alerts::refresh_statuses,
        )
        .write_body(
            "verify_credential",
            Method::POST,
            "/api/v1/credentials/{credential_id}/verify/",
            checking,
            State::On,
            left::verify,
        )
        .get("get_meta", "/api/v1/credentials/meta", Access::Permission(READ), State::On, get_meta)
        .get("list_credentials", "/api/v1/credentials/", of_project, State::On, list_credentials)
        .reading(|ctx| ask::id(ctx, "holder_user_id").map(drop))
        .get("list_expiring_soon", "/api/v1/credentials/expiring-soon/", of_project, State::On, list_expiring_soon)
        .reading(|ctx| ask::whole(ctx, "limit", 1, 200).map(drop))
        .get("get_compliance", "/api/v1/credentials/compliance/", of_project, State::On, get_compliance)
        .get("validate_register", "/api/v1/credentials/validate/", of_project, State::On, checks::validate_register)
        .get("get_summary", "/api/v1/credentials/summary/", of_project, State::On, get_summary)
        .get("get_credential", "/api/v1/credentials/{credential_id}/", of_record, State::On, get_credential)
}

/// Code, then the label in English, German, Spanish and Russian.
type Label = [&'static str; 5];

const TYPES: [Label; 20] = [
    [
        "professional_license",
        "Professional licence",
        "Berufszulassung",
        "Licencia profesional",
        "Профессиональная лицензия",
    ],
    ["certification", "Certification", "Zertifizierung", "Certificación", "Сертификация"],
    [
        "statutory_membership",
        "Statutory membership",
        "Gesetzliche Mitgliedschaft",
        "Membresía obligatoria",
        "Обязательное членство",
    ],
    [
        "professional_indemnity",
        "Professional indemnity",
        "Berufshaftpflicht",
        "Seguro de responsabilidad profesional",
        "Профессиональная ответственность",
    ],
    ["registration", "Registration", "Registrierung", "Registro", "Регистрация"],
    ["training", "Training record", "Schulungsnachweis", "Registro de formación", "Обучение"],
    ["accreditation", "Accreditation", "Akkreditierung", "Acreditación", "Аккредитация"],
    ["wsl_clearance", "Wsl Clearance", "Wsl Clearance", "Wsl Clearance", "Wsl Clearance"],
    ["wsib_clearance", "Wsib Clearance", "Wsib Clearance", "Wsib Clearance", "Wsib Clearance"],
    ["wcb_clearance", "Wcb Clearance", "Wcb Clearance", "Wcb Clearance", "Wcb Clearance"],
    [
        "attestation_revenu_quebec",
        "Attestation Revenu Quebec",
        "Attestation Revenu Quebec",
        "Attestation Revenu Quebec",
        "Attestation Revenu Quebec",
    ],
    ["employment_contract", "Employment contract", "Arbeitsvertrag", "Contrato de trabajo", "Трудовой договор"],
    ["work_permit", "Work permit", "Arbeitserlaubnis", "Permiso de trabajo", "Разрешение на работу"],
    ["residence_permit", "Residence permit", "Aufenthaltstitel", "Permiso de residencia", "Вид на жительство"],
    [
        "identity_document",
        "Passport or identity document",
        "Reisepass oder Ausweis",
        "Pasaporte o documento de identidad",
        "Паспорт или удостоверение личности",
    ],
    ["visa", "Visa", "Visum", "Visado", "Виза"],
    [
        "occupational_health",
        "Occupational health certificate",
        "Arbeitsmedizinische Bescheinigung",
        "Certificado de salud laboral",
        "Справка медосмотра",
    ],
    [
        "right_to_work_check",
        "Right to work check",
        "Prüfung der Arbeitsberechtigung",
        "Verificación del derecho a trabajar",
        "Проверка права на работу",
    ],
    [
        "posting_certificate",
        "Posting certificate",
        "Entsendebescheinigung",
        "Certificado de desplazamiento",
        "Справка о командировании",
    ],
    ["other", "Other", "Sonstige", "Otro", "Другое"],
];

const STATUSES: [Label; 5] = [
    ["active", "Active", "Aktiv", "Activa", "Действует"],
    ["expiring_soon", "Expiring soon", "Läuft bald ab", "Vence pronto", "Скоро истекает"],
    ["expired", "Expired", "Abgelaufen", "Vencida", "Истекла"],
    ["suspended", "Suspended", "Ausgesetzt", "Suspendida", "Приостановлена"],
    ["revoked", "Revoked", "Widerrufen", "Revocada", "Отозвана"],
];

fn labelled(rows: &[Label], language: &str) -> Vec<Value> {
    let at = match language {
        "de" => 2,
        "es" => 3,
        "ru" => 4,
        _ => 1,
    };
    rows.iter().map(|row| json!({ "code": row[0], "label": row[at] })).collect()
}

async fn get_meta(ctx: Ctx, _user: Principal) -> Outcome {
    Reply::json(&json!({
        "credential_types": labelled(&TYPES, ctx.language),
        "holder_kinds": ["person", "company"],
        "statuses": labelled(&STATUSES, ctx.language),
    }))
}

macro_rules! today {
    () => {
        "(now() AT TIME ZONE 'UTC')::date"
    };
}

/// The status a credential has today. A suspension or revocation stays whatever the dates say.
macro_rules! derived {
    () => {
        concat!(
            "(CASE WHEN t.status IN ('suspended', 'revoked') THEN t.status ",
            "WHEN t.valid_until IS NULL THEN 'active' ",
            "WHEN t.valid_until < ",
            today!(),
            " THEN 'expired' WHEN t.valid_until - ",
            today!(),
            " <= GREATEST(t.notify_days_before, 0) THEN 'expiring_soon' ELSE 'active' END)"
        )
    };
}

/// Documents about a person, which the register does not show.
macro_rules! in_register {
    () => {
        "t.credential_type NOT IN ('employment_contract', 'work_permit', 'residence_permit', 'identity_document', \
         'visa', 'occupational_health', 'right_to_work_check', 'posting_certificate')"
    };
}

pub(crate) use in_register;

macro_rules! credential {
    () => {
        concat!(
            "SELECT t.id, t.project_id, t.holder_name, t.holder_kind, t.holder_user_id, t.credential_type, ",
            "t.discipline, t.authority, t.identifier, t.jurisdiction, t.issued_at::text AS issued_at, ",
            "t.valid_until::text AS valid_until, t.notify_days_before, t.notification_obligation_days, ",
            "t.notification_trigger, ",
            derived!(),
            " AS status, t.notes, t.metadata::text AS metadata, t.verified_by, t.verified_at::text AS verified_at, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at, t.valid_until - ",
            today!(),
            " AS days_until_expiry, ",
            derived!(),
            " <> t.status AS status_is_stale FROM oe_credentials_credential t "
        )
    };
}

// After the macros it uses.
mod alerts;
mod left;

#[derive(Debug, Serialize, FromRow)]
struct CredentialResponse {
    id: Id,
    project_id: Id,
    holder_name: String,
    holder_kind: String,
    holder_user_id: Option<Id>,
    credential_type: String,
    discipline: Option<String>,
    authority: Option<String>,
    identifier: Option<String>,
    jurisdiction: Option<String>,
    issued_at: Option<String>,
    valid_until: Option<String>,
    notify_days_before: i32,
    notification_obligation_days: Option<i32>,
    notification_trigger: Option<String>,
    status: String,
    notes: String,
    metadata: Stored<Record>,
    verified_by: Option<String>,
    verified_at: Option<String>,
    created_by: Option<String>,
    created_at: String,
    updated_at: String,
    days_until_expiry: Option<i32>,
    status_is_stale: bool,
}

async fn list_credentials(ctx: Ctx, _user: Principal) -> Outcome {
    let holder = ask::id(&ctx, "holder_user_id")?;
    let rows: Vec<CredentialResponse> = sqlx::query_as(concat!(
        credential!(),
        "WHERE t.project_id = $1 AND ",
        in_register!(),
        " AND ($2::text IS NULL OR ",
        derived!(),
        " = $2) AND ($3::text IS NULL OR t.credential_type = $3) ",
        "AND ($4::text IS NULL OR t.holder_user_id = $4) ",
        "ORDER BY t.valid_until IS NULL, t.valid_until ASC"
    ))
    .bind(ctx.project()?)
    .bind(ctx.query("status"))
    .bind(ctx.query("credential_type"))
    .bind(holder)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&rows)
}

async fn list_expiring_soon(ctx: Ctx, _user: Principal) -> Outcome {
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(50);
    let rows: Vec<CredentialResponse> = sqlx::query_as(concat!(
        credential!(),
        "WHERE t.project_id = $1 AND ",
        in_register!(),
        " AND ",
        derived!(),
        " IN ('expiring_soon', 'expired') ORDER BY t.valid_until ASC LIMIT $2"
    ))
    .bind(ctx.project()?)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&rows)
}

async fn get_credential(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<CredentialResponse> =
        sqlx::query_as(concat!(credential!(), "WHERE t.id = $1 AND ", in_register!()))
            .bind(ctx.id("credential_id")?)
            .fetch_optional(&ctx.pool)
            .await?;
    let row = row.ok_or(Stop::Forward("no such record"))?;
    // Python says the same for a credential that is not there and one of a project out of reach.
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared)
        .await
        .map_err(|_| Stop::Forward("Python refuses in its own words"))?;
    Reply::json(&row)
}

#[derive(Debug, FromRow)]
struct Counts {
    status: String,
    credentials: i64,
    soon: i64,
    unverified: i64,
    perpetual: i64,
    stale: i64,
}

async fn get_summary(ctx: Ctx, _user: Principal) -> Outcome {
    let project = ctx.project()?;
    let counts: Vec<Counts> = sqlx::query_as(concat!(
        "SELECT s.status, count(*) AS credentials, ",
        "count(*) FILTER (WHERE s.valid_until BETWEEN ",
        today!(),
        " AND ",
        today!(),
        " + 30 AND s.stored NOT IN ('suspended', 'revoked')) AS soon, ",
        "count(*) FILTER (WHERE s.verified_at IS NULL) AS unverified, ",
        "count(*) FILTER (WHERE s.valid_until IS NULL) AS perpetual, ",
        "count(*) FILTER (WHERE s.status <> s.stored) AS stale FROM (SELECT ",
        derived!(),
        " AS status, t.status AS stored, t.valid_until, t.verified_at FROM oe_credentials_credential t ",
        "WHERE t.project_id = $1 AND ",
        in_register!(),
        ") s GROUP BY s.status"
    ))
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let today: String = sqlx::query_scalar(concat!("SELECT ", today!(), "::text")).fetch_one(&ctx.pool).await?;
    // Python's own grouping: the groups come in the order the database finds them.
    let by_status: Vec<(String, i64)> = sqlx::query_as(concat!(
        "SELECT ",
        derived!(),
        " AS status, count(*) FROM oe_credentials_credential t WHERE t.project_id = $1 AND ",
        in_register!(),
        " GROUP BY 1"
    ))
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let by_status: Map<String, Value> =
        by_status.into_iter().map(|(status, count)| (status, Value::from(count))).collect();
    let sum = |of: fn(&Counts) -> i64| counts.iter().map(of).sum::<i64>();
    Reply::json(&Summary {
        project_id: project.to_lowercase(),
        as_of: today,
        total: sum(|row| row.credentials),
        expired: counts.iter().filter(|row| row.status == "expired").map(|row| row.credentials).sum(),
        expiring_within_30_days: sum(|row| row.soon),
        unverified: sum(|row| row.unverified),
        perpetual: sum(|row| row.perpetual),
        stale_status_count: sum(|row| row.stale),
        by_status,
    })
}

#[derive(Debug, Serialize)]
struct Summary {
    project_id: String,
    as_of: String,
    total: i64,
    by_status: Map<String, Value>,
    expiring_within_30_days: i64,
    expired: i64,
    unverified: i64,
    perpetual: i64,
    stale_status_count: i64,
}

async fn list_requirements(ctx: Ctx, _user: Principal) -> Outcome {
    let asked = ListRequirements::read(&ctx)?;
    let rows: Vec<RequirementResponse> = sqlx::query_as(concat!(
        "SELECT ",
        requirement_response!(),
        "FROM oe_credentials_requirement t WHERE t.project_id = $1 AND ($2 OR t.is_active) ",
        "ORDER BY t.is_blocking DESC, t.credential_type, t.applies_to"
    ))
    .bind(ctx.project()?)
    .bind(asked.include_inactive)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&rows)
}

/// A name as compared without regard to case. Letters whose folding is not their small form are
/// left to Python.
fn folded(text: &str) -> Result<String, Stop> {
    let mut written = String::with_capacity(text.len());
    for letter in text.chars() {
        match letter {
            'ß' | 'ẞ' => written.push_str("ss"),
            'µ' | 'ŉ' | 'ſ' | 'ǰ' | 'İ' | 'ς' | 'և' | 'ι' | '\u{345}' | '\u{390}' | '\u{3b0}' => {
                return Err(Stop::Forward("Python folds this letter differently"));
            }
            '\u{3d0}'..='\u{3f5}' | '\u{13a0}'..='\u{13ff}' | '\u{1c80}'..='\u{1c88}' | '\u{1e96}'..='\u{1e9b}' => {
                return Err(Stop::Forward("Python folds this letter differently"));
            }
            '\u{1f00}'..='\u{1fff}' | '\u{ab70}'..='\u{abbf}' | '\u{fb00}'..='\u{fb17}' => {
                return Err(Stop::Forward("Python folds this letter differently"));
            }
            other => written.extend(other.to_lowercase()),
        }
    }
    Ok(written)
}

#[derive(Debug, FromRow)]
struct Held {
    id: Id,
    holder_name: String,
    holder_kind: String,
    holder_user_id: Option<Id>,
    credential_type: String,
    discipline: Option<String>,
    status: String,
    valid_until: Option<String>,
    days: Option<i32>,
    verified: bool,
    notify_days_before: i32,
    /// The last day to notify the authority, and how long ago that was.
    due: Option<String>,
    overdue: Option<i32>,
    notification_trigger: Option<String>,
    metadata: Stored<Option<Record>>,
    authority: Option<String>,
    identifier: Option<String>,
}

#[derive(Debug, FromRow)]
struct Demand {
    id: Id,
    credential_type: String,
    applies_to: String,
    holder_kind: String,
    is_blocking: bool,
    grace_days: i32,
}

#[derive(Debug, Serialize)]
struct Gap<'a> {
    requirement_id: &'a Id,
    credential_type: &'a str,
    applies_to: &'a str,
    reason: &'a str,
    is_blocking: bool,
    grace_days: i32,
    credential_id: Option<&'a Id>,
    valid_until: Option<&'a str>,
    days_until_expiry: Option<i32>,
    within_grace: bool,
}

#[derive(Debug, Serialize)]
struct Holder<'a> {
    holder_name: &'a str,
    holder_kind: &'a str,
    holder_user_id: Option<&'a Id>,
    discipline: Option<&'a str>,
    is_blocked: bool,
    gaps: Vec<Gap<'a>>,
    satisfied_count: usize,
    unverified_count: usize,
}

#[derive(Debug, Serialize)]
struct Compliance<'a> {
    project_id: String,
    as_of: String,
    requirement_count: usize,
    holder_count: usize,
    blocked_holder_count: usize,
    holders: Vec<Holder<'a>>,
    unmatched_requirement_ids: Vec<&'a Id>,
}

/// The best credential comes first: by status, then the one that lasts longest.
fn rank(held: &Held) -> (u8, i64) {
    let status = match held.status.as_str() {
        "active" => 0,
        "expiring_soon" => 1,
        "expired" => 2,
        "suspended" => 3,
        "revoked" => 4,
        _ => 9,
    };
    (status, -held.days.map_or(1_000_000, i64::from))
}

/// What a project demands and what its people and firms hold, with the day it is asked on.
struct Register {
    demands: Vec<Demand>,
    credentials: Vec<Held>,
    today: String,
}

async fn register(ctx: &Ctx, project: &str) -> Result<Register, Stop> {
    let demands = sqlx::query_as(
        "SELECT t.id, t.credential_type, t.applies_to, t.holder_kind, t.is_blocking, t.grace_days \
         FROM oe_credentials_requirement t WHERE t.project_id = $1 AND t.is_active \
         ORDER BY t.is_blocking DESC, t.credential_type, t.applies_to",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let credentials = sqlx::query_as(concat!(
        "SELECT t.id, t.holder_name, t.holder_kind, t.holder_user_id, t.credential_type, t.discipline, ",
        derived!(),
        " AS status, t.valid_until::text AS valid_until, t.valid_until - ",
        today!(),
        " AS days, t.verified_at IS NOT NULL AS verified, t.notify_days_before, ",
        "(t.issued_at + t.notification_obligation_days)::text AS due, ",
        today!(),
        " - (t.issued_at + t.notification_obligation_days) AS overdue, t.notification_trigger, ",
        "t.metadata::text AS metadata, t.authority, t.identifier FROM oe_credentials_credential t ",
        "WHERE t.project_id = $1 AND ",
        in_register!(),
        " ORDER BY t.valid_until IS NULL, t.valid_until ASC"
    ))
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let today = sqlx::query_scalar(concat!("SELECT ", today!(), "::text")).fetch_one(&ctx.pool).await?;
    Ok(Register { demands, credentials, today })
}

async fn get_compliance(ctx: Ctx, _user: Principal) -> Outcome {
    let project = ctx.project()?;
    Reply::json(&compliance(project, &register(&ctx, project).await?)?)
}

/// Who falls short of what the project demands.
fn compliance<'a>(project: &str, register: &'a Register) -> Result<Compliance<'a>, Stop> {
    let Register { demands, credentials, today } = register;
    // Holders in the order their first credential appears, with the first discipline that is known.
    let mut holders: Vec<(&Held, Option<&str>, Vec<&Held>)> = Vec::new();
    let mut places: HashMap<String, usize> = HashMap::new();
    for held in credentials {
        let key = match &held.holder_user_id {
            Some(user) => format!("user\n{}", user.0),
            None => format!("name\n{}:{}", held.holder_kind, folded(held.holder_name.trim())?),
        };
        let at = *places.entry(key).or_insert(holders.len());
        if at == holders.len() {
            holders.push((held, held.discipline.as_deref(), Vec::new()));
        }
        let (_, discipline, theirs) = &mut holders[at];
        *discipline = discipline.or(held.discipline.as_deref());
        theirs.push(held);
    }

    let mut matched = HashSet::new();
    let mut rows = Vec::with_capacity(holders.len());
    for (first, discipline, theirs) in holders {
        let mut gaps = Vec::new();
        let (mut satisfied, mut unverified, mut blocked) = (0, 0, false);
        for (number, demand) in demands.iter().enumerate() {
            if demand.holder_kind != first.holder_kind {
                continue;
            }
            if demand.applies_to != "all" {
                let Some(discipline) = discipline else { continue };
                if folded(demand.applies_to.trim())? != folded(discipline.trim())? {
                    continue;
                }
            }
            matched.insert(number);
            let best = theirs
                .iter()
                .filter(|held| held.credential_type == demand.credential_type)
                .min_by_key(|held| rank(held));
            let reason = match best {
                None => "missing",
                Some(held) if held.status == "active" => {
                    satisfied += 1;
                    unverified += usize::from(!held.verified);
                    continue;
                }
                Some(held) => match held.status.as_str() {
                    status @ ("expired" | "suspended" | "revoked" | "expiring_soon") => status,
                    _ => "missing",
                },
            };
            let days = best.and_then(|held| held.days);
            let within_grace =
                reason == "expired" && days.is_some_and(|days| -i64::from(days) <= i64::from(demand.grace_days));
            blocked |= demand.is_blocking && reason != "expiring_soon" && !within_grace;
            gaps.push(Gap {
                requirement_id: &demand.id,
                credential_type: &demand.credential_type,
                applies_to: &demand.applies_to,
                reason,
                is_blocking: demand.is_blocking,
                grace_days: demand.grace_days,
                credential_id: best.map(|held| &held.id),
                valid_until: best.and_then(|held| held.valid_until.as_deref()),
                days_until_expiry: days,
                within_grace,
            });
        }
        let row = Holder {
            holder_name: &first.holder_name,
            holder_kind: &first.holder_kind,
            holder_user_id: first.holder_user_id.as_ref(),
            discipline,
            is_blocked: blocked,
            gaps,
            satisfied_count: satisfied,
            unverified_count: unverified,
        };
        rows.push(((!blocked, folded(&first.holder_name)?), row));
    }
    rows.sort_by(|a, b| a.0.cmp(&b.0));
    Ok(Compliance {
        project_id: project.to_lowercase(),
        as_of: today.clone(),
        requirement_count: demands.len(),
        holder_count: rows.len(),
        blocked_holder_count: rows.iter().filter(|(_, row)| row.is_blocked).count(),
        unmatched_requirement_ids: demands
            .iter()
            .enumerate()
            .filter(|(number, _)| !matched.contains(number))
            .map(|(_, demand)| &demand.id)
            .collect(),
        holders: rows.into_iter().map(|(_, row)| row).collect(),
    })
}
