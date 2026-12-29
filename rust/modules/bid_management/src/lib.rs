//! Bid management: the read routes of bid packages and of what hangs under them.
//!
//! A package copied from another module is read only through that module, so every look-up here
//! asks for `legacy_source IS NULL`, as the Python queries do.

mod leveling;
mod packages;
mod records;

use http::StatusCode;
use oe_core::{Access, Ctx, Module, Principal, Refusal, Rule, State, Stop, ask, projects};

#[must_use]
pub fn module() -> Module {
    let permission = Some("bid_management.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project of the package" };
    Module::new("bid_management")
        .get("packages", "/api/v1/bid-management/bid-packages/", of_project, State::On, packages::list)
        .reading(|ctx| packages::Filter::read(ctx).map(drop))
        .get("package", "/api/v1/bid-management/bid-packages/{package_id}", by_id, State::On, packages::detail)
        .get(
            "dashboard",
            "/api/v1/bid-management/bid-packages/{package_id}/dashboard",
            by_id,
            State::On,
            packages::dashboard,
        )
        .get("qa_board", "/api/v1/bid-management/bid-packages/{package_id}/qa-board", by_id, State::On, records::board)
        .reading(|ctx| ask::id(ctx, "bidder_id").map(drop))
        .get(
            "comparison",
            "/api/v1/bid-management/bid-packages/{package_id}/comparison",
            by_id,
            State::On,
            leveling::comparison,
        )
        .get(
            "leveling_matrix",
            "/api/v1/bid-management/bid-packages/{package_id}/leveling-matrix",
            by_id,
            State::On,
            leveling::matrix,
        )
        .get("lines", "/api/v1/bid-management/bid-package-line-items/", by_id, State::On, records::lines)
        .reading(|ctx| asked(ctx, "package_id").map(drop))
        .get("bidders", "/api/v1/bid-management/bidders/", by_id, State::On, records::bidders)
        .reading(|ctx| asked(ctx, "package_id").map(drop))
        .get("invitations", "/api/v1/bid-management/invitations/", by_id, State::On, records::invitations)
        .reading(|ctx| asked(ctx, "package_id").map(drop))
        .get("submissions", "/api/v1/bid-management/submissions/", by_id, State::On, records::submissions)
        .reading(|ctx| asked(ctx, "package_id").map(drop))
        .get(
            "submission_lines",
            "/api/v1/bid-management/submission-lines/",
            by_id,
            State::On,
            records::submission_lines,
        )
        .reading(|ctx| asked(ctx, "submission_id").map(drop))
        .get("qa", "/api/v1/bid-management/q-and-a/", by_id, State::On, records::questions)
        .reading(|ctx| asked(ctx, "package_id").map(drop))
        .get("plugs", "/api/v1/bid-management/comparisons/{comparison_id}/plugs", by_id, State::On, leveling::plugs)
        .reading(|ctx| leveling::page(ctx).map(drop))
        .get(
            "leveling_table",
            "/api/v1/bid-management/comparisons/{comparison_id}/leveling-table",
            by_id,
            State::On,
            leveling::table,
        )
}

/// An id that the query has to carry.
fn asked<'a>(ctx: &'a Ctx, name: &str) -> Result<&'a str, Stop> {
    ask::required(ask::id(ctx, name)?)
}

fn not_found(detail: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

/// The package, if the caller may open its project.
async fn opened(ctx: &Ctx, user: &Principal, package: &str) -> Result<(), Stop> {
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_bid_management_package WHERE id = $1 AND legacy_source IS NULL")
            .bind(package)
            .fetch_optional(&ctx.pool)
            .await?;
    let project = project.ok_or_else(|| not_found("Bid package not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(())
}

/// The package of a comparison, if the caller may open its project.
async fn compared(ctx: &Ctx, user: &Principal, comparison: &str) -> Result<String, Stop> {
    let package: Option<String> = sqlx::query_scalar(
        "SELECT c.package_id FROM oe_bid_management_comparison c \
         JOIN oe_bid_management_package p ON p.id = c.package_id AND p.legacy_source IS NULL WHERE c.id = $1",
    )
    .bind(comparison)
    .fetch_optional(&ctx.pool)
    .await?;
    let package = package.ok_or_else(|| not_found("Comparison not found"))?;
    opened(ctx, user, &package).await?;
    Ok(package)
}
