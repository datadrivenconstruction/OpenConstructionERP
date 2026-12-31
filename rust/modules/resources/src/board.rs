//! The dispatcher board: the resources of the company with their bookings of one window.

use std::collections::HashMap;

use oe_core::{
    Ctx, Money, Outcome, Principal, Reply, Rule, Stop, ask, projects,
    stored::{Id, failed},
    text,
};
use serde::Serialize;
use sqlx::FromRow;

use crate::figures::{field_time, reachable};
use crate::reads::{ASSIGNMENTS, Assignment, Effort, RESOURCES, Resource, moment_asked};

/// The labels of one booking and the figures `effort_summary` works from.
#[derive(FromRow)]
struct Figures {
    id: String,
    project_name: String,
    task_name: String,
    visible: bool,
    actual_h: Money,
    remaining_h: Option<Money>,
    forecast_h: Option<Money>,
    difference_h: Option<Money>,
    difference_pct: Option<Money>,
    negative_zero: bool,
    remaining_missing: bool,
    over_plan: bool,
    left_on_completed: bool,
}

const FIGURES: &str = concat!(
    "SELECT x.id, x.project_name, x.task_name, x.visible, x.actual_h, x.remaining_h, \
     x.actual_h + x.remaining_h AS forecast_h, x.actual_h + x.remaining_h - x.planned AS difference_h, \
     round((x.actual_h + x.remaining_h - x.planned) / NULLIF(x.planned, 0) * 100, 1) AS difference_pct, \
     COALESCE(x.actual_h + x.remaining_h - x.planned < 0 \
              AND round((x.actual_h + x.remaining_h - x.planned) / NULLIF(x.planned, 0) * 100, 1) = 0, false) \
       AS negative_zero, \
     COALESCE(x.status = 'in_progress' AND x.planned IS NOT NULL AND x.stated IS NULL, false) AS remaining_missing, \
     COALESCE(x.status <> 'cancelled' AND COALESCE(x.actual_h + x.remaining_h, x.actual_h) > x.planned, false) \
       AS over_plan, \
     COALESCE(x.status = 'completed' AND x.stated > 0, false) AS left_on_completed \
     FROM (SELECT a.id::text AS id, COALESCE(p.name, '') AS project_name, COALESCE(k.title, '') AS task_name, \
       ($3 OR a.project_id IS NULL OR a.project_id::text IN (",
    reachable!(),
    ")) AS visible, \
     COALESCE(a.actual_override_h, CASE WHEN h.lines > 0 THEN h.total ELSE 0 END)",
    " AS actual_h, CASE WHEN a.remaining_effort_h IS NULL AND a.status = 'completed' THEN 0 \
     ELSE a.remaining_effort_h END AS remaining_h, a.remaining_effort_h AS stated, a.planned_effort_h AS planned, \
     a.status FROM oe_resources_assignment a LEFT JOIN oe_projects_project p ON p.id = a.project_id \
     LEFT JOIN oe_tasks_task k ON k.id = a.task_id, ",
    field_time!(),
    " WHERE a.id::text = ANY($2)) x"
);

#[derive(Serialize)]
struct Entry {
    resource: Resource,
    assignments: Vec<Assignment>,
    phone: Option<String>,
}

#[derive(Serialize)]
struct Board<'a> {
    period_start: &'a str,
    period_end: &'a str,
    project_id: Option<&'a str>,
    entries: Vec<Entry>,
}

fn effort(found: &Figures) -> Effort {
    let warnings = [
        (found.remaining_missing, "effort_remaining_missing"),
        (found.over_plan, "effort_over_plan"),
        (found.left_on_completed, "effort_left_on_completed"),
    ];
    Effort {
        actual_h: found.actual_h,
        remaining_h: found.remaining_h,
        forecast_h: found.forecast_h,
        difference_h: found.difference_h,
        difference_pct: found.difference_pct,
        warnings: warnings.into_iter().filter_map(|(on, code)| on.then_some(code)).collect(),
    }
}

pub(crate) async fn board(ctx: Ctx, user: Principal) -> Outcome {
    let start = ask::required(moment_asked(&ctx, "start")?)?;
    let end = ask::required(moment_asked(&ctx, "end")?)?;
    // Both are in the one form that sorts like the moments it names.
    if end <= start {
        return Err(Stop::Forward("a window that ends before it starts"));
    }
    let project = ask::id(&ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }

    let mut resources = sqlx::QueryBuilder::new(RESOURCES);
    if let Some(project) = project {
        resources.push(" WHERE (t.home_project_id = ").push_bind(project.to_owned());
        resources.push(" OR t.home_project_id IS NULL)");
    }
    resources.push(" ORDER BY t.code LIMIT 500");
    let resources: Vec<Resource> = resources.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;

    let mut booked = sqlx::QueryBuilder::new(ASSIGNMENTS);
    booked.push(" WHERE t.start_at < ").push_bind(end.to_owned()).push("::timestamptz AND t.end_at > ");
    booked.push_bind(start.to_owned()).push("::timestamptz");
    if let Some(project) = project {
        booked.push(" AND t.project_id = ").push_bind(project.to_owned());
    }
    booked.push(" ORDER BY t.start_at");
    let booked: Vec<Assignment> = booked.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;

    let ids: Vec<&str> = booked.iter().map(|a| a.id.0.as_str()).collect();
    let figures: Vec<Figures> = sqlx::query_as(FIGURES)
        .bind(&user.id)
        .bind(ids)
        .bind(user.is_admin())
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let figures: HashMap<String, Figures> = figures.into_iter().map(|row| (row.id.clone(), row)).collect();
    let mut grouped: HashMap<String, Vec<Assignment>> = HashMap::new();
    for mut assignment in booked {
        if let Some(found) = figures.get(&assignment.id.0)
            && found.visible
        {
            if found.negative_zero {
                return Err(Stop::Forward("a share Python writes as minus zero"));
            }
            assignment.project_name.clone_from(&found.project_name);
            assignment.task_name.clone_from(&found.task_name);
            assignment.effort = Some(effort(found));
        }
        grouped.entry(assignment.resource_id.0.clone()).or_default().push(assignment);
    }

    // The tenant of a token without a `tenant_id` claim, which the platform does not issue, is its user.
    let contacts: Vec<&str> = resources.iter().filter_map(|r| r.contact_id.as_ref().map(|c| c.0.as_str())).collect();
    let phones: Vec<(String, Option<String>)> = sqlx::query_as(
        "SELECT id::text, primary_phone FROM oe_contacts_contact \
         WHERE id::text = ANY($1) AND (tenant_id = $2 OR created_by::text = $2)",
    )
    .bind(contacts)
    .bind(&user.id)
    .fetch_all(&ctx.pool)
    .await?;
    let phones: HashMap<String, String> = phones
        .into_iter()
        .filter_map(|(id, phone)| {
            let phone = text::py_strip(&phone?).to_owned();
            (!phone.is_empty()).then_some((id, phone))
        })
        .collect();

    let entries = resources
        .into_iter()
        .map(|resource| {
            let assignments = grouped.remove(&resource.id.0).unwrap_or_default();
            let phone = resource.contact_id.as_ref().and_then(|c: &Id| phones.get(&c.0).cloned());
            Entry { resource, assignments, phone }
        })
        .collect();
    Reply::json(&Board { period_start: start, period_end: end, project_id: project, entries })
}
