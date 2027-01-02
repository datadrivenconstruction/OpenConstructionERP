//! Environmental declarations, the figures computed from an inventory, and the company's activities.
//!
//! The sums are made by the database. Its `numeric` addition keeps the decimals of its terms, as
//! Python's `Decimal` does.

use std::sync::LazyLock;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, num::Num, projects, stored::failed,
};
use serde::Serialize;
use serde_json::{Value, json};

use crate::{
    alternatives, company, inventory,
    records::{ActivityOut, EPDRecordResponse, activity_out, epd_record_response},
};

const INVENTORY_PATH: &str = "the handler checks the project of the inventory";

pub(crate) fn declare(module: Module) -> Module {
    let signed = Access::SignedIn;
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    let shared = Access::NoProject { permission: None, reason: "a register of the tenant, filtered in the query" };
    let of_inventory = Access::NoProject { permission: None, reason: INVENTORY_PATH };
    let of_target = Access::NoProject { permission: None, reason: "the handler checks the project of the target" };
    module
        .get("list_epd", "/api/v1/carbon/epd", signed, State::On, list_epd)
        .get("get_epd", "/api/v1/carbon/epd/{epd_id}", shared, State::On, get_epd)
        .get("inventory_totals", "/api/v1/carbon/inventories/{inventory_id}/totals", of_inventory, State::On, totals)
        .get(
            "inventory_alternatives",
            "/api/v1/carbon/inventories/{inventory_id}/alternatives",
            of_inventory,
            State::On,
            alternatives::read,
        )
        .get("target_progress", "/api/v1/carbon/targets/{target_id}/progress", of_target, State::On, progress)
        .get("project_dashboard", "/api/v1/carbon/dashboard", of_project, State::On, dashboard)
        .get("limits", "/api/v1/carbon/limits", signed, State::On, limits)
        .get("templates", "/api/v1/carbon/company/templates", signed, State::On, templates)
        .get("list_activities", "/api/v1/carbon/company/activities", signed, State::On, list_activities)
        .get("energy_balance", "/api/v1/carbon/company/energy-balance", signed, State::On, company::energy_balance)
        .get("branch_report", "/api/v1/carbon/company/branch-report", signed, State::On, company::branch_report)
}

/// A custom record is seen by the tenant that entered it. The tenant of a token is its user.
const EPDS: &str = concat!(
    "SELECT ",
    epd_record_response!(),
    "FROM oe_carbon_epd_record t \
     WHERE ((t.tenant_id IS NULL AND t.source <> 'custom') OR t.tenant_id = $1) \
     AND ($2::text IS NULL OR t.material_class = $2) AND ($3::text IS NULL OR t.region = $3) \
     ORDER BY t.created_at DESC, t.id LIMIT $4 OFFSET $5"
);
const EPD: &str = concat!(
    "SELECT ",
    epd_record_response!(),
    "FROM oe_carbon_epd_record t \
     WHERE ((t.tenant_id IS NULL AND t.source <> 'custom') OR t.tenant_id = $1) AND t.id = $2"
);

async fn list_epd(ctx: Ctx, user: Principal) -> Outcome {
    let class = ask::text(&ctx, "material_class", 0, usize::MAX)?;
    let region = ask::text(&ctx, "region", 0, usize::MAX)?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    let rows: Vec<EPDRecordResponse> = sqlx::query_as(EPDS)
        .bind(&user.id)
        .bind(class)
        .bind(region)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_epd(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<EPDRecordResponse> =
        sqlx::query_as(EPD).bind(&user.id).bind(ctx.id("epd_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such declaration"))?)
}

/// A bucket of zeros only is `0`, without decimals: Python takes a zero amount for no amount.
pub(crate) const TOTALS: &str = r"
WITH e AS (
    SELECT lower(replace(coalesce(nullif(stage, ''), 'a1a3'), ' ', '')) AS s, nullif(carbon_kg, 0) AS c,
           coalesce(stage, '') !~ '^[A-Za-z0-9 ]*$' AS odd
    FROM oe_carbon_embodied_entry WHERE inventory_id = $1
), m AS (
    SELECT coalesce(bool_or(odd), false) AS odd,
           coalesce(sum(c) FILTER (WHERE s IN ('a1', 'a2', 'a3', 'a1a3')), 0) AS a13,
           coalesce(sum(c) FILTER (WHERE s = 'a4'), 0) AS a4,
           coalesce(sum(c) FILTER (WHERE s = 'a5'), 0) AS a5,
           coalesce(sum(c) FILTER (WHERE s ~ '^b[0-9]?$'), 0) AS b,
           coalesce(sum(c) FILTER (WHERE s ~ '^c[0-9]?$'), 0) AS c,
           coalesce(sum(c) FILTER (WHERE s = 'd'), 0) AS d
    FROM e
), o AS (
    SELECT coalesce(sum(nullif(carbon_kg, 0)), 0) AS b6 FROM oe_carbon_operational_entry WHERE inventory_id = $1
), s AS (
    SELECT coalesce((SELECT sum(nullif(total_co2e_kg, 0)) FROM oe_carbon_scope1_entry WHERE inventory_id = $1), 0) AS s1,
           coalesce((SELECT sum(nullif(total_co2e_kg, 0)) FROM oe_carbon_scope2_entry WHERE inventory_id = $1), 0) AS s2,
           coalesce((SELECT sum(nullif(total_co2e_kg, 0)) FROM oe_carbon_scope3_entry WHERE inventory_id = $1), 0) AS s3
)
SELECT odd, a13::text, a4::text, a5::text, (a13 + a4 + a5)::text AS a15, (b + b6)::text AS b, c::text, d::text,
       b6::text, s1::text, s2::text, s3::text, (s1 + s2)::text AS operational,
       (a13 + a4 + a5 + (b + b6) + c + (s1 + s2) + s3)::text AS total
FROM m, o, s
";

#[derive(sqlx::FromRow)]
pub(crate) struct Sums {
    pub(crate) odd: bool,
    pub(crate) a13: String,
    pub(crate) a4: String,
    pub(crate) a5: String,
    pub(crate) a15: String,
    pub(crate) b: String,
    pub(crate) c: String,
    pub(crate) d: String,
    pub(crate) b6: String,
    pub(crate) s1: String,
    pub(crate) s2: String,
    pub(crate) s3: String,
    pub(crate) operational: String,
    pub(crate) total: String,
}

#[derive(Serialize)]
pub(crate) struct Totals<'a> {
    inventory_id: &'a str,
    unit: &'static str,
    embodied_a1a3: &'a str,
    embodied_a4: &'a str,
    embodied_a5: &'a str,
    embodied_a1a5: &'a str,
    embodied_b: &'a str,
    embodied_c: &'a str,
    embodied_d: &'a str,
    b6_operational: &'a str,
    scope1: &'a str,
    scope2: &'a str,
    scope3: &'a str,
    operational: &'a str,
    end_of_life: &'a str,
    total: &'a str,
    basis: [String; 10],
}

async fn totals(ctx: Ctx, user: Principal) -> Outcome {
    let id = inventory(&ctx, &user).await?;
    let t: Sums = sqlx::query_as(TOTALS).bind(id).fetch_one(&ctx.pool).await.map_err(failed)?;
    if t.odd {
        return Err(Stop::Forward("a stage in a spelling Python reads"));
    }
    Reply::json(&totals_body(id, &t))
}

/// The answer of the totals, which a finished inventory also keeps.
pub(crate) fn totals_body<'a>(id: &'a str, t: &'a Sums) -> Totals<'a> {
    let basis = [
        "All figures are in kgCO2e (kilograms of CO2 equivalent).".to_owned(),
        format!("Product stage A1-A3 (materials): {}", t.a13),
        format!("Transport to site A4: {}", t.a4),
        format!("Construction / installation A5: {}", t.a5),
        format!("Use stage B (embodied B1-B5 plus B6 operational {}): {}", t.b6, t.b),
        format!("End of life C1-C4: {}", t.c),
        format!("Scope 1 direct + Scope 2 purchased energy: {}", t.operational),
        format!("Scope 3 value chain: {}", t.s3),
        format!("Total (A1-A5 + B + C + Scope 1/2/3) = {}", t.total),
        format!(
            "Module D benefits beyond the system boundary ({}) are reported separately and are not included in the \
             total.",
            t.d
        ),
    ];
    Totals {
        inventory_id: id,
        unit: "kgCO2e",
        embodied_a1a3: &t.a13,
        embodied_a4: &t.a4,
        embodied_a5: &t.a5,
        embodied_a1a5: &t.a15,
        embodied_b: &t.b,
        embodied_c: &t.c,
        embodied_d: &t.d,
        b6_operational: &t.b6,
        scope1: &t.s1,
        scope2: &t.s2,
        scope3: &t.s3,
        operational: &t.operational,
        end_of_life: &t.c,
        total: &t.total,
        basis,
    }
}

/// The project, the baseline and the target value.
const TARGET: &str = "SELECT project_id::text, coalesce(nullif(baseline_value, 0), 0)::text, \
     coalesce(nullif(target_value, 0), 0)::text FROM oe_carbon_target WHERE id = $1";
/// The total of the inventory changed last, among the first hundred of the project: its JSON type and text.
const LATEST: &str = "SELECT jsonb_typeof(i.totals::jsonb -> 'total'), i.totals::jsonb ->> 'total' FROM ( \
     SELECT id, status, totals, created_at, updated_at FROM oe_carbon_inventory WHERE project_id = $1 \
     ORDER BY created_at DESC, id LIMIT 100) i \
     WHERE i.status IN ('baseline', 'current') ORDER BY i.updated_at DESC, i.created_at DESC, i.id LIMIT 1";

#[derive(Serialize)]
struct Progress<'a> {
    target_id: &'a str,
    current_value: String,
    baseline_value: String,
    target_value: String,
    progress_pct: f64,
    met: bool,
    as_of_date: Option<String>,
}

async fn progress(ctx: Ctx, user: Principal) -> Outcome {
    let as_of = ask::day(&ctx, "as_of_date")?;
    let id = ctx.id("target_id")?;
    let row: Option<(String, String, String)> = sqlx::query_as(TARGET).bind(id).fetch_optional(&ctx.pool).await?;
    let (project, baseline, goal) = row.ok_or(Stop::Forward("no such target"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared)
        .await
        .map_err(|_| Stop::Forward("Python words this refusal"))?;
    let latest: Option<(Option<String>, Option<String>)> =
        sqlx::query_as(LATEST).bind(&project).fetch_optional(&ctx.pool).await?;
    let stored = match latest {
        None | Some((None, _)) => None,
        Some((Some(kind), _)) if kind == "null" => None,
        Some((Some(kind), text)) if kind == "string" => text.filter(|text| !text.is_empty()),
        Some(_) => return Err(Stop::Forward("a total that is not stored as text")),
    };
    let read = |text: &str| Num::read(text)?.ok_or(Stop::Forward("a value that is no number"));
    let current_value = stored.unwrap_or_else(|| "0".to_owned());
    let (current, from, to) = (read(&current_value)?, read(&baseline)?, read(&goal)?);
    let progress_pct = if from.compare(to)?.is_gt() && !from.is_zero() {
        from.minus(current)?.over(from.minus(to)?)?.times(Num::HUNDRED)?.float()?
    } else {
        0.0
    };
    Reply::json(&Progress {
        target_id: id,
        met: !current.compare(to)?.is_gt(),
        current_value: current.to_string(),
        baseline_value: baseline,
        target_value: goal,
        progress_pct,
        as_of_date: as_of.map(|day| day.to_string()),
    })
}

/// The sums over the first hundred inventories of a project, as Python reads them.
const DASHBOARD: &str = r"
WITH i AS (
    SELECT totals::jsonb -> 'embodied_a1a5' AS e, totals::jsonb -> 'operational' AS o
    FROM oe_carbon_inventory WHERE project_id = $1 ORDER BY created_at DESC, id LIMIT 100
), v AS (
    SELECT coalesce(jsonb_typeof(e), 'null') AS ek, coalesce(e #>> '{}', '') AS e,
           coalesce(jsonb_typeof(o), 'null') AS ok, coalesce(o #>> '{}', '') AS o
    FROM i
), s AS (
    SELECT count(*) AS inventories,
           coalesce(bool_or(ek NOT IN ('string', 'null') OR ok NOT IN ('string', 'null')
               OR e !~ '^(-?[0-9]{1,15}(\.[0-9]{1,9})?)?$' OR o !~ '^(-?[0-9]{1,15}(\.[0-9]{1,9})?)?$'), false) AS odd,
           coalesce(sum(CASE WHEN e ~ '^-?[0-9]{1,15}(\.[0-9]{1,9})?$' THEN e::numeric END), 0) AS embodied,
           coalesce(sum(CASE WHEN o ~ '^-?[0-9]{1,15}(\.[0-9]{1,9})?$' THEN o::numeric END), 0) AS operational
    FROM v
), g AS (
    SELECT count(*) AS targets, count(*) FILTER (WHERE status = 'met') AS met,
           count(*) FILTER (WHERE status = 'missed') AS missed
    FROM oe_carbon_target WHERE project_id = $1
)
SELECT odd, embodied::text, operational::text, (embodied + operational)::text AS total, inventories, targets, met,
       missed,
       (SELECT id::text FROM oe_carbon_report WHERE project_id = $1 ORDER BY created_at DESC, id LIMIT 1) AS latest
FROM s, g
";

#[derive(sqlx::FromRow)]
struct Figures {
    odd: bool,
    embodied: String,
    operational: String,
    total: String,
    inventories: i64,
    targets: i64,
    met: i64,
    missed: i64,
    latest: Option<String>,
}

#[derive(Serialize)]
struct Dashboard<'a> {
    project_id: &'a str,
    total_embodied_kg: String,
    total_operational_kg: String,
    total_kg: String,
    inventory_count: i64,
    target_count: i64,
    targets_met: i64,
    targets_missed: i64,
    intensity_per_m2: Option<String>,
    latest_report_id: Option<String>,
}

async fn dashboard(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let f: Figures = sqlx::query_as(DASHBOARD).bind(project).fetch_one(&ctx.pool).await.map_err(failed)?;
    if f.odd {
        return Err(Stop::Forward("a total that is not stored as a plain number"));
    }
    Reply::json(&Dashboard {
        project_id: project,
        total_embodied_kg: f.embodied,
        total_operational_kg: f.operational,
        total_kg: f.total,
        inventory_count: f.inventories,
        target_count: f.targets,
        targets_met: f.met,
        targets_missed: f.missed,
        intensity_per_m2: None,
        latest_report_id: f.latest,
    })
}

/// The reporting templates and the published limits, the file Python reads.
static COUNTRY_DATA: LazyLock<Option<Value>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../../backend/app/core/country_data/carbon_reporting.json")).ok()
});

fn country_data(key: &str) -> Result<&'static Value, Stop> {
    COUNTRY_DATA.as_ref().and_then(|data| data.get(key)).ok_or(Stop::Forward("the country data is not read"))
}

async fn templates(_: Ctx, _: Principal) -> Outcome {
    Reply::json(country_data("report_templates")?)
}

async fn limits(ctx: Ctx, _: Principal) -> Outcome {
    let country = ask::required(ask::text(&ctx, "country", 2, 2)?)?;
    let building = ask::required(ask::text(&ctx, "building_type", 0, 60)?)?;
    // The process clock is UTC, as the server's is meant to be.
    let day = ask::day(&ctx, "on_date")?.unwrap_or_else(|| time::OffsetDateTime::now_utc().date()).to_string();
    // Python folds other alphabets too, and no country code has one.
    if !country.is_ascii() {
        return Err(Stop::Forward("a country in another alphabet"));
    }
    let country = country.to_ascii_uppercase();
    let row = country_data("embodied_limits")?.get(&country);
    let holds = |value: &&Value| {
        value["building_type"].as_str() == Some(building)
            && value["valid_from"].as_str().is_some_and(|from| from <= day.as_str())
            && value["valid_to"].as_str().is_none_or(|to| day.as_str() <= to)
    };
    let hit = row.and_then(|row| Some((row, row["values"].as_array()?.iter().find(holds)?)));
    Reply::json(&match hit {
        Some((row, value)) => json!({
            "country": country,
            "regulation": row["regulation"],
            "metric": row["metric"],
            "limit": value["limit"],
            "review_status": row["review_status"],
        }),
        None => json!({ "country": country, "limit": null, "review_status": "not_available" }),
    })
}

const ACTIVITIES: &str = concat!(
    "SELECT ",
    activity_out!(),
    "FROM oe_carbon_company_activity t WHERE t.reporting_year = $1 AND ($2::text IS NULL OR t.status = $2) \
     AND ($3 OR t.created_by = $4) ORDER BY t.created_at, t.ctid LIMIT $5 OFFSET $6"
);
const ACTIVITY_COUNT: &str = "SELECT count(*) FROM oe_carbon_company_activity t \
     WHERE t.reporting_year = $1 AND ($2::text IS NULL OR t.status = $2) AND ($3 OR t.created_by = $4)";

#[derive(Serialize)]
struct Activities {
    items: Vec<ActivityOut>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn list_activities(ctx: Ctx, user: Principal) -> Outcome {
    let year = ask::required(ask::whole(&ctx, "year", 1990, 2100)?)?;
    let status = ask::one_of(&ctx, "status", &["suggested", "confirmed"])?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 100)?.unwrap_or(50);
    let total: i64 = sqlx::query_scalar(ACTIVITY_COUNT)
        .bind(year)
        .bind(status)
        .bind(user.is_admin())
        .bind(&user.id)
        .fetch_one(&ctx.pool)
        .await?;
    let items: Vec<ActivityOut> = sqlx::query_as(ACTIVITIES)
        .bind(year)
        .bind(status)
        .bind(user.is_admin())
        .bind(&user.id)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Activities { items, total, offset, limit })
}
