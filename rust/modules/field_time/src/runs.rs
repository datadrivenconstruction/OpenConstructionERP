//! Payroll export runs: making one and reading the file it keeps.

use http::{Method, StatusCode, header};
use oe_core::{
    Access, Change, Ctx, Download, Events, Fields, History, Input, Module, Principal, Refusal, Reply, State, Stop,
    Written,
    body::{self, day, list},
    new_id,
    stored::failed,
};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use crate::{RUN, RUN_FILE, Run, preview};

pub(crate) fn routes(module: Module) -> Module {
    let permission = Some("field_time.export_payroll");
    module
        .write_body(
            "create_run",
            Method::POST,
            "/api/v1/field-time/payroll-export/runs/",
            Access::NoProject { permission, reason: "the handler checks every project of the body" },
            State::On,
            create,
        )
        .download(
            "run_file",
            "/api/v1/field-time/payroll-export/runs/{run_id}/file",
            Access::NoProject { permission, reason: "the statement checks every project of the run" },
            State::On,
            file,
        )
}

pub(crate) struct NewRun {
    profile: String,
    from: String,
    to: String,
    projects: Vec<String>,
}

fn date(value: &Value) -> Option<String> {
    day(value)?;
    value.as_str().map(str::to_owned)
}

impl Input for NewRun {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            profile: fields.get("profile_id", body::id)?.required()?,
            from: fields.get("period_from", date)?.required()?,
            to: fields.get("period_to", date)?.required()?,
            projects: fields.get("project_ids", list(0, usize::MAX, body::id))?.or(Vec::new())?,
        })
    }
}

fn refusal(detail: impl Into<Value>) -> Stop {
    Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into()
}

async fn create(ctx: Ctx, user: Principal, new: NewRun, mut change: Change) -> Result<Written, Stop> {
    let plan = preview::plan(&ctx, &user, &new.profile, (&new.from, &new.to), new.projects).await?;
    if plan.blocked() {
        let errors: Vec<&preview::Issue> = plan.issues.iter().filter(|issue| issue.severity == "error").collect();
        return Err(refusal(json!({ "message": "Fix the issues first", "issues": errors })));
    }
    if plan.rows.is_empty() {
        return Err(refusal("No approved hours to export in this period"));
    }
    let content = plan.layout.file(&plan.rows)?;
    let bytes =
        preview::bytes(&content, plan.layout.encoding()).ok_or(Stop::Forward("an encoding that only Python writes"))?;
    let sha256: String = Sha256::digest(bytes).iter().map(|byte| format!("{byte:02x}")).collect();
    let mut projects = plan.scope.clone();
    projects.sort();
    projects.dedup();
    let number: i32 = sqlx::query_scalar("SELECT COALESCE(max(number), 0) + 1 FROM oe_field_time_payroll_run")
        .fetch_one(change.db())
        .await?;
    let count = |of: usize| i32::try_from(of).map_err(|_| Stop::Forward("more rows than the column counts"));
    let run = new_id();
    let made = sqlx::query(
        "INSERT INTO oe_field_time_payroll_run (id, created_at, updated_at, number, profile_id, profile_name, \
             profile_snapshot, period_from, period_to, project_ids, row_count, correction_count, worker_count, \
             total_hours, filename, sha256, content, created_by) \
         SELECT $1, t, t, $2, p.id, p.name, p.config, $4::text::date, $5::text::date, $6::text::json, $7, $8, $9, \
                $10::text::numeric, $11, $12, $13, $14 \
           FROM oe_field_time_payroll_profile p, clock_timestamp() t WHERE p.id = $3 \
         ON CONFLICT (number) DO NOTHING",
    )
    .bind(&run)
    .bind(number)
    .bind(&new.profile)
    .bind(&new.from)
    .bind(&new.to)
    .bind(Value::from(projects).to_string())
    .bind(count(plan.rows.len())?)
    .bind(count(plan.corrections())?)
    .bind(count(plan.workers())?)
    .bind(plan.hours().to_string())
    .bind(format!("hours-R{number}-{}-{}.csv", new.from, new.to))
    .bind(&sha256)
    .bind(&content)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    if made.rows_affected() == 0 {
        return Err(Stop::Forward("a number or a layout taken meanwhile"));
    }
    for row in &plan.rows {
        let (worker, day, project, code, kind) = &row.key;
        sqlx::query(
            "INSERT INTO oe_field_time_payroll_run_line (id, created_at, updated_at, run_id, resource_id, work_date, \
                 project_id, cost_code, hour_type, hours, is_correction) \
             SELECT $1, t, t, $2, $3, $4::text::date, $5, $6, $7, $8::text::numeric, $9 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&run)
        .bind(worker)
        .bind(day)
        .bind(project)
        .bind(code)
        .bind(kind)
        .bind(row.hours.to_string())
        .bind(row.correction)
        .execute(change.db())
        .await?;
    }
    let made: Run = sqlx::query_as(RUN).bind(&run).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&made)?.created();
    Ok(change.done(reply, History::Silent("Python keeps none"), Events::Silent("nor publishes an event")))
}

async fn file(ctx: Ctx, user: Principal) -> Result<Download, Stop> {
    let run = ctx.id("run_id")?;
    let stored: Option<(String, String, String)> = sqlx::query_as(RUN_FILE)
        .bind(user.is_admin())
        .bind(&user.id)
        .bind(run)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let Some((name, content, snapshot)) = stored else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Export run not found").into());
    };
    let odd = Stop::Forward("a snapshot only Python can read");
    let Ok(Value::Object(snapshot)) = serde_json::from_str(&snapshot) else { return Err(odd) };
    let encoding = match snapshot.get("encoding") {
        None | Some(Value::Null) => "utf-8",
        Some(Value::String(text)) if text.is_empty() => "utf-8",
        Some(Value::String(text)) => text.as_str(),
        Some(_) => return Err(odd),
    };
    let bytes = preview::bytes(&content, encoding).ok_or(odd)?;
    Download::whole(bytes, &format!("text/csv; charset={encoding}"))
        .header(header::CONTENT_DISPOSITION, &format!("attachment; filename=\"{name}\""))
}
