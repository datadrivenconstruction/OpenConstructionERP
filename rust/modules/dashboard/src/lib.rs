//! Dashboard: the small counts beside the entries of the navigation menu.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, projects,
    text::{is_id, py_strip},
};
use serde::Serialize;
use time::{Date, Month, OffsetDateTime};

#[must_use]
pub fn module() -> Module {
    let access = Access::NoProject {
        permission: None,
        reason: "the project is optional: the handler checks a named one and else counts only what the user may open",
    };
    Module::new("dashboard").get("nav_badges", "/api/v1/dashboard/nav-badges/", access, State::On, nav_badges)
}

/// A tender is due when its deadline is today or within this many days.
const DUE_WITHIN: i64 = 2;
/// Python reads this many deadlines, in no stated order.
const DEADLINES: usize = 500;

#[derive(sqlx::FromRow)]
struct Counts {
    invoices: i64,
    rfis: i64,
    punch: i64,
    ncrs: i64,
    tasks: i64,
    deadlines: Vec<String>,
}

macro_rules! counts {
    ($projects:literal) => {
        concat!(
            "WITH p AS MATERIALIZED (",
            $projects,
            ") SELECT ",
            "(SELECT count(*) FROM oe_finance_invoice x JOIN p ON p.id = x.project_id ",
            "WHERE x.status = 'pending') AS invoices, ",
            "(SELECT count(*) FROM oe_rfi_rfi x JOIN p ON p.id = x.project_id WHERE x.status = 'open') AS rfis, ",
            "(SELECT count(*) FROM oe_punchlist_item x JOIN p ON p.id = x.project_id ",
            "WHERE x.status IN ('open', 'in_progress')) AS punch, ",
            "(SELECT count(*) FROM oe_ncr_ncr x JOIN p ON p.id = x.project_id ",
            "WHERE x.status NOT IN ('closed', 'void')) AS ncrs, ",
            "(SELECT count(*) FROM oe_tasks_task x JOIN p ON p.id = x.project_id ",
            "WHERE x.status IN ('open', 'in_progress') AND x.responsible_id = $1) AS tasks, ",
            "ARRAY(SELECT x.deadline FROM oe_tendering_package x JOIN p ON p.id = x.project_id ",
            "WHERE x.status IN ('draft', 'issued', 'open') AND x.deadline IS NOT NULL LIMIT 501) AS deadlines"
        )
    };
}

const OF_ONE: &str = counts!("SELECT $2::text AS id");

/// `$2` is whether the user is an administrator. A project without a company belongs to the default one.
const OF_ALL: &str = counts!(
    "SELECT j.id FROM oe_projects_project j WHERE j.status <> 'archived' AND ($2::bool OR j.owner_id = $1 \
     OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                  WHERE m.user_id = $1) \
     OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
        IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1))"
);

#[derive(Serialize)]
struct Badge {
    count: i64,
    kind: &'static str,
    tone: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    due_in_days: Option<i64>,
}

fn badge(count: i64, kind: &'static str, tone: &'static str) -> Option<Badge> {
    (count > 0).then_some(Badge { count, kind, tone, due_in_days: None })
}

/// Keyed by the menu route; a badge that counts nothing is left out.
#[derive(Serialize)]
struct Badges {
    #[serde(rename = "/finance", skip_serializing_if = "Option::is_none")]
    finance: Option<Badge>,
    #[serde(rename = "/rfi", skip_serializing_if = "Option::is_none")]
    rfi: Option<Badge>,
    #[serde(rename = "/punchlist", skip_serializing_if = "Option::is_none")]
    punchlist: Option<Badge>,
    #[serde(rename = "/ncr", skip_serializing_if = "Option::is_none")]
    ncr: Option<Badge>,
    #[serde(rename = "/issues", skip_serializing_if = "Option::is_none")]
    issues: Option<Badge>,
    #[serde(rename = "/tasks", skip_serializing_if = "Option::is_none")]
    tasks: Option<Badge>,
    #[serde(rename = "/tendering", skip_serializing_if = "Option::is_none")]
    tendering: Option<Badge>,
}

#[derive(Serialize)]
struct Answer<'a> {
    project_id: Option<&'a str>,
    badges: Badges,
}

async fn nav_badges(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.query("project_id");
    let counts: Counts = if let Some(project) = project {
        if !is_id(project) {
            return Err(Stop::Forward("the query does not carry a project id"));
        }
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
        sqlx::query_as(OF_ONE).bind(&user.id).bind(project).fetch_one(&ctx.pool).await?
    } else {
        sqlx::query_as(OF_ALL).bind(&user.id).bind(user.is_admin()).fetch_one(&ctx.pool).await?
    };
    let tendering = due(&counts.deadlines, OffsetDateTime::now_utc().date())?;
    let badges = Badges {
        finance: badge(counts.invoices, "awaiting", "warning"),
        rfi: badge(counts.rfis, "open", "neutral"),
        punchlist: badge(counts.punch, "open", "neutral"),
        ncr: badge(counts.ncrs, "open", "warning"),
        issues: badge(counts.rfis + counts.punch + counts.ncrs, "open", "neutral"),
        tasks: badge(counts.tasks, "assigned", "neutral"),
        tendering,
    };
    Reply::json(&Answer { project_id: project, badges })
}

/// The tenders that fall due from today on, and in how many days the nearest one does.
fn due(deadlines: &[String], today: Date) -> Result<Option<Badge>, Stop> {
    if deadlines.len() > DEADLINES {
        return Err(Stop::Forward("Python reads only some of the deadlines"));
    }
    let mut count = 0;
    let mut nearest = None;
    for text in deadlines {
        let Some(day) = deadline(text)? else { continue };
        let days = (day - today).whole_days();
        if (0..=DUE_WITHIN).contains(&days) {
            count += 1;
            nearest = Some(nearest.map_or(days, |known: i64| known.min(days)));
        }
    }
    let tone = if nearest == Some(0) { "danger" } else { "warning" };
    Ok(badge(count, "due", tone).map(|badge| Badge { due_in_days: nearest, ..badge }))
}

/// The day of a deadline, which is free text. Python reads more ways to write a date than this.
fn deadline(text: &str) -> Result<Option<Date>, Stop> {
    let text = py_strip(text);
    if !text.bytes().any(|b| b.is_ascii_digit()) {
        return Ok(None);
    }
    let unsure = Stop::Forward("a deadline written in another way");
    // The hour 24 is the next day.
    if text.get(11..13) == Some("24") {
        return Err(unsure);
    }
    text.get(..10).and_then(day).map(Some).ok_or(unsure)
}

fn day(text: &str) -> Option<Date> {
    let number = |range| text.get(range).filter(|part: &&str| part.bytes().all(|b| b.is_ascii_digit()))?.parse().ok();
    let bytes = text.as_bytes();
    if bytes.len() != 10 || bytes[4] != b'-' || bytes[7] != b'-' {
        return None;
    }
    let (year, month, day): (u16, u16, u16) = (number(0..4)?, number(5..7)?, number(8..10)?);
    let month = Month::try_from(u8::try_from(month).ok()?).ok()?;
    if year == 0 { None } else { Date::from_calendar_date(i32::from(year), month, u8::try_from(day).ok()?).ok() }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn asked(texts: &[&str]) -> Option<(i64, &'static str, Option<i64>)> {
        let today = day("2026-12-31").unwrap();
        let texts: Vec<String> = texts.iter().map(|text| (*text).to_owned()).collect();
        due(&texts, today).unwrap().map(|badge| (badge.count, badge.tone, badge.due_in_days))
    }

    #[test]
    fn what_is_due() {
        assert_eq!(asked(&[]), None);
        assert_eq!(asked(&["2026-12-30", "2027-01-03", "", "soon"]), None);
        assert_eq!(asked(&["2027-01-02", "2027-01-01T10:00:00Z"]), Some((2, "warning", Some(1))));
        assert_eq!(asked(&[" 2026-12-31T23:59:59+02:00 ", "2027-01-02"]), Some((2, "danger", Some(0))));
    }

    #[test]
    fn deadlines_left_to_python() {
        for text in ["20261231", "31.12.2026", "2026-W53-4", "2026-02-30", "2026-12-31T24:00:00", "0000-01-01"] {
            assert!(deadline(text).is_err(), "{text}");
        }
        assert!(due(&vec![String::new(); 501], day("2026-12-31").unwrap()).is_err());
    }
}
