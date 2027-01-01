//! People and machines: the register, their certificates, links, skills, calendars and bookings.
//!
//! Every order ends in a unique column. Python leaves certificates and links in the order the
//! database finds them in, which is the order they were entered in until one is changed.

use oe_core::{Ctx, Module, Outcome, Principal, Reply, Stop, ask::Select, stored::failed};
use time::{Date, Duration, OffsetDateTime};

mod board;
mod days;
mod engine;
mod figures;
mod generated;
mod histogram;
mod planning;
mod reads;
mod workforce;
mod write;

use generated::{
    CertificationResponse, ListCertificationsForResource, ListExpiringCertifications, ListLinksForResource, ListSkills,
    ResourceLinkResponse, SkillResponse, certification_response, resource_link_response, skill_response,
};

#[must_use]
pub fn module() -> Module {
    let module = reads::declare(generated::declare(Module::new("resources")));
    workforce::declare(figures::declare(write::declare(histogram::declare(planning::declare(module)))))
}

const OF_RESOURCE: &str = concat!(
    "SELECT ",
    certification_response!(),
    "FROM oe_resources_certification t WHERE t.resource_id = $1 ORDER BY t.created_at, t.id"
);
const EXPIRING: &str = concat!(
    "SELECT ",
    certification_response!(),
    "FROM oe_resources_certification t WHERE t.status = 'valid' AND t.valid_until BETWEEN $1 AND $2 \
     ORDER BY t.valid_until, t.id"
);
const LINKS: &str = concat!(
    "SELECT ",
    resource_link_response!(),
    "FROM oe_resources_resource_link t WHERE t.primary_resource_id = $1 OR t.secondary_resource_id = $1 \
     ORDER BY t.created_at, t.id"
);
const SKILLS: &str = concat!("SELECT ", skill_response!(), "FROM oe_resources_skill t");
const SKILL: &str = concat!("SELECT ", skill_response!(), "FROM oe_resources_skill t WHERE t.id = $1");

async fn list_certifications_for_resource(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListCertificationsForResource::read(&ctx)?;
    let rows: Vec<CertificationResponse> =
        sqlx::query_as(OF_RESOURCE).bind(asked.resource_id).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

/// `valid_until` is a text, so the days are compared as Python writes them.
async fn list_expiring_certifications(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListExpiringCertifications::read(&ctx)?;
    let today = OffsetDateTime::now_utc().date();
    let rows: Vec<CertificationResponse> = sqlx::query_as(EXPIRING)
        .bind(written(today))
        .bind(written(today + Duration::days(asked.days)))
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

fn written(day: Date) -> String {
    format!("{:04}-{:02}-{:02}", day.year(), u8::from(day.month()), day.day())
}

async fn list_links_for_resource(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListLinksForResource::read(&ctx)?;
    let rows: Vec<ResourceLinkResponse> =
        sqlx::query_as(LINKS).bind(asked.resource_id).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn list_skills(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListSkills::read(&ctx)?;
    let rows: Vec<SkillResponse> = Select::new(SKILLS)
        .only("t.category =", asked.category)
        .page("t.code, t.id", asked.limit, asked.offset)
        .build_query_as()
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_skill(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<SkillResponse> =
        sqlx::query_as(SKILL).bind(ctx.id("skill_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such skill, which Python says in the user's language"))?)
}

#[cfg(test)]
mod tests {
    use time::Month;

    use super::*;

    #[test]
    fn days_as_python_writes_them() {
        assert_eq!(written(Date::from_calendar_date(2027, Month::January, 5).unwrap()), "2027-01-05");
    }
}
