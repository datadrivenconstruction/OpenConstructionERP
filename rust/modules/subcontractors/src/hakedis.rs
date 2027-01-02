//! The payment certificate of a pay application: what `hakedis_source` tells the engine the contracts
//! module keeps, and the routes that show the certificate and take what a person enters.

use std::collections::HashMap;

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Refusal, Reply, State, Stop,
    Written, ask, body,
    num::Num,
    stored::{Record, Stored, failed},
    text::py_strip,
};
use oe_mod_contracts::hakedis::{
    calc::{Party, WorkLine},
    document::{
        self, Entered, Kit, Prior, Source, TaxEntry, address_line, own_company, save_line, save_options, save_taxes,
        view,
    },
    layout::{Choice, has_layout, languages},
};
use serde_json::{Map, Value};
use sqlx::{FromRow, PgConnection};
use time::{Date, OffsetDateTime};

use crate::of_payment;

const PATH: &str = "/api/v1/subcontractors/payment-applications/{payment_id}/hakedis";
const LINE: &str = "/api/v1/subcontractors/payment-applications/{payment_id}/hakedis/lines/{line_key}";
const TAXES: &str = "/api/v1/subcontractors/payment-applications/{payment_id}/hakedis/taxes";
const OPTIONS: &str = "/api/v1/subcontractors/payment-applications/{payment_id}/hakedis/options";

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the subcontract",
    };
    let update = || of("subcontractors.update");
    module
        .get("get_payment_hakedis", PATH, of("subcontractors.read"), State::On, shown)
        .reading(asked)
        .write_body("put_payment_hakedis_line", Method::PUT, LINE, update(), State::On, put_line)
        .reading(asked)
        .write_body("put_payment_hakedis_options", Method::PUT, OPTIONS, update(), State::On, put_options)
        .reading(asked)
        .write_body("put_payment_hakedis_taxes", Method::PUT, TAXES, update(), State::On, put_taxes)
        .reading(asked)
}

fn asked(ctx: &Ctx) -> Result<(), Stop> {
    locale(ctx).map(drop)
}

/// The languages of the document: one, or both side by side.
fn locale(ctx: &Ctx) -> Result<&str, Stop> {
    Ok(ask::one_of(ctx, "locale", &["tr", "en", "tr-en"])?.unwrap_or("tr"))
}

#[derive(FromRow)]
struct Application {
    id: String,
    number: String,
    status: String,
    currency: String,
    period_start: Option<Date>,
    period_end: Option<Date>,
    stamp: OffsetDateTime,
    submitted: Option<Date>,
    gross: Num,
    approved: Option<Num>,
    retention: Num,
    approved_retention: Option<Num>,
}

impl Application {
    /// Finance has approved it, so its approved amounts count.
    fn settled(&self) -> bool {
        matches!(self.status.as_str(), "finance_approved" | "paid")
    }

    fn gross(&self) -> Num {
        bare(self.approved.filter(|_| self.settled()).unwrap_or(self.gross))
    }

    /// Its place among the applications of the subcontract.
    fn order(&self) -> (Date, OffsetDateTime, &str, &str) {
        (self.period_end.unwrap_or(Date::MAX), self.stamp, &self.number, &self.id)
    }
}

#[derive(FromRow)]
struct Agreement {
    project: String,
    title: String,
    currency: String,
    total: Num,
    retention: Num,
    start: Option<Date>,
    end: Option<Date>,
    metadata: Stored<Record>,
    contract_terms: Option<String>,
    project_name: String,
    project_currency: String,
    country: Option<String>,
    subdivision: Option<String>,
    firm: String,
    trade_name: Option<String>,
    tax_id: Option<String>,
    address: Option<String>,
}

#[derive(FromRow)]
struct Package {
    id: String,
    name: String,
    planned: Num,
}

#[derive(FromRow)]
struct Billed {
    application: String,
    package: String,
    claimed: Num,
    approved: Num,
}

const APPLICATIONS: &str = "\
    SELECT id, application_number AS number, status, currency, period_start, period_end, \
           COALESCE(submitted_at, created_at) AS stamp, (submitted_at AT TIME ZONE 'UTC')::date AS submitted, \
           gross_amount::text AS gross, approved_gross_amount::text AS approved, \
           retention_amount::text AS retention, approved_retention_amount::text AS approved_retention \
      FROM oe_subcontractors_payment_application \
     WHERE agreement_id = $1 AND (status <> 'rejected' OR id = $2)";

const AGREEMENT: &str = "\
    SELECT a.project_id AS project, a.title, a.currency, a.total_value::text AS total, \
           a.retention_percent::text AS retention, a.start_date AS start, a.end_date AS \"end\", \
           COALESCE(NULLIF(a.metadata::text, 'null'), '{}') AS metadata, c.terms::text AS contract_terms, \
           p.name AS project_name, p.currency AS project_currency, p.country_code AS country, \
           p.subdivision_code AS subdivision, s.legal_name AS firm, s.trade_name, s.tax_id, \
           s.address::text AS address \
      FROM oe_subcontractors_agreement a \
      JOIN oe_projects_project p ON p.id = a.project_id \
      JOIN oe_subcontractors_subcontractor s ON s.id = a.subcontractor_id \
      LEFT JOIN oe_contracts_contract c ON c.id = a.contract_id \
     WHERE a.id = $1";

const PACKAGES: &str = "\
    SELECT id, name, planned_value::text AS planned \
      FROM oe_subcontractors_work_package WHERE agreement_id = $1 ORDER BY created_at, id";

const BILLED: &str = "\
    SELECT l.payment_application_id AS application, l.work_package_id AS package, \
           l.claimed_amount::text AS claimed, l.approved_amount::text AS approved \
      FROM oe_subcontractors_payment_application_line l \
      JOIN oe_subcontractors_payment_application a ON a.id = l.payment_application_id \
     WHERE a.agreement_id = $1";

/// `Decimal(str(value or 0))`: a zero has no decimals.
fn bare(value: Num) -> Num {
    if value.is_zero() { Num::ZERO } else { value }
}

/// What an application asks for beyond its lines.
fn outside(gross: Num, billed: Num) -> Result<Num, Stop> {
    let rest = gross.minus(billed)?;
    Ok(if rest.is_negative() { Num::ZERO } else { rest })
}

/// The certificate configuration of the subcontract, else that of the contract it is linked to.
fn terms(agreement: &Agreement) -> Result<Map<String, Value>, Stop> {
    let mut own = agreement.metadata.0.get("hakedis").filter(|own| own.is_object()).cloned();
    if let (None, Some(linked)) = (&own, &agreement.contract_terms) {
        let linked: Value = serde_json::from_str(linked).map_err(|_| Stop::Forward("unread contract terms"))?;
        own = linked.get("hakedis").filter(|own| own.is_object()).cloned();
    }
    Ok(own.map(|own| ("hakedis".to_owned(), own)).into_iter().collect())
}

/// A pay application as the certificate reads it: a lump-sum list with a row for each work package, and
/// one for what the applications ask for beyond their lines.
#[allow(clippy::too_many_lines)]
async fn source(
    ctx: &Ctx,
    kit: &Kit,
    db: &mut PgConnection,
    payment: &str,
    agreement: &str,
    language: &str,
) -> Result<Source, Stop> {
    let id = agreement;
    let agreement: Agreement = sqlx::query_as(AGREEMENT)
        .bind(id)
        .fetch_optional(&mut *db)
        .await
        .map_err(failed)?
        .ok_or(Stop::Forward("a subcontract that is no longer there"))?;
    let country = py_strip(agreement.country.as_deref().unwrap_or_default()).to_uppercase();
    let terms = terms(&agreement)?;
    if !has_layout(&kit.table, &country, &terms) {
        return Err(document::not_available());
    }

    let mut all: Vec<Application> =
        sqlx::query_as(APPLICATIONS).bind(id).bind(payment).fetch_all(&mut *db).await.map_err(failed)?;
    all.sort_by(|a, b| a.order().cmp(&b.order()));
    let position = all.iter().position(|application| application.id == payment);
    let position = position.ok_or(Stop::Forward("a pay application that is no longer there"))?;
    let (earlier, now) = (&all[..position], &all[position]);

    let billed: Vec<Billed> = sqlx::query_as(BILLED).bind(id).fetch_all(&mut *db).await.map_err(failed)?;
    let (mut previous, mut period) = (HashMap::new(), HashMap::new());
    let mut previous_outside = Num::ZERO;
    let mut period_outside = Num::ZERO;
    for application in &all[..=position] {
        let mut sum = Num::ZERO;
        let (packages, rest) = if application.id == now.id {
            (&mut period, &mut period_outside)
        } else {
            (&mut previous, &mut previous_outside)
        };
        for line in billed.iter().filter(|line| line.application == application.id) {
            let value = bare(if application.settled() { line.approved } else { line.claimed });
            sum = sum.plus(value)?;
            let package = packages.entry(line.package.as_str()).or_insert(Num::ZERO);
            *package = package.plus(value)?;
        }
        *rest = rest.plus(outside(application.gross(), sum)?)?;
    }

    let packages: Vec<Package> = sqlx::query_as(PACKAGES).bind(id).fetch_all(&mut *db).await.map_err(failed)?;
    let mut planned_total = Num::ZERO;
    for package in &packages {
        planned_total = planned_total.plus(bare(package.planned))?;
    }
    let share = |part: Num, whole: Num| -> Result<Option<Num>, Stop> {
        if whole.is_positive() { Ok(Some(part.over(whole)?.times(Num::HUNDRED)?)) } else { Ok(None) }
    };
    let mut lines = Vec::with_capacity(packages.len() + 1);
    for (package, at) in packages.into_iter().zip(1..) {
        let of = |sums: &HashMap<&str, Num>| sums.get(package.id.as_str()).copied().unwrap_or(Num::ZERO);
        let (planned, before, billed) = (bare(package.planned), of(&previous), of(&period));
        let at: i32 = at;
        lines.push(WorkLine {
            code: at.to_string(),
            contract_amount: Some(planned),
            weight_pct: share(planned, planned_total)?,
            previous_pct: share(before, planned)?,
            period_pct: share(billed, planned)?,
            stated_previous_amount: Some(before),
            stated_period_amount: Some(billed),
            description: package.name,
            ..WorkLine::default()
        });
    }
    if previous_outside.is_positive() || period_outside.is_positive() {
        let texts = ctx.texts_in("modules/contracts/messages", language)?;
        lines.push(WorkLine {
            description: texts.say("aia.g703.billed_not_on_a_schedule_line", &[])?,
            stated_previous_amount: Some(previous_outside),
            stated_period_amount: Some(period_outside),
            ..WorkLine::default()
        });
    }

    let first = |texts: [&str; 3]| texts.into_iter().find(|text| !text.is_empty()).unwrap_or_default().to_owned();
    let address = match &agreement.address {
        Some(stored) => serde_json::from_str(stored).map_err(|_| Stop::Forward("an address that is no JSON"))?,
        None => Value::Null,
    };
    let contract_number = match agreement.metadata.0.get("agreement_number") {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(number)) => number.clone(),
        Some(_) => return Err(Stop::Forward("a subcontract number that is no text")),
    };
    let retention = if now.settled() { now.approved_retention.unwrap_or(Num::ZERO) } else { now.retention };
    Ok(Source {
        kind: "sub_payment_application",
        id: now.id.clone(),
        reference: now.number.clone(),
        status: now.status.clone(),
        editable: matches!(now.status.as_str(), "submitted" | "foreman_approved"),
        country,
        subdivision: agreement.subdivision.filter(|place| !place.is_empty()),
        currency: first([&now.currency, &agreement.currency, &agreement.project_currency]),
        flavour: "lump_sum".to_owned(),
        position: i64::try_from(position + 1)
            .map_err(|_| Stop::Forward("more pay applications than a number holds"))?,
        period_start: now.period_start,
        period_end: now.period_end,
        tax_date: now.period_end.or(now.submitted),
        project_name: agreement.project_name,
        contract_number,
        contract_title: agreement.title,
        employer: own_company(ctx)?,
        contractor: Party {
            name: first([&agreement.firm, agreement.trade_name.as_deref().unwrap_or_default(), ""]),
            tax_number: agreement.tax_id.unwrap_or_default(),
            tax_office: String::new(),
            address: address_line(&address)?,
        },
        lines,
        retention_percent: Some(bare(agreement.retention)),
        terms,
        // We pay the subcontractor, so we are the one who withholds.
        direction: "withheld_by_us",
        prior: earlier
            .iter()
            .map(|prior| Prior { id: prior.id.clone(), reference: prior.number.clone(), settled: prior.settled() })
            .collect(),
        contract_value: Some(agreement.total).filter(|total| total.is_positive()),
        contract_start: agreement.start,
        contract_end: agreement.end,
        stored_retention: Some(bare(retention)),
        project: agreement.project,
    })
}

/// The pay application of the path and its subcontract, after the check of the project.
async fn payment(ctx: &Ctx, user: &Principal) -> Result<(String, String), Stop> {
    let payment = ctx.id("payment_id")?;
    match of_payment(ctx, user, payment).await? {
        Some(agreement) => Ok((payment.to_owned(), agreement)),
        None => Err(Refusal::new(StatusCode::NOT_FOUND, "Payment application not found").into()),
    }
}

async fn shown(ctx: Ctx, user: Principal) -> Outcome {
    let (payment, agreement) = payment(&ctx, &user).await?;
    let (locale, kit) = (locale(&ctx)?, Kit::of(&ctx)?);
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let source = source(&ctx, &kit, &mut db, &payment, &agreement, languages(locale)[0]).await?;
    Reply::json(&view(&ctx, &kit, &mut db, &source, locale).await?)
}

/// Answer a write with the certificate as it is now.
async fn answer(ctx: &Ctx, kit: &Kit, mut change: Change, source: &Source) -> Result<Written, Stop> {
    let now = view(ctx, kit, change.db(), source, locale(ctx)?).await?;
    let history = History::Silent("Python logs nothing for an entry on a certificate");
    Ok(change.done(Reply::json(&now)?, history, Events::Silent("and publishes no event")))
}

/// An amount of at most 18 digits with at most 4 decimals. A finer one is refused, not rounded.
fn exact(sent: &Value) -> Option<Num> {
    let limit = Num::new(10u128.pow(14), 0);
    let fits = |amount: &Num| amount.places() <= 4 && amount.abs().compare(limit).is_ok_and(|order| order.is_lt());
    body::amount(sent).filter(fits)
}

struct NewLine(Entered);

impl Input for NewLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let rate = |pct: &Num| !pct.is_negative() && pct.compare(Num::HUNDRED).is_ok_and(|order| order.is_le());
        Ok(Self(Entered {
            state: fields.get("state", body::one_of(&["value", "not_applicable", "unset"]))?.required()?,
            amount: fields.get("amount", exact)?.optional(),
            pct: fields.get("pct", |sent| body::decimal(9, 4)(sent).filter(rate))?.optional(),
            note: fields.get("note", body::stripped(0, 2000))?.or(String::new())?,
        }))
    }
}

async fn put_line(ctx: Ctx, user: Principal, new: NewLine, mut change: Change) -> Result<Written, Stop> {
    let (payment, agreement) = payment(&ctx, &user).await?;
    let kit = Kit::of(&ctx)?;
    let source = source(&ctx, &kit, change.db(), &payment, &agreement, languages(locale(&ctx)?)[0]).await?;
    save_line(&kit, change.db(), &source, ctx.word("line_key")?, &new.0, &user.id).await?;
    answer(&ctx, &kit, change, &source).await
}

struct NewOptions(bool);

impl Input for NewOptions {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("is_final", body::flag)?.required()?))
    }
}

async fn put_options(ctx: Ctx, user: Principal, new: NewOptions, mut change: Change) -> Result<Written, Stop> {
    let (payment, agreement) = payment(&ctx, &user).await?;
    let kit = Kit::of(&ctx)?;
    let source = source(&ctx, &kit, change.db(), &payment, &agreement, languages(locale(&ctx)?)[0]).await?;
    save_options(&kit, change.db(), &source, new.0, &user.id).await?;
    answer(&ctx, &kit, change, &source).await
}

struct NewTaxes(TaxEntry);

/// `HakedisTaxChoice`
fn choice(sent: &Value) -> Option<Choice> {
    let fields = Fields::of(sent)?;
    let read = || -> Result<Choice, Stop> {
        Ok(Choice {
            state: fields.get("state", body::one_of(&["selected", "not_applicable", "unset"]))?.required()?,
            code: fields.get("code", body::stripped(0, 64))?.or(String::new())?,
            reason: fields.get("reason", body::stripped(0, 500))?.or(String::new())?,
        })
    };
    read().ok()
}

impl Input for NewTaxes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let value = |sent: &Value| exact(sent).filter(|amount| !amount.is_negative());
        Ok(Self(TaxEntry {
            choices: [
                fields.get("vat_withholding", choice)?.optional(),
                fields.get("income_withholding", choice)?.optional(),
                fields.get("stamp_duty", choice)?.optional(),
            ],
            designated: fields.get("buyer_is_designated", body::flag)?.sent(),
            work_value: fields.get("work_value_incl_vat", value)?.sent(),
            work_note: fields.get("work_value_note", body::stripped(0, 500))?.sent(),
        }))
    }
}

async fn put_taxes(ctx: Ctx, user: Principal, new: NewTaxes, mut change: Change) -> Result<Written, Stop> {
    let (payment, agreement) = payment(&ctx, &user).await?;
    let kit = Kit::of(&ctx)?;
    let source = source(&ctx, &kit, change.db(), &payment, &agreement, languages(locale(&ctx)?)[0]).await?;
    save_taxes(&kit, change.db(), &source, &new.0).await?;
    answer(&ctx, &kit, change, &source).await
}
