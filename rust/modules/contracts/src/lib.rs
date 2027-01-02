//! Contracts: the registers of a project's contracts and of what hangs on one of them.
//!
//! A record Python would not find is left to Python, which words that refusal in the user's language.

mod breakdown;
mod closing;
pub mod hakedis;
mod indexed;
mod lines;
mod note;
mod parties;
mod payment;
mod plan;
mod plan_rules;
mod quantities;
mod reads;
mod records;
mod regimes;
mod releases;
mod retention;
mod schedule;
mod settle;
mod sov;
mod state;
mod templates;
mod transitions;
mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, failed},
};
use records::{
    CLAIM_LINES, Claim, ClaimLine, Contract, DAMAGES, DOCUMENT, Damages, Directory, Document, EXTENSION, Extension,
    FEE, FINAL_ACCOUNT, Fee, FinalAccount, GAINSHARE, Gainshare, LINES, Line, Milestone, Party, SCHEDULE, SECURITY,
    Schedule, Security, TYPES, TypeConfiguration, claim_columns, contract_columns, milestone_columns, parties, rows,
};
use serde::Serialize;
use sqlx::{FromRow, Postgres, QueryBuilder, postgres::PgRow};

const MISSING: Stop = Stop::Forward("Python translates this refusal");
const PERMISSION: Option<&str> = Some("contracts.read");
const APPROVE: &str = "/api/v1/contracts/progress-claims/{claim_id}/approve";
const QUANTITIES: &str = "/api/v1/contracts/progress-claim-lines/{line_id}/quantities";
const PLAN: &str = "/api/v1/contracts/contracts/{contract_id}/payment-plan";
const CERTIFY: &str = "/api/v1/contracts/progress-claims/{claim_id}/certify";
const REJECT: &str = "/api/v1/contracts/progress-claims/{claim_id}/reject";
const PAID: &str = "/api/v1/contracts/progress-claims/{claim_id}/mark-paid";

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: PERMISSION, rule: Rule::Shared };
    let by_id = Access::NoProject { permission: PERMISSION, reason: "the handler checks the project of the contract" };
    let catalogue = Access::Permission("contracts.read");
    let module = releases::add(claim_lines_by_hand(settling(writes(reads_of(of_project, by_id, catalogue)))));
    let module = templates::add(regimes::add(retention::add(reads::add(module))));
    indexed::add(hakedis::claim::add(closing::add(sov::add(state::add(module)))))
}

fn reads_of(of_project: Access, by_id: Access, catalogue: Access) -> Module {
    Module::new("contracts")
        .shipped("list_compliance_rule_packs", "/api/v1/contracts/compliance-rule-packs/", Access::SignedIn)
        .shipped(
            "list_price_adjustment_regimes",
            "/api/v1/contracts/price-adjustment/regimes/",
            Access::Permission("contracts.read"),
        )
        .get("list", "/api/v1/contracts/contracts/", of_project, State::On, list)
        .reading(|ctx| page(ctx).map(drop))
        .get("types", "/api/v1/contracts/type-configurations/", catalogue, State::On, types)
        .get("detail", "/api/v1/contracts/contracts/{contract_id}", by_id, State::On, detail)
        .get("lines", "/api/v1/contracts/contracts/{contract_id}/lines", by_id, State::On, lines)
        .get("counterparty", "/api/v1/contracts/contracts/{contract_id}/counterparty", by_id, State::On, counterparty)
        .get("parties", "/api/v1/contracts/contracts/{contract_id}/parties", by_id, State::On, party_list)
        .get("party", "/api/v1/contracts/contracts/parties/{party_id}", by_id, State::On, party)
        .get("documents", "/api/v1/contracts/contracts/{contract_id}/documents", by_id, State::On, documents)
        .get("document", "/api/v1/contracts/contracts/documents/{document_id}", by_id, State::On, |ctx, user| {
            one::<Document>(ctx, user, "document_id", DOCUMENT, |row| &row.contract_id)
        })
        .get("milestones", "/api/v1/contracts/contracts/{contract_id}/milestones", by_id, State::On, milestones)
        .get("milestone", "/api/v1/contracts/contracts/milestones/{milestone_id}", by_id, State::On, milestone)
        .get("payment_plan", PLAN, by_id, State::On, plan::answer)
        .get(
            "get_breakdown",
            "/api/v1/contracts/contracts/{contract_id}/sov/breakdown",
            by_id,
            State::On,
            breakdown::get,
        )
        .get(
            "milestone_schedule",
            "/api/v1/contracts/contracts/{contract_id}/milestone-schedule",
            by_id,
            State::On,
            schedule::answer,
        )
        .get("securities", "/api/v1/contracts/contracts/{contract_id}/securities", by_id, State::On, securities)
        .get("security", "/api/v1/contracts/contracts/securities/{security_id}", by_id, State::On, |ctx, user| {
            one::<Security>(ctx, user, "security_id", SECURITY, |row| &row.contract_id)
        })
        .get("extensions", "/api/v1/contracts/contracts/{contract_id}/eot-claims", by_id, State::On, extensions)
        .get("extension", "/api/v1/contracts/contracts/eot-claims/{eot_id}", by_id, State::On, |ctx, user| {
            one::<Extension>(ctx, user, "eot_id", EXTENSION, |row| &row.contract_id)
        })
        .get(
            "extension_summary",
            "/api/v1/contracts/contracts/{contract_id}/eot-summary",
            by_id,
            State::On,
            schedule::extensions,
        )
        .get("claims", "/api/v1/contracts/progress-claims/", by_id, State::On, claims)
        .get("claim", "/api/v1/contracts/progress-claims/{claim_id}", by_id, State::On, claim)
        .get("claim_lines", "/api/v1/contracts/progress-claims/{claim_id}/lines", by_id, State::On, claim_lines)
        .get("final_account", "/api/v1/contracts/final-accounts/{account_id}", by_id, State::On, |ctx, user| {
            one::<FinalAccount>(ctx, user, "account_id", FINAL_ACCOUNT, |row| &row.contract_id)
        })
        .get(
            "retention_schedule",
            "/api/v1/contracts/retention-schedules/{schedule_id}",
            by_id,
            State::On,
            |ctx, user| one::<Schedule>(ctx, user, "schedule_id", SCHEDULE, |row| &row.contract_id),
        )
        .get("fee", "/api/v1/contracts/fee-structures/{fee_id}", by_id, State::On, |ctx, user| {
            one::<Fee>(ctx, user, "fee_id", FEE, |row| &row.contract_id)
        })
        .get("gainshare", "/api/v1/contracts/gainshare-configurations/{config_id}", by_id, State::On, |ctx, user| {
            one::<Gainshare>(ctx, user, "config_id", GAINSHARE, |row| &row.contract_id)
        })
        .get("damages", "/api/v1/contracts/ld-clauses/{ld_id}", by_id, State::On, |ctx, user| {
            one::<Damages>(ctx, user, "ld_id", DAMAGES, |row| &row.contract_id)
        })
}

/// The writes of the records that hang on a contract.
fn writes(module: Module) -> Module {
    let may = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the contract",
    };
    let (create, update, delete) = (may("contracts.create"), may("contracts.update"), may("contracts.delete"));
    let (post, patch, remove) = (Method::POST, Method::PATCH, Method::DELETE);
    module
        .write_body(
            "preview_breakdown",
            post.clone(),
            "/api/v1/contracts/contracts/{contract_id}/sov/breakdown/preview",
            may("contracts.read"),
            State::On,
            breakdown::preview,
        )
        .write_body(
            "create_fee_structure",
            post.clone(),
            "/api/v1/contracts/fee-structures/",
            create,
            State::On,
            write::create_fee_structure,
        )
        .write_body(
            "update_fee_structure",
            patch.clone(),
            "/api/v1/contracts/fee-structures/{fee_id}",
            update,
            State::On,
            write::update_fee_structure,
        )
        .write(
            "delete_fee_structure",
            remove.clone(),
            "/api/v1/contracts/fee-structures/{fee_id}",
            delete,
            State::On,
            write::delete_fee_structure,
        )
        .write_body(
            "create_gainshare_config",
            post.clone(),
            "/api/v1/contracts/gainshare-configurations/",
            create,
            State::On,
            write::create_gainshare_config,
        )
        .write_body(
            "update_gainshare_config",
            patch.clone(),
            "/api/v1/contracts/gainshare-configurations/{config_id}",
            update,
            State::On,
            write::update_gainshare_config,
        )
        .write(
            "delete_gainshare_config",
            remove.clone(),
            "/api/v1/contracts/gainshare-configurations/{config_id}",
            delete,
            State::On,
            write::delete_gainshare_config,
        )
        .write_body(
            "create_ld_clause",
            post.clone(),
            "/api/v1/contracts/ld-clauses/",
            create,
            State::On,
            write::create_ld_clause,
        )
        .write_body(
            "update_ld_clause",
            patch.clone(),
            "/api/v1/contracts/ld-clauses/{ld_id}",
            update,
            State::On,
            write::update_ld_clause,
        )
        .write(
            "delete_ld_clause",
            remove.clone(),
            "/api/v1/contracts/ld-clauses/{ld_id}",
            delete,
            State::On,
            write::delete_ld_clause,
        )
        .write_body(
            "create_contract_document",
            post.clone(),
            "/api/v1/contracts/contracts/{contract_id}/documents",
            create,
            State::On,
            write::create_contract_document,
        )
        .write_body(
            "update_contract_document",
            patch.clone(),
            "/api/v1/contracts/contracts/documents/{document_id}",
            update,
            State::On,
            write::update_contract_document,
        )
        .write(
            "delete_contract_document",
            remove.clone(),
            "/api/v1/contracts/contracts/documents/{document_id}",
            delete,
            State::On,
            write::delete_contract_document,
        )
        .write_body(
            "update_contract_security",
            patch.clone(),
            "/api/v1/contracts/contracts/securities/{security_id}",
            update,
            State::On,
            write::update_contract_security,
        )
        .write(
            "delete_contract_security",
            remove.clone(),
            "/api/v1/contracts/contracts/securities/{security_id}",
            delete,
            State::On,
            write::delete_contract_security,
        )
        .write_body(
            "create_eot_claim",
            post.clone(),
            "/api/v1/contracts/contracts/{contract_id}/eot-claims",
            create,
            State::On,
            write::create_eot_claim,
        )
        .write_body(
            "update_eot_claim",
            patch.clone(),
            "/api/v1/contracts/contracts/eot-claims/{eot_id}",
            update,
            State::On,
            write::update_eot_claim,
        )
        .write(
            "delete_eot_claim",
            remove.clone(),
            "/api/v1/contracts/contracts/eot-claims/{eot_id}",
            delete,
            State::On,
            write::delete_eot_claim,
        )
        .write(
            "delete_contract_milestone",
            remove.clone(),
            "/api/v1/contracts/contracts/milestones/{milestone_id}",
            delete,
            State::On,
            write::delete_contract_milestone,
        )
        .write(
            "delete_contract_line",
            remove.clone(),
            "/api/v1/contracts/contracts/lines/{line_id}",
            delete,
            State::On,
            write::delete_contract_line,
        )
        .write(
            "delete_contract",
            remove.clone(),
            "/api/v1/contracts/contracts/{contract_id}",
            delete,
            State::On,
            write::delete_contract,
        )
        .write_body(
            "create_contract_party",
            post.clone(),
            "/api/v1/contracts/contracts/{contract_id}/parties",
            create,
            State::On,
            parties::create,
        )
        .write_body(
            "update_contract_party",
            patch.clone(),
            "/api/v1/contracts/contracts/parties/{party_id}",
            update,
            State::On,
            parties::update,
        )
        .write(
            "delete_contract_party",
            remove.clone(),
            "/api/v1/contracts/contracts/parties/{party_id}",
            delete,
            State::On,
            parties::delete,
        )
        .write_body(
            "create_contract_milestone",
            post,
            "/api/v1/contracts/contracts/{contract_id}/milestones",
            create,
            State::On,
            payment::create_contract_milestone,
        )
        .write_body(
            "update_contract_milestone",
            patch,
            "/api/v1/contracts/contracts/milestones/{milestone_id}",
            update,
            State::On,
            payment::update_contract_milestone,
        )
        .write_body(
            "link_contract_milestone_activity",
            Method::PUT,
            "/api/v1/contracts/contracts/milestones/{milestone_id}/activity",
            update,
            State::On,
            payment::link_contract_milestone_activity,
        )
}

/// The writes that settle a contract: its claims, retention, final account and securities.
fn claim_lines_by_hand(module: Module) -> Module {
    let may = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the contract",
    };
    let line = "/api/v1/contracts/progress-claim-lines/{line_id}";
    module
        .write_body(
            "create_claim_line",
            Method::POST,
            "/api/v1/contracts/progress-claim-lines/",
            may("contracts.update"),
            State::On,
            lines::create,
        )
        .write_body("update_claim_line", Method::PATCH, line, may("contracts.update"), State::On, lines::update)
        .write("delete_claim_line", Method::DELETE, line, may("contracts.delete"), State::On, lines::delete)
        .write(
            "recalculate_claim_retention",
            Method::POST,
            "/api/v1/contracts/progress-claims/{claim_id}/retention/recalculate",
            may("contracts.update"),
            State::On,
            lines::recalculate,
        )
}

fn settling(module: Module) -> Module {
    let may = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the contract",
    };
    let approving = may("contracts.approve_claim");
    let paying = may("contracts.mark_paid");
    let module = module
        .write("approve_claim", Method::POST, APPROVE, approving, State::On, transitions::approve)
        .write("reject_claim", Method::POST, REJECT, approving, State::On, transitions::reject)
        .write("mark_claim_paid", Method::POST, PAID, paying, State::On, transitions::mark_paid)
        .write_body(
            "certify_claim",
            Method::POST,
            CERTIFY,
            may("contracts.certify_claim"),
            State::On,
            transitions::certify,
        )
        .write_body(
            "update_claim_line_quantities",
            Method::PATCH,
            QUANTITIES,
            may("contracts.update"),
            State::On,
            quantities::update,
        )
        .write_body(
            "set_claim_valuation_note",
            Method::PUT,
            "/api/v1/contracts/progress-claims/{claim_id}/valuation-note",
            may("contracts.update"),
            State::On,
            note::set,
        );
    module
        .write_body(
            "create_progress_claim",
            Method::POST,
            "/api/v1/contracts/progress-claims/",
            may("contracts.submit_claim"),
            State::On,
            settle::create_progress_claim,
        )
        .write(
            "delete_progress_claim",
            Method::DELETE,
            "/api/v1/contracts/progress-claims/{claim_id}",
            may("contracts.delete"),
            State::On,
            settle::delete_progress_claim,
        )
        .write_body(
            "update_progress_claim",
            Method::PATCH,
            "/api/v1/contracts/progress-claims/{claim_id}",
            may("contracts.update"),
            State::On,
            settle::update_progress_claim,
        )
        .write_body(
            "create_retention_schedule",
            Method::POST,
            "/api/v1/contracts/retention-schedules/",
            may("contracts.create"),
            State::On,
            settle::create_retention_schedule,
        )
        .write_body(
            "update_retention_schedule",
            Method::PATCH,
            "/api/v1/contracts/retention-schedules/{schedule_id}",
            may("contracts.update"),
            State::On,
            settle::update_retention_schedule,
        )
        .write(
            "delete_retention_schedule",
            Method::DELETE,
            "/api/v1/contracts/retention-schedules/{schedule_id}",
            may("contracts.delete"),
            State::On,
            settle::delete_retention_schedule,
        )
        .write_body(
            "update_final_account",
            Method::PATCH,
            "/api/v1/contracts/final-accounts/{account_id}",
            may("contracts.update"),
            State::On,
            settle::update_final_account,
        )
        .write(
            "delete_final_account",
            Method::DELETE,
            "/api/v1/contracts/final-accounts/{account_id}",
            may("contracts.delete"),
            State::On,
            settle::delete_final_account,
        )
        .write_body(
            "decide_eot_claim",
            Method::POST,
            "/api/v1/contracts/contracts/eot-claims/{eot_id}/decide",
            may("contracts.decide_eot"),
            State::On,
            settle::decide_eot_claim,
        )
        .write_body(
            "create_contract_security",
            Method::POST,
            "/api/v1/contracts/contracts/{contract_id}/securities",
            may("contracts.create"),
            State::On,
            settle::create_contract_security,
        )
        .write_body(
            "attach_lien_waiver",
            Method::POST,
            "/api/v1/contracts/progress-claims/{claim_id}/lien-waivers",
            may("contracts.update"),
            State::On,
            settle::attach_lien_waiver,
        )
}

/// Python writes the offset before the limit here.
#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 200)
}

/// A free text of the query that narrows a list.
fn filter<'a>(ctx: &'a Ctx, name: &str) -> Result<Option<&'a str>, Stop> {
    ask::text(ctx, name, 0, 10_000)
}

/// The project of a contract has to be open to the user.
async fn may_open(ctx: &Ctx, user: &Principal, contract: &str) -> Result<(), Stop> {
    let project: Option<Id> = sqlx::query_scalar("SELECT project_id FROM oe_contracts_contract WHERE id = $1")
        .bind(contract)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    projects::check(&ctx.pool, &project.ok_or(MISSING)?.0, user, Rule::Shared).await
}

async fn found<T>(ctx: &Ctx, sql: &'static str, id: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let row: Option<T> = sqlx::query_as(sql).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    row.ok_or(MISSING)
}

async fn all<T>(ctx: &Ctx, sql: &'static str, id: &str) -> Result<Vec<T>, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    sqlx::query_as(sql).bind(id).fetch_all(&ctx.pool).await.map_err(failed)
}

/// One record that hangs on a contract.
async fn one<T>(ctx: Ctx, user: Principal, name: &'static str, sql: &'static str, contract: fn(&T) -> &Id) -> Outcome
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Sync + Unpin + 'static,
{
    let row: T = found(&ctx, sql, ctx.id(name)?).await?;
    may_open(&ctx, &user, &contract(&row).0).await?;
    Reply::json(&row)
}

/// The rows of one contract, narrowed by one column when the query asks for it.
async fn narrowed<T>(ctx: &Ctx, sql: &str, column: &str, value: Option<&str>) -> Result<Vec<T>, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let mut query = QueryBuilder::<Postgres>::new(sql);
    query.push_bind(ctx.id("contract_id")?);
    if let Some(value) = value {
        query.push(column).push_bind(value);
    }
    query.push(" ORDER BY t.created_at DESC");
    query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)
}

/// Stored rows may still name a release event by an older word, or spell it with blanks and capitals.
/// Python trims, lowers and renames it; beyond ASCII it is left to Python.
fn release_event(contract: &mut Contract) -> Result<(), Stop> {
    canonical_event(&mut contract.retention_release_event)
}

fn canonical_event(stored: &mut String) -> Result<(), Stop> {
    if !stored.is_ascii() || stored.bytes().any(|b| (0x1c..=0x1f).contains(&b)) {
        return Err(Stop::Forward("a release event in another spelling"));
    }
    *stored = stored.trim_matches(|c: char| c.is_ascii_whitespace() || c == '\x0b').to_ascii_lowercase();
    let canonical = match stored.as_str() {
        "practical_completion" | "handover" | "taking_over" | "completion" => "substantial_completion",
        "final_account" | "punch_list_complete" => "final_completion",
        "performance_certificate" | "defects_liability_end" => "defects_period_end",
        _ => return Ok(()),
    };
    canonical.clone_into(stored);
    Ok(())
}

const CONTRACTS: &str = rows!(contract_columns!(), "oe_contracts_contract", "t.project_id = ");
const CONTRACT: &str = rows!(contract_columns!(), "oe_contracts_contract", "t.id = $1");

async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let page = page(&ctx)?;
    let project = ctx.project()?;
    let filters = [
        (" AND t.status = ", filter(&ctx, "status")?),
        (" AND t.counterparty_type = ", filter(&ctx, "counterparty_type")?),
        (" AND t.contract_type = ", filter(&ctx, "contract_type")?),
    ];
    let mut counted =
        QueryBuilder::<Postgres>::new("SELECT count(*) FROM oe_contracts_contract t WHERE t.project_id = ");
    let mut query = QueryBuilder::<Postgres>::new(CONTRACTS);
    for builder in [&mut counted, &mut query] {
        builder.push_bind(project);
        for (test, value) in filters {
            if let Some(value) = value {
                builder.push(test).push_bind(value);
            }
        }
    }
    query.push(" ORDER BY t.created_at DESC LIMIT ").push_bind(page.limit);
    query.push(" OFFSET ").push_bind(page.offset);
    let total: i64 = counted.build_query_scalar().fetch_one(&ctx.pool).await.map_err(failed)?;
    let mut items: Vec<Contract> = query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    items.iter_mut().try_for_each(release_event)?;
    Reply::json(&Listed { items, total, offset: page.offset, limit: page.limit })
}

async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let mut contract: Contract = found(&ctx, CONTRACT, ctx.id("contract_id")?).await?;
    may_open(&ctx, &user, ctx.id("contract_id")?).await?;
    release_event(&mut contract)?;
    Reply::json(&contract)
}

async fn types(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<TypeConfiguration> = sqlx::query_as(TYPES).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn lines(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    Reply::json(&all::<Line>(&ctx, LINES, id).await?)
}

/// A name Python takes when it is not empty.
fn given(text: Option<&String>) -> Option<String> {
    text.filter(|text| !text.is_empty()).cloned()
}

/// Company, then the person, then the registered name.
fn contact_name(found: &Directory) -> Option<String> {
    given(found.company_name.as_ref()).or_else(|| {
        let first = found.first_name.as_deref().unwrap_or_default();
        let last = found.last_name.as_deref().unwrap_or_default();
        let person = oe_core::text::py_strip(&format!("{first} {last}")).to_owned();
        Some(person).filter(|person| !person.is_empty()).or_else(|| given(found.legal_name.as_ref()))
    })
}

fn subcontractor_name(found: &Directory) -> Option<String> {
    given(found.trade_name.as_ref()).or_else(|| given(found.registered_name.as_ref()))
}

fn resolve(mut party: Party) -> Party {
    let found = &party.directory;
    party.resolved_name = contact_name(found)
        .or_else(|| subcontractor_name(found))
        .or_else(|| given(found.full_name.as_ref()).or_else(|| given(found.email.as_ref())));
    party
}

const PARTIES: &str = parties!("t.contract_id = $1 ORDER BY t.is_primary DESC, t.party_role");
const PARTY: &str = parties!("t.id = $1");

async fn party_list(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    let rows: Vec<Party> = all(&ctx, PARTIES, id).await?;
    Reply::json(&rows.into_iter().map(resolve).collect::<Vec<_>>())
}

async fn party(ctx: Ctx, user: Principal) -> Outcome {
    let row: Party = found(&ctx, PARTY, ctx.id("party_id")?).await?;
    may_open(&ctx, &user, &row.contract_id.0).await?;
    Reply::json(&resolve(row))
}

#[derive(sqlx::FromRow)]
struct Counterparty {
    counterparty_type: String,
    counterparty_id: Option<Id>,
    #[sqlx(flatten)]
    directory: Directory,
}

impl Counterparty {
    /// The name in the directory its type points to, else in the other one.
    fn name(&self) -> Option<String> {
        let (contact, subcontractor) = (contact_name(&self.directory), subcontractor_name(&self.directory));
        if self.counterparty_type == "subcontractor" { subcontractor.or(contact) } else { contact.or(subcontractor) }
    }
}

const COUNTERPARTY: &str = "\
    SELECT t.counterparty_type, t.counterparty_id, c.company_name, c.first_name, c.last_name, c.legal_name, \
           s.trade_name, s.legal_name AS registered_name, NULL::text AS full_name, NULL::text AS email \
      FROM oe_contracts_contract t \
      LEFT JOIN oe_contacts_contact c ON c.id = t.counterparty_id \
      LEFT JOIN oe_subcontractors_subcontractor s ON s.id = t.counterparty_id \
     WHERE t.id = $1";

#[derive(Serialize)]
struct Overview<'a> {
    contract_id: &'a str,
    counterparty_type: String,
    counterparty_id: Option<Id>,
    resolved_name: Option<String>,
}

async fn counterparty(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    let row: Counterparty = found(&ctx, COUNTERPARTY, id).await?;
    let resolved_name = row.name();
    let Counterparty { counterparty_type, counterparty_id, .. } = row;
    Reply::json(&Overview { contract_id: id, counterparty_type, counterparty_id, resolved_name })
}

const DOCUMENTS: &str = rows!(
    "t.id, t.contract_id, t.document_id, t.doc_role, t.title, t.version, t.metadata::text AS metadata",
    "oe_contracts_document",
    "t.contract_id = "
);

async fn documents(ctx: Ctx, user: Principal) -> Outcome {
    let role = filter(&ctx, "doc_role")?;
    may_open(&ctx, &user, ctx.id("contract_id")?).await?;
    Reply::json(&narrowed::<Document>(&ctx, DOCUMENTS, " AND t.doc_role = ", role).await?)
}

const SECURITIES: &str = rows!(
    "t.id, t.contract_id, t.security_type, t.reference, t.provider_name, t.amount, t.currency, \
     t.percent_of_contract, t.valid_from, t.valid_to, t.status, t.document_id, t.notes, t.guarantee_id, \
     t.metadata::text AS metadata",
    "oe_contracts_security",
    "t.contract_id = "
);

async fn securities(ctx: Ctx, user: Principal) -> Outcome {
    let (status, kind) = (filter(&ctx, "status")?, filter(&ctx, "security_type")?);
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    let mut query = QueryBuilder::<Postgres>::new(SECURITIES);
    query.push_bind(id);
    for (column, value) in [(" AND t.status = ", status), (" AND t.security_type = ", kind)] {
        if let Some(value) = value {
            query.push(column).push_bind(value);
        }
    }
    query.push(" ORDER BY t.created_at DESC");
    let rows: Vec<Security> = query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

const EXTENSIONS: &str = rows!(
    "t.id, t.contract_id, t.eot_number, t.cause_category, t.description, t.days_claimed, t.days_granted, \
     t.claim_date, t.decision_date, t.status, t.revised_completion_date, t.linked_delay_event_id, \
     t.metadata::text AS metadata",
    "oe_contracts_eot_claim",
    "t.contract_id = "
);

async fn extensions(ctx: Ctx, user: Principal) -> Outcome {
    let status = filter(&ctx, "status")?;
    may_open(&ctx, &user, ctx.id("contract_id")?).await?;
    Reply::json(&narrowed::<Extension>(&ctx, EXTENSIONS, " AND t.status = ", status).await?)
}

const MILESTONES: &str =
    rows!(milestone_columns!(), "oe_contracts_milestone", "t.contract_id = $1 ORDER BY t.planned_date, t.code");
pub(crate) const MILESTONE: &str = rows!(milestone_columns!(), "oe_contracts_milestone", "t.id = $1");

async fn milestones(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    Reply::json(&all::<Milestone>(&ctx, MILESTONES, id).await?)
}

async fn milestone(ctx: Ctx, user: Principal) -> Outcome {
    let row: Milestone = found(&ctx, MILESTONE, ctx.id("milestone_id")?).await?;
    may_open(&ctx, &user, &row.contract_id.0).await?;
    Reply::json(&row)
}

const CLAIMS: &str = rows!(claim_columns!(), "oe_contracts_progress_claim", "t.contract_id = ");
pub(crate) const CLAIM: &str = rows!(claim_columns!(), "oe_contracts_progress_claim", "t.id = $1");

async fn claims(ctx: Ctx, user: Principal) -> Outcome {
    let page = page(&ctx)?;
    let contract = ask::required(ask::id(&ctx, "contract_id")?)?;
    let status = filter(&ctx, "status")?;
    may_open(&ctx, &user, contract).await?;
    let mut counted =
        QueryBuilder::<Postgres>::new("SELECT count(*) FROM oe_contracts_progress_claim t WHERE t.contract_id = ");
    let mut query = QueryBuilder::<Postgres>::new(CLAIMS);
    for builder in [&mut counted, &mut query] {
        builder.push_bind(contract);
        if let Some(status) = status {
            builder.push(" AND t.status = ").push_bind(status);
        }
    }
    query.push(" ORDER BY t.created_at DESC LIMIT ").push_bind(page.limit);
    query.push(" OFFSET ").push_bind(page.offset);
    let total: i64 = counted.build_query_scalar().fetch_one(&ctx.pool).await.map_err(failed)?;
    let items: Vec<Claim> = query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Listed { items, total, offset: page.offset, limit: page.limit })
}

async fn claim(ctx: Ctx, user: Principal) -> Outcome {
    let row: Claim = found(&ctx, CLAIM, ctx.id("claim_id")?).await?;
    may_open(&ctx, &user, &row.contract_id.0).await?;
    Reply::json(&row)
}

/// The claim of the path, once its contract is open to the user, and that contract.
async fn claimed<'a>(ctx: &'a Ctx, user: &Principal) -> Result<(&'a str, Id), Stop> {
    let id = ctx.id("claim_id")?;
    let contract: Option<Id> = sqlx::query_scalar("SELECT contract_id FROM oe_contracts_progress_claim WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let contract = contract.ok_or(MISSING)?;
    may_open(ctx, user, &contract.0).await?;
    Ok((id, contract))
}

async fn claim_lines(ctx: Ctx, user: Principal) -> Outcome {
    let (id, _) = claimed(&ctx, &user).await?;
    let rows: Vec<ClaimLine> = all(&ctx, CLAIM_LINES, id).await?;
    ctx.state.runs_as_shipped("commercial_control")?;
    if rows.iter().any(ClaimLine::has_finding) {
        return Err(Stop::Forward("a valuation finding, which Python words"));
    }
    Reply::json(&rows)
}
