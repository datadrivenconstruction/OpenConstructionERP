//! Reinforcement: the imported bending files, their shapes and weights, the manual bar bending
//! schedule with its checks, the member pages, and the two fixed vocabularies. Decimals are written
//! with the digits they are stored with.

mod bar;
mod bbs;
mod check;
mod lists;
mod member;
mod options;
mod shapes;
mod write;

use std::sync::LazyLock;

use http::Method;
use oe_core::{Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop};
use serde::Serialize;
use serde_json::Value;

const READ: Option<&str> = Some("rebar_schedule.read");

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: READ, rule: Rule::Shared };
    let of_import = Access::NoProject { permission: READ, reason: "the handler checks the project of the import" };
    let anyone = Access::Permission("rebar_schedule.read");
    let change = Access::NoProject {
        permission: Some("rebar_schedule.edit"),
        reason: "the handler checks the project of the row",
    };
    let added = Access::ProjectInBody { permission: Some("rebar_schedule.edit"), rule: Rule::Shared };
    // Python mounts the lists with and without the slash.
    Module::new("rebar_schedule")
        .write_body("create_bbs_entry", Method::POST, "/api/v1/rebar-schedule/bbs", added, State::On, bar::create)
        .write_body(
            "create_bbs_entry_slash",
            Method::POST,
            "/api/v1/rebar-schedule/bbs/",
            added,
            State::On,
            bar::create,
        )
        .write_body(
            "update_bbs_entry",
            Method::PATCH,
            "/api/v1/rebar-schedule/bbs/{entry_id}",
            change,
            State::On,
            bar::update,
        )
        .write_body("create_member", Method::POST, "/api/v1/rebar-schedule/members", added, State::On, member::create)
        .write_body(
            "create_member_slash",
            Method::POST,
            "/api/v1/rebar-schedule/members/",
            added,
            State::On,
            member::create,
        )
        .write_body(
            "update_member",
            Method::PATCH,
            "/api/v1/rebar-schedule/members/{member_id}",
            change,
            State::On,
            member::update,
        )
        .write_body(
            "link_member_bars",
            Method::POST,
            "/api/v1/rebar-schedule/members/{member_id}/bars",
            change,
            State::On,
            member::link_bars,
        )
        .write(
            "unlink_member_bar",
            Method::DELETE,
            "/api/v1/rebar-schedule/members/{member_id}/bars/{entry_id}",
            change,
            State::On,
            member::unlink_bar,
        )
        .get("member_page", "/api/v1/rebar-schedule/members/page", of_project, State::On, member::read)
        .reading(member::query)
        .get("member_page_slash", "/api/v1/rebar-schedule/members/page/", of_project, State::On, member::read)
        .reading(member::query)
        .get("validate_bbs", "/api/v1/rebar-schedule/bbs/validation", of_project, State::On, check::validate)
        .reading(check::query)
        .get("validate_bbs_slash", "/api/v1/rebar-schedule/bbs/validation/", of_project, State::On, check::validate)
        .reading(check::query)
        .write(
            "delete_bbs_entry",
            Method::DELETE,
            "/api/v1/rebar-schedule/bbs/{entry_id}",
            change,
            State::On,
            write::bar,
        )
        .write(
            "delete_member",
            Method::DELETE,
            "/api/v1/rebar-schedule/members/{member_id}",
            change,
            State::On,
            write::member,
        )
        .get("super_groups", "/api/v1/rebar-schedule/super-groups", anyone, State::On, super_groups)
        .get("super_groups_slash", "/api/v1/rebar-schedule/super-groups/", anyone, State::On, super_groups)
        .get("shape_codes", "/api/v1/rebar-schedule/shape-codes", anyone, State::On, shape_codes)
        .get("shape_codes_slash", "/api/v1/rebar-schedule/shape-codes/", anyone, State::On, shape_codes)
        .get("list_imports", "/api/v1/rebar-schedule/imports", of_project, State::On, lists::imports)
        .reading(|ctx| lists::imports_page(ctx).map(drop))
        .get("list_imports_slash", "/api/v1/rebar-schedule/imports/", of_project, State::On, lists::imports)
        .reading(|ctx| lists::imports_page(ctx).map(drop))
        .get("list_bbs", "/api/v1/rebar-schedule/bbs", of_project, State::On, bbs::list)
        .get("list_bbs_slash", "/api/v1/rebar-schedule/bbs/", of_project, State::On, bbs::list)
        .get("member_options", "/api/v1/rebar-schedule/members/options", of_project, State::On, options::members)
        .get("member_options_slash", "/api/v1/rebar-schedule/members/options/", of_project, State::On, options::members)
        .get("get_import", "/api/v1/rebar-schedule/imports/{import_id}", of_import, State::On, lists::import)
        .get("list_shapes", "/api/v1/rebar-schedule/imports/{import_id}/shapes", of_import, State::On, lists::shapes)
        .get("cutting", "/api/v1/rebar-schedule/imports/{import_id}/cutting", of_import, State::On, lists::cutting)
}

#[derive(Serialize)]
struct Group {
    code: &'static str,
    kind: &'static str,
}

#[derive(Serialize)]
struct Groups {
    groups: [Group; 6],
    rule_set: &'static str,
    rule_ids: [&'static str; 9],
    max_record_length: u32,
}

/// `SUPER_GROUPS`, their kinds and the rules of `validators.py`.
const GROUPS: Groups = Groups {
    groups: [
        Group { code: "BF2D", kind: "planar_bending_shape" },
        Group { code: "BF3D", kind: "spatial_bending_shape" },
        Group { code: "BFWE", kind: "helix_or_spiral" },
        Group { code: "BFMA", kind: "mesh" },
        Group { code: "BFGT", kind: "lattice_girder" },
        Group { code: "BFAU", kind: "spacer_or_support_cage" },
    ],
    rule_set: "bvbs_abs",
    rule_ids: [
        "bvbs_abs.checksum_valid",
        "bvbs_abs.header_field_order",
        "bvbs_abs.geometry_excludes_spacer",
        "bvbs_abs.ascii_only",
        "bvbs_abs.record_within_length_budget",
        "bvbs_abs.geometry_angle_terminated",
        "bvbs_abs.bend_radius_over_roller",
        "bvbs_abs.developed_length_matches_header",
        "bvbs_abs.mesh_coordinates_non_negative",
    ],
    max_record_length: 1000,
};

async fn super_groups(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&GROUPS)
}

#[derive(Serialize)]
struct ShapeCode {
    standard: String,
    code: String,
    description: String,
    dimensions: Vec<String>,
    formula: String,
    source: String,
}

/// The data file of the Python module, flattened as `bbs.shape_codes` does it.
static SHAPES: LazyLock<Option<Vec<ShapeCode>>> = LazyLock::new(|| {
    let file = include_str!("../../../../backend/app/modules/rebar_schedule/data/shape_codes.json");
    let data: Value = serde_json::from_str(file).ok()?;
    let mut codes = Vec::new();
    for (standard, block) in data.get("standards")?.as_object()? {
        let table = block.get("source")?.as_str()?;
        for shape in block.get("shapes")?.as_array()? {
            let text = |name: &str| shape.get(name)?.as_str().map(str::to_owned);
            let dimensions = shape.get("dimensions")?.as_array()?;
            codes.push(ShapeCode {
                standard: standard.clone(),
                code: text("code")?,
                description: text("description")?,
                dimensions: dimensions.iter().map(|d| d.as_str().map(str::to_owned)).collect::<Option<_>>()?,
                formula: text("formula")?,
                source: text("source").or_else(|| Some(format!("{table}, {}", text("ref")?)))?,
            });
        }
    }
    Some(codes)
});

async fn shape_codes(_: Ctx, _: Principal) -> Outcome {
    let codes = SHAPES.as_ref().ok_or(Stop::Forward("the shape code file has another shape"))?;
    Reply::json(codes)
}

pub(crate) fn page(ctx: &Ctx, default: i64, max: i64) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), default, max)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_data_file_is_read() {
        let codes = SHAPES.as_ref().unwrap();
        assert_eq!(codes.len(), 28);
        assert!(codes[0].source.ends_with(", Table 5"));
    }
}
