//! The main contract tender: the routes under the tenders API of bid management.
//!
//! The old `/api/v1/tendering` addresses stay with Python. An id that is not a tender package
//! here goes to Python too, which also answers to the ids of the newer records.

mod addenda;
mod analysis;
mod award;
mod bill_reads;
mod extras;
mod header;
mod lifecycle;
mod mirror;
mod package_reads;
mod packages;
mod rounds;
mod staff;
mod write;

use http::Method;
use oe_core::{Access, Module, Rule, State, ask};

macro_rules! main_contract {
    ($path:literal) => {
        concat!("/api/v1/bid-management/tenders/main-contract", $path)
    };
}

#[must_use]
pub fn module() -> Module {
    let permission = Some("tendering.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project of the package" };
    let root = Access::NoProject { permission, reason: "the handler checks the project the query names" };
    let asking = Access::NoProject {
        permission: Some("tendering.clarification.read"),
        reason: "the handler checks the project of the package",
    };
    let amending = Access::NoProject {
        permission: Some("tendering.addendum.read"),
        reason: "the handler checks the project of the package",
    };
    let leveling = Access::NoProject {
        permission: Some("tendering.leveling.read"),
        reason: "the handler checks the project of the package",
    };
    let comparing = Access::NoProject {
        permission: Some("tendering.comparison.read"),
        reason: "the handler checks the project of the package",
    };
    Module::new("tendering")
        .get("package_scope", main_contract!("/packages/{package_id}/scope"), by_id, State::On, bill_reads::scope)
        .get(
            "section_awards",
            main_contract!("/packages/{package_id}/section-awards/"),
            by_id,
            State::On,
            bill_reads::section_awards,
        )
        .get(
            "comparison",
            main_contract!("/packages/{package_id}/comparison/"),
            comparing,
            State::On,
            bill_reads::comparison,
        )
        .get("package_addenda", main_contract!("/packages/{package_id}/addenda/"), amending, State::On, staff::addenda)
        .get("sealed_status", main_contract!("/packages/{package_id}/sealed/"), by_id, State::On, staff::sealed_status)
        .get(
            "bid_invitations",
            main_contract!("/packages/{package_id}/bid-invitations/"),
            by_id,
            State::On,
            staff::bid_invitations,
        )
        .get("reminder_plan", main_contract!("/packages/{package_id}/reminders/"), by_id, State::On, staff::reminders)
        .get("rejections", main_contract!("/packages/{package_id}/rejections/"), by_id, State::On, staff::rejections)
        .write_body(
            "create_package",
            Method::POST,
            main_contract!("/packages/"),
            changing("tendering.create"),
            State::On,
            lifecycle::create_package,
        )
        .write_body(
            "update_package",
            Method::PATCH,
            main_contract!("/packages/{package_id}"),
            changing("tendering.update"),
            State::On,
            lifecycle::update_package,
        )
        .write_body(
            "cancel_package",
            Method::POST,
            main_contract!("/packages/{package_id}/cancel/"),
            changing("tendering.delete"),
            State::On,
            lifecycle::cancel_package,
        )
        .write_body(
            "create_bid",
            Method::POST,
            main_contract!("/packages/{package_id}/bids/"),
            changing("tendering.bid.create"),
            State::On,
            lifecycle::create_bid,
        )
        .write_body(
            "set_submission_mode",
            Method::PUT,
            main_contract!("/packages/{package_id}/submission-mode/"),
            changing("tendering.sealed.manage"),
            State::On,
            lifecycle::submission_mode,
        )
        .write(
            "open_sealed_bids",
            Method::POST,
            main_contract!("/packages/{package_id}/sealed/open/"),
            changing("tendering.sealed.open"),
            State::On,
            lifecycle::open_sealed,
        )
        .get("package", main_contract!("/packages/{package_id}"), by_id, State::On, package_reads::get_package)
        .get("bids", main_contract!("/packages/{package_id}/bids/"), by_id, State::On, package_reads::bids)
        .get(
            "documents",
            main_contract!("/packages/{package_id}/documents/"),
            by_id,
            State::On,
            package_reads::documents,
        )
        .get(
            "bid_files",
            main_contract!("/packages/{package_id}/bid-files/"),
            by_id,
            State::On,
            package_reads::bid_files,
        )
        .get(
            "price_mirror",
            main_contract!("/packages/{package_id}/price-mirror/"),
            comparing,
            State::On,
            bill_reads::price_mirror,
        )
        .reading(|ctx| ask::flag(ctx, "validate").map(drop))
        .get(
            "leveling_matrix",
            main_contract!("/packages/{package_id}/leveling-matrix/"),
            leveling,
            State::On,
            bill_reads::leveling,
        )
        .get("rounds", main_contract!("/packages/{package_id}/rounds/"), by_id, State::On, rounds::list)
        .write_body(
            "add_round",
            Method::POST,
            main_contract!("/packages/{package_id}/bids/{bid_id}/rounds/"),
            changing("tendering.award"),
            State::On,
            rounds::add,
        )
        .write(
            "mark_round_final",
            Method::POST,
            main_contract!("/packages/{package_id}/rounds/{round_id}/final/"),
            changing("tendering.award"),
            State::On,
            rounds::mark_final,
        )
        .reading(|ctx| ask::flag(ctx, "final").map(drop))
        .get("root", main_contract!("/"), root, State::On, packages::root)
        .reading(|ctx| {
            ask::id(ctx, "project_id")?;
            packages::page(ctx).map(drop)
        })
        .get("packages", main_contract!("/packages/"), of_project, State::On, packages::list)
        .reading(|ctx| packages::page(ctx).map(drop))
        .get("recipients", main_contract!("/packages/{package_id}/recipients/"), by_id, State::On, packages::recipients)
        .get("excerpts", main_contract!("/packages/{package_id}/excerpts/"), by_id, State::On, packages::excerpts)
        .get(
            "clarifications",
            main_contract!("/packages/{package_id}/clarifications/"),
            asking,
            State::On,
            packages::clarifications,
        )
        .reading(|ctx| packages::questions_page(ctx).map(drop))
        .get("bid_analysis", main_contract!("/bid-analysis/"), of_project, State::On, analysis::report)
        .write_body(
            "attach_package_documents",
            Method::POST,
            main_contract!("/packages/{package_id}/documents/"),
            changing("tendering.update"),
            State::On,
            write::attach,
        )
        .write(
            "detach_package_document",
            Method::DELETE,
            main_contract!("/packages/{package_id}/documents/{link_id}/"),
            changing("tendering.update"),
            State::On,
            write::detach,
        )
        .write(
            "remove_package_recipient",
            Method::DELETE,
            main_contract!("/packages/{package_id}/recipients/{recipient_id}"),
            changing("tendering.distribute"),
            State::On,
            write::remove_recipient,
        )
        .write(
            "revoke_bid_invitation",
            Method::POST,
            main_contract!("/packages/{package_id}/bid-invitations/{invitation_id}/revoke/"),
            changing("tendering.distribute"),
            State::On,
            write::revoke,
        )
        .write_body(
            "link_invitation_party",
            Method::PUT,
            main_contract!("/packages/{package_id}/bid-invitations/{invitation_id}/party/"),
            changing("tendering.distribute"),
            State::On,
            write::link_invitation,
        )
        .write(
            "unlink_invitation_party",
            Method::DELETE,
            main_contract!("/packages/{package_id}/bid-invitations/{invitation_id}/party/"),
            changing("tendering.distribute"),
            State::On,
            write::unlink_invitation,
        )
        .write_body(
            "update_bid",
            Method::PATCH,
            main_contract!("/bids/{bid_id}"),
            changing("tendering.bid.update"),
            State::On,
            lifecycle::update_bid,
        )
        .write_body(
            "link_bid_party",
            Method::PUT,
            main_contract!("/bids/{bid_id}/party/"),
            changing("tendering.bid.update"),
            State::On,
            write::link_bid,
        )
        .write(
            "unlink_bid_party",
            Method::DELETE,
            main_contract!("/bids/{bid_id}/party/"),
            changing("tendering.bid.update"),
            State::On,
            write::unlink_bid,
        )
        .write_body(
            "answer_clarification",
            Method::POST,
            main_contract!("/packages/{package_id}/clarifications/{clarification_id}/answer/"),
            changing("tendering.clarification.manage"),
            State::On,
            write::answer,
        )
        .write(
            "delete_round",
            Method::DELETE,
            main_contract!("/packages/{package_id}/rounds/{round_id}/"),
            changing("tendering.award"),
            State::On,
            write::delete_round,
        )
        .write_body(
            "create_package_addendum",
            Method::POST,
            main_contract!("/packages/{package_id}/addenda/"),
            changing("tendering.addendum.create"),
            State::On,
            addenda::create,
        )
        .write(
            "publish_package_addendum",
            Method::POST,
            main_contract!("/addenda/{addendum_id}/publish/"),
            changing("tendering.addendum.publish"),
            State::On,
            addenda::publish,
        )
        .write_body(
            "create_clarification",
            Method::POST,
            main_contract!("/packages/{package_id}/clarifications/"),
            changing("tendering.clarification.manage"),
            State::On,
            addenda::ask,
        )
        .write(
            "promote_clarification",
            Method::POST,
            main_contract!("/packages/{package_id}/clarifications/{clarification_id}/promote/"),
            changing("tendering.addendum.create"),
            State::On,
            addenda::promote,
        )
        .write(
            "publish_clarification",
            Method::POST,
            main_contract!("/packages/{package_id}/clarifications/{clarification_id}/publish/"),
            changing("tendering.clarification.publish"),
            State::On,
            addenda::publish_answer,
        )
        .write(
            "delete_package",
            Method::DELETE,
            main_contract!("/packages/{package_id}"),
            changing("tendering.delete"),
            State::On,
            addenda::delete,
        )
        .get("package_header", main_contract!("/packages/{package_id}/header/"), by_id, State::On, header::read)
        .write_body(
            "put_package_header",
            Method::PUT,
            main_contract!("/packages/{package_id}/header/"),
            changing("tendering.update"),
            State::On,
            header::change,
        )
        .get("timeline", main_contract!("/packages/{package_id}/timeline/"), by_id, State::On, staff::timeline)
        .write_body(
            "acknowledge_package_addendum",
            Method::POST,
            main_contract!("/addenda/{addendum_id}/acknowledge/"),
            changing("tendering.addendum.acknowledge"),
            State::On,
            addenda::acknowledge,
        )
        .write_body(
            "add_package_recipient",
            Method::POST,
            main_contract!("/packages/{package_id}/recipients/"),
            changing("tendering.distribute"),
            State::On,
            extras::add_recipient,
        )
        .write_body(
            "set_excerpts",
            Method::PUT,
            main_contract!("/packages/{package_id}/excerpts/"),
            changing("tendering.update"),
            State::On,
            extras::set_excerpts,
        )
        .get("award_terms", main_contract!("/packages/{package_id}/award-terms/"), by_id, State::On, award::read)
        .write_body(
            "save_award_terms",
            Method::PUT,
            main_contract!("/packages/{package_id}/award-terms/"),
            changing("tendering.award"),
            State::On,
            award::save,
        )
        .write_body(
            "preview_award_terms",
            Method::POST,
            main_contract!("/packages/{package_id}/award-terms/preview/"),
            changing("tendering.read"),
            State::On,
            award::try_out,
        )
        .get(
            "bid_award_preview",
            main_contract!("/packages/{package_id}/award-preview/"),
            by_id,
            State::On,
            award::of_bid,
        )
}

const fn changing(permission: &'static str) -> Access {
    Access::NoProject { permission: Some(permission), reason: "the handler checks the project of the package" }
}
