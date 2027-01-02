//! Who designs, builds and supplies in the chosen way of delivery, the decisions that led there and
//! the catalogue of forms they are taken from.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, Texts, ask,
    catalogues::{self, Named},
    json::truthy,
    stored::{Id, Record, Stored, failed},
};
use serde::{Serialize, Serializer};
use serde_json::Value;
use sqlx::{FromRow, PgExecutor};

/// A timestamp as `datetime.isoformat` writes it.
macro_rules! iso {
    ($column:literal) => {
        concat!(
            "replace(to_char(",
            $column,
            " AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), '.000000+', '+')"
        )
    };
}

mod allocations;
mod compare;
mod consistency;
mod items;
mod model;
mod write;

const READ: &str = "delivery_model.read";
const NAMED: Named = Named { module: "delivery_model", prefix: "delivery_model.errors" };

#[must_use]
pub fn module() -> Module {
    let project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let reads = Module::new("delivery_model")
        .get(
            "pinned_catalogue",
            "/api/v1/delivery-model/projects/{project_id}/catalogue",
            project,
            State::On,
            pinned_catalogue,
        )
        .get("list_packages", "/api/v1/delivery-model/projects/{project_id}/packages", project, State::On, packages)
        .reading(|ctx| Doing::asked(ctx).map(|_| ()))
        .get("current_decision", "/api/v1/delivery-model/projects/{project_id}/decision", project, State::On, decision)
        .get(
            "decision_history",
            "/api/v1/delivery-model/projects/{project_id}/decisions",
            project,
            State::On,
            decisions,
        );
    let writes = compare::routes(items::routes(write::routes(reads)));
    consistency::routes(model::routes(allocations::routes(writes)))
}

/// `with_label_texts`: whatever has a key of a text but no text of its own gets the one of the reader.
fn labelled(fields: &Record, texts: &Texts, language: &str) -> Result<Record, Stop> {
    let mut out = Record::new();
    for (name, value) in fields {
        out.insert(name.clone(), labelled_value(value, texts, language)?);
    }
    let key = fields.get("name_key").and_then(Value::as_str).filter(|key| !key.is_empty());
    if let Some(key) = key
        && !fields.get("labels").is_some_and(truthy)
    {
        let text = if texts.has(key)? {
            Value::Object(Record::from_iter([(language.to_owned(), texts.say(key, &[])?.into())]))
        } else {
            Value::Null
        };
        out.insert("labels".to_owned(), text);
    }
    Ok(out)
}

fn labelled_value(value: &Value, texts: &Texts, language: &str) -> Result<Value, Stop> {
    match value {
        Value::Array(items) => items.iter().map(|item| labelled_value(item, texts, language)).collect(),
        Value::Object(fields) => labelled(fields, texts, language).map(Value::Object),
        other => Ok(other.clone()),
    }
}

/// The forms, parties and criteria the project has pinned.
async fn pinned_catalogue(ctx: Ctx, _: Principal) -> Outcome {
    let pin = catalogues::pin(&ctx, "oe_delivery_model_model").await?;
    let pin = pin.ok_or_else(|| NAMED.not_found(&ctx, "model_missing"))?;
    let body = catalogues::pinned(&ctx, "delivery_forms", &pin, NAMED)?;
    let texts = ctx.texts("modules/delivery_model/messages")?;
    catalogues::answer(&labelled(&body, &texts, ctx.language)?)
}

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: usize,
    offset: usize,
    limit: usize,
}

fn page<T: Serialize>(items: Vec<T>) -> Outcome {
    let total = items.len();
    Reply::json(&Page { items, total, offset: 0, limit: total })
}

struct Doing {
    designs: Option<bool>,
    builds: Option<bool>,
    supplies: Option<bool>,
}

impl Doing {
    fn asked(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            designs: ask::flag(ctx, "designs")?,
            builds: ask::flag(ctx, "builds")?,
            supplies: ask::flag(ctx, "supplies")?,
        })
    }

    fn fits(&self, row: &Package) -> bool {
        let fits = |asked: Option<bool>, does| asked.is_none_or(|asked| asked == does);
        fits(self.designs, row.designs) && fits(self.builds, row.builds) && fits(self.supplies, row.supplies)
    }
}

#[derive(FromRow)]
struct Package {
    id: Id,
    code: String,
    title: String,
    kind: String,
    designs: bool,
    builds: bool,
    supplies: bool,
    manages: bool,
    party: String,
    contracting_party: String,
    price_basis: Option<String>,
    standard_form: String,
    parent_id: Option<Id>,
    scope: String,
    wbs_ref: String,
    boq_ref: String,
    need_date: Option<String>,
    status: String,
    link_kind: Option<String>,
    link_id: String,
    linked: bool,
    linked_status: Option<String>,
    linked_contract_type: Option<String>,
}

#[derive(Serialize)]
struct Link<'a> {
    kind: &'a str,
    id: &'a str,
    status: Option<&'a str>,
    missing: bool,
}

#[derive(Serialize)]
struct Planned<'a> {
    id: &'a Id,
    code: &'a str,
    title: &'a str,
    kind: &'a str,
    designs: bool,
    builds: bool,
    supplies: bool,
    manages: bool,
    party: &'a str,
    contracting_party: &'a str,
    price_basis: Option<&'a str>,
    standard_form: &'a str,
    parent_id: Option<&'a Id>,
    scope: &'a str,
    wbs_ref: &'a str,
    boq_ref: &'a str,
    need_date: Option<&'a str>,
    status: &'a str,
    effective_status: &'a str,
    link: Option<Link<'a>>,
    linked_contract_type: Option<&'a str>,
}

impl Package {
    fn link_kind(&self) -> Option<&str> {
        self.link_kind.as_deref().filter(|kind| !kind.is_empty())
    }

    fn effective(&self) -> &str {
        effective(&self.status, self.link_kind(), self.linked_status.as_deref())
    }

    fn planned(&self) -> Planned<'_> {
        Planned {
            id: &self.id,
            code: &self.code,
            title: &self.title,
            kind: &self.kind,
            designs: self.designs,
            builds: self.builds,
            supplies: self.supplies,
            manages: self.manages,
            party: &self.party,
            contracting_party: &self.contracting_party,
            price_basis: self.price_basis.as_deref(),
            standard_form: &self.standard_form,
            parent_id: self.parent_id.as_ref(),
            scope: &self.scope,
            wbs_ref: &self.wbs_ref,
            boq_ref: &self.boq_ref,
            need_date: self.need_date.as_deref(),
            status: &self.status,
            effective_status: self.effective(),
            link: self.link_kind().map(|kind| Link {
                kind,
                id: &self.link_id,
                status: self.linked_status.as_deref(),
                missing: !self.linked,
            }),
            linked_contract_type: self.linked_contract_type.as_deref(),
        }
    }
}

/// The state of a package: its own once it is closed or cancelled, else what the linked record says.
fn effective<'a>(stored: &'a str, kind: Option<&str>, linked: Option<&str>) -> &'a str {
    if matches!(stored, "closed" | "cancelled") {
        return stored;
    }
    let (Some(kind), Some(linked)) = (kind, linked) else { return "planned" };
    let linked = linked.to_lowercase();
    match (kind, linked.as_str()) {
        ("bid_package" | "rfq" | "subcontract_agreement", "draft" | "cancelled")
        | ("tender_package" | "contract", "draft") => "planned",
        ("bid_package" | "rfq", "awarded")
        | ("tender_package", "awarded" | "closed")
        | ("subcontract_agreement" | "contract", "active" | "suspended" | "completed" | "terminated") => "awarded",
        _ => "in_procurement",
    }
}

/// The packages of a project, or the one with this id, each with the state of what it is linked to.
async fn rows(db: impl PgExecutor<'_>, project: &str, id: Option<&str>) -> Result<Vec<Package>, Stop> {
    sqlx::query_as(
        "SELECT p.id, p.code, p.title, p.kind, p.designs, p.builds, p.supplies, p.manages, p.party, \
                p.contracting_party, p.price_basis, p.standard_form, p.parent_id, p.scope, p.wbs_ref, p.boq_ref, \
                p.need_date, p.status, p.link_kind, coalesce(p.link_id, 'None') AS link_id, \
                l.found IS NOT NULL AS linked, l.status AS linked_status, l.contract_type AS linked_contract_type \
           FROM oe_delivery_model_package p \
           LEFT JOIN LATERAL ( \
                SELECT true AS found, status::text AS status, NULL::text AS contract_type \
                  FROM oe_bid_management_package \
                 WHERE p.link_kind = 'bid_package' AND id = p.link_id AND legacy_source IS NULL \
                UNION ALL SELECT true, status::text, NULL \
                  FROM oe_tendering_package WHERE p.link_kind = 'tender_package' AND id = p.link_id \
                UNION ALL SELECT true, status::text, NULL \
                  FROM oe_rfq_rfq WHERE p.link_kind = 'rfq' AND id = p.link_id \
                UNION ALL SELECT true, status::text, NULL \
                  FROM oe_subcontractors_agreement WHERE p.link_kind = 'subcontract_agreement' AND id = p.link_id \
                UNION ALL SELECT true, status::text, contract_type::text \
                  FROM oe_contracts_contract WHERE p.link_kind = 'contract' AND id = p.link_id \
           ) l ON true \
          WHERE p.project_id = $1 AND ($2::text IS NULL OR p.id = $2) ORDER BY p.sort_order, p.code",
    )
    .bind(project)
    .bind(id)
    .fetch_all(db)
    .await
    .map_err(failed)
}

async fn packages(ctx: Ctx, _: Principal) -> Outcome {
    let doing = Doing::asked(&ctx)?;
    let project = ctx.project()?;
    let started: bool = sqlx::query_scalar("SELECT EXISTS (SELECT FROM oe_delivery_model_model WHERE project_id = $1)")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    if !started {
        return Err(Stop::Forward("no delivery model"));
    }
    let rows = rows(&ctx.pool, project, None).await?;
    page(rows.iter().filter(|row| row.effective() != "cancelled" && doing.fits(row)).map(Package::planned).collect())
}

/// An empty record stands for a value that is not there.
fn or_empty<S: Serializer>(value: &Stored<Option<Record>>, to: S) -> Result<S::Ok, S::Error> {
    match &value.0 {
        Some(fields) => fields.serialize(to),
        None => to.collect_map(std::iter::empty::<(&str, &str)>()),
    }
}

#[derive(Serialize, FromRow)]
struct Decision {
    id: Id,
    form_code: String,
    option_id: Option<Id>,
    status: String,
    rationale: String,
    #[serde(serialize_with = "or_empty")]
    snapshot: Stored<Option<Record>>,
    #[serde(serialize_with = "or_empty")]
    owner_capability: Stored<Option<Record>>,
    #[serde(serialize_with = "or_empty")]
    dispositions: Stored<Option<Record>>,
    proposed_by: Option<Id>,
    proposed_at: Option<String>,
    approved_by: Option<Id>,
    approved_at: Option<String>,
    approval_source: String,
    governance_document_id: Option<Id>,
    governance_ref_id: Option<Id>,
    bound_revision_id: Option<Id>,
    bound_content_hash: Option<String>,
    supersedes_id: Option<Id>,
    snapshot_hash: Option<String>,
    record_matches_bound_revision: Option<bool>,
    four_eyes: Option<bool>,
    four_eyes_violated: bool,
    approval_blocked_reason: Option<String>,
    is_current: bool,
}

/// The decisions, the newest first. While a decision is out for approval the read may have to
/// record the outcome, and that is Python's to do.
async fn views(ctx: &Ctx) -> Result<Vec<Decision>, Stop> {
    let project = ctx.project()?;
    let waiting: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT FROM oe_delivery_model_model WHERE project_id = $1 \
            AND (status = 'proposed' OR status IN ('reopened', 'under_evaluation') AND change_request_id IS NOT NULL))",
    )
    .bind(project)
    .fetch_one(&ctx.pool)
    .await?;
    if waiting {
        return Err(Stop::Forward("a decision that waits for its outcome"));
    }
    sqlx::query_as(concat!(
        "SELECT d.id, d.form_code, d.option_id, d.status, d.rationale, d.snapshot::text AS snapshot, \
                d.owner_capability::text AS owner_capability, d.dispositions::text AS dispositions, d.proposed_by, ",
        iso!("d.proposed_at"),
        " AS proposed_at, d.approved_by, ",
        iso!("d.approved_at"),
        " AS approved_at, d.approval_source, d.governance_document_id, d.governance_ref_id, d.bound_revision_id, \
                d.bound_content_hash, d.supersedes_id, d.snapshot_hash, \
                nullif(d.snapshot_hash, '') = nullif(d.bound_content_hash, '') AS record_matches_bound_revision, \
                d.four_eyes, coalesce(d.four_eyes AND d.approved_by = d.proposed_by, false) AS four_eyes_violated, \
                nullif(d.approval_blocked_reason, '') AS approval_blocked_reason, \
                coalesce(m.current_decision_id = d.id, false) AS is_current \
           FROM oe_delivery_model_decision d LEFT JOIN oe_delivery_model_model m ON m.project_id = d.project_id \
          WHERE d.project_id = $1 ORDER BY d.created_at DESC"
    ))
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)
}

async fn decisions(ctx: Ctx, _: Principal) -> Outcome {
    page(views(&ctx).await?)
}

async fn decision(ctx: Ctx, _: Principal) -> Outcome {
    let current = views(&ctx).await?.into_iter().find(|decision| decision.is_current);
    Reply::json(&current.ok_or(Stop::Forward("no current decision"))?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn state_of_a_package() {
        for (stored, kind, linked, expected) in [
            ("closed", Some("contract"), Some("draft"), "closed"),
            ("planned", None, Some("active"), "planned"),
            ("planned", Some("contract"), None, "planned"),
            ("planned", Some("contract"), Some("Active"), "awarded"),
            ("planned", Some("contract"), Some("cancelled"), "in_procurement"),
            ("planned", Some("tender_package"), Some("closed"), "awarded"),
            ("planned", Some("rfq"), Some("cancelled"), "planned"),
            ("planned", Some("other"), Some("draft"), "in_procurement"),
        ] {
            assert_eq!(effective(stored, kind, linked), expected, "{stored} {kind:?} {linked:?}");
        }
    }
}
