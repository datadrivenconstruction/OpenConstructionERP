//! Bid management: bid packages and what hangs under them, read and changed, and the reads of the
//! requests for quotation.
//!
//! A package copied from another module is read only through that module, so every look-up here
//! asks for `legacy_source IS NULL`, as the Python queries do. Only the tenders show the copies.

mod dec;
mod decide;
mod leveling;
mod packages;
mod parity;
mod plug;
mod reconcile;
mod records;
mod resolve;
mod rfq;
mod rfq_compare;
mod tenders;
mod write;
mod write_more;

use http::{Method, StatusCode};
use oe_core::{Access, Ctx, Module, Principal, Refusal, Rule, State, Stop, ask, projects};

#[must_use]
pub fn module() -> Module {
    let permission = Some("bid_management.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project of the package" };
    let rfq = Some("rfq.read");
    let requested = Access::Project { permission: rfq, rule: Rule::Shared };
    let by_request = Access::NoProject { permission: rfq, reason: "the handler checks the project of the request" };
    let of_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the package",
    };
    let creating = of_record("bid_management.create");
    let changing = of_record("bid_management.update");
    let removing = of_record("bid_management.delete");
    let module = Module::new("bid_management")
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
        .get(
            "analytics",
            "/api/v1/bid-management/bid-packages/{package_id}/analytics",
            by_id,
            State::On,
            parity::analytics,
        )
        .get(
            "parity",
            "/api/v1/bid-management/bid-packages/{package_id}/parity-analytics",
            by_id,
            State::On,
            parity::parity,
        )
        .reading(|ctx| parity::Screen::read(ctx).map(drop))
        .get("rfqs", "/api/v1/bid-management/tenders/rfq/", requested, State::On, rfq::list)
        .reading(|ctx| rfq::Filter::read(ctx).map(drop))
        .get("rfq_bids", "/api/v1/bid-management/tenders/rfq/bids/", by_request, State::On, rfq::bids)
        .reading(|ctx| asked(ctx, "rfq_id").and_then(|_| rfq::bid_page(ctx)).map(drop))
        .get("rfq_bid", "/api/v1/bid-management/tenders/rfq/bids/{bid_id}", by_request, State::On, rfq::bid)
        .get("rfq", "/api/v1/bid-management/tenders/rfq/{rfq_id}", by_request, State::On, rfq::detail)
        .get("rfq_lines", "/api/v1/bid-management/tenders/rfq/{rfq_id}/lines/", by_request, State::On, rfq::lines)
        .get(
            "rfq_comparison",
            "/api/v1/bid-management/tenders/rfq/{rfq_id}/comparison/",
            by_request,
            State::On,
            rfq::comparison,
        )
        .get("rfq_award", "/api/v1/bid-management/tenders/rfq/{rfq_id}/award/", by_request, State::On, rfq::award)
        .get("tender_resolve", "/api/v1/bid-management/tenders/resolve/", by_id, State::On, resolve::resolve)
        .reading(|ctx| resolve::Asked::read(ctx).map(drop))
        .write(
            "delete_package",
            Method::DELETE,
            "/api/v1/bid-management/bid-packages/{package_id}",
            removing,
            State::On,
            write::delete_package,
        )
        .write(
            "publish_package",
            Method::POST,
            "/api/v1/bid-management/bid-packages/{package_id}/publish",
            of_record("bid_management.publish"),
            State::On,
            write::publish_package,
        )
        .write(
            "close_package",
            Method::POST,
            "/api/v1/bid-management/bid-packages/{package_id}/close",
            changing,
            State::On,
            write::close_package,
        )
        .write(
            "cancel_package",
            Method::POST,
            "/api/v1/bid-management/bid-packages/{package_id}/cancel",
            of_record("bid_management.cancel"),
            State::On,
            write::cancel_package,
        )
        .write(
            "delete_line_item",
            Method::DELETE,
            "/api/v1/bid-management/bid-package-line-items/{line_id}",
            removing,
            State::On,
            write::delete_line_item,
        )
        .write(
            "delete_bidder",
            Method::DELETE,
            "/api/v1/bid-management/bidders/{bidder_id}",
            removing,
            State::On,
            write::delete_bidder,
        )
        .write_body(
            "create_invitation",
            Method::POST,
            "/api/v1/bid-management/invitations/",
            creating,
            State::On,
            write::create_invitation,
        )
        .write(
            "delete_invitation",
            Method::DELETE,
            "/api/v1/bid-management/invitations/{invitation_id}",
            removing,
            State::On,
            write::delete_invitation,
        )
        .write(
            "resend_invitation",
            Method::POST,
            "/api/v1/bid-management/invitations/{invitation_id}/resend",
            changing,
            State::On,
            write::resend_invitation,
        )
        .write(
            "mark_invitation_opened",
            Method::POST,
            "/api/v1/bid-management/invitations/{invitation_id}/mark-opened",
            changing,
            State::On,
            write::mark_invitation_opened,
        )
        .write(
            "decline_invitation",
            Method::POST,
            "/api/v1/bid-management/invitations/{invitation_id}/decline",
            changing,
            State::On,
            write::decline_invitation,
        )
        .write_body("create_qa", Method::POST, "/api/v1/bid-management/q-and-a/", creating, State::On, write::create_qa)
        .write_body(
            "update_qa",
            Method::PATCH,
            "/api/v1/bid-management/q-and-a/{qa_id}",
            changing,
            State::On,
            write::update_qa,
        )
        .write(
            "delete_qa",
            Method::DELETE,
            "/api/v1/bid-management/q-and-a/{qa_id}",
            removing,
            State::On,
            write::delete_qa,
        )
        .write_body(
            "answer_qa",
            Method::POST,
            "/api/v1/bid-management/q-and-a/{qa_id}/answer",
            changing,
            State::On,
            write::answer_qa,
        )
        .write_body(
            "update_comparison",
            Method::PATCH,
            "/api/v1/bid-management/comparisons/{comparison_id}",
            changing,
            State::On,
            write::update_comparison,
        )
        .write(
            "delete_comparison",
            Method::DELETE,
            "/api/v1/bid-management/comparisons/{comparison_id}",
            removing,
            State::On,
            write::delete_comparison,
        )
        .write_body(
            "update_award",
            Method::PATCH,
            "/api/v1/bid-management/awards/{award_id}",
            of_record("bid_management.award"),
            State::On,
            write::update_award,
        )
        .write_body(
            "update_rejection",
            Method::PATCH,
            "/api/v1/bid-management/rejections/{rejection_id}",
            changing,
            State::On,
            write::update_rejection,
        )
        .write(
            "delete_rejection",
            Method::DELETE,
            "/api/v1/bid-management/rejections/{rejection_id}",
            removing,
            State::On,
            write::delete_rejection,
        );
    reconcile::declare(tenders::declare(decide::routes(write_more::routes(module)), of_project, by_id))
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
