//! Tax withholding: the schemes, the standing of each party, what was deducted and who accounts for the VAT.

mod rules;

use std::str::FromStr;

use http::Method;

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use rust_decimal::Decimal;
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, Postgres, QueryBuilder, postgres::PgRow};
use time::{Date, Duration, OffsetDateTime};

const PERMISSION: Option<&str> = Some("tax_withholding.read");
const REGIMES: &str = "/api/v1/tax-withholding/regimes/";
const REGIME: &str = "/api/v1/tax-withholding/regimes/{regime_id}";
const PARTIES: &str = "/api/v1/tax-withholding/party-status/";
const PARTY: &str = "/api/v1/tax-withholding/party-status/{status_id}";

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: PERMISSION, rule: Rule::Shared };
    let by_row = Access::NoProject { permission: PERMISSION, reason: "the handler checks the project of the row" };
    let shipped = Access::NoProject { permission: PERMISSION, reason: "schemes and rules belong to no project" };
    let parties = Access::NoProject { permission: PERMISSION, reason: "Python keeps no project on a party" };
    let manage = Access::NoProject {
        permission: Some("tax_withholding.manage"),
        reason: "schemes and standings belong to no project",
    };
    let entry =
        Access::NoProject { permission: Some("tax_withholding.write"), reason: "Python keeps no project on a party" };
    let removal = Access::NoProject {
        permission: Some("tax_withholding.manage"),
        reason: "the handler checks the project of the record",
    };
    Module::new("tax_withholding")
        .get("list_regimes", "/api/v1/tax-withholding/regimes/", shipped, State::On, regimes)
        .reading(|ctx| regimes_asked(ctx).map(drop))
        .get("read_regime", "/api/v1/tax-withholding/regimes/{regime_id}", shipped, State::On, regime)
        .get("list_party_statuses", "/api/v1/tax-withholding/party-status/", parties, State::On, statuses)
        .get("list_expiring", "/api/v1/tax-withholding/party-status/expiring", parties, State::On, expiring)
        .get("read_party_status", "/api/v1/tax-withholding/party-status/{status_id}", parties, State::On, status)
        .get("list_deductions", "/api/v1/tax-withholding/deductions/", of_project, State::On, deductions)
        .reading(|ctx| deductions_asked(ctx).map(drop))
        .get("read_deduction", "/api/v1/tax-withholding/deductions/{deduction_id}", by_row, State::On, deduction)
        .get("list_rules", "/api/v1/tax-withholding/reverse-charge/rules", shipped, State::On, shipped_rules)
        .get("list_determinations", "/api/v1/tax-withholding/reverse-charge/", of_project, State::On, determinations)
        .reading(|ctx| determinations_asked(ctx).map(drop))
        .get(
            "read_determination",
            "/api/v1/tax-withholding/reverse-charge/{determination_id}",
            by_row,
            State::On,
            determination,
        )
        .write_body("create_regime", Method::POST, REGIMES, manage, State::On, write::create_regime)
        .write_body("replace_regime", Method::PUT, REGIME, manage, State::On, write::replace_regime)
        .write("remove_regime", Method::DELETE, REGIME, manage, State::On, write::remove_regime)
        .write_body("create_party_status", Method::POST, PARTIES, entry, State::On, write::create_standing)
        .write_body("replace_party_status", Method::PUT, PARTY, entry, State::On, write::replace_standing)
        .write("remove_party_status", Method::DELETE, PARTY, manage, State::On, write::remove_standing)
        .write(
            "remove_deduction",
            Method::DELETE,
            "/api/v1/tax-withholding/deductions/{deduction_id}",
            removal,
            State::On,
            write::remove_deduction,
        )
        .write(
            "remove_determination",
            Method::DELETE,
            "/api/v1/tax-withholding/reverse-charge/{determination_id}",
            removal,
            State::On,
            write::remove_determination,
        )
}

fn missing() -> Stop {
    Stop::Forward("Python says what was not found")
}

const UNSURE: Stop = Stop::Forward("a stored amount Python reads in its own way");

/// `a + b` with the decimals of the longer side.
fn add(a: Decimal, b: Decimal) -> Result<Decimal, Stop> {
    let mut sum = a.checked_add(b).ok_or(UNSURE)?;
    let scale = a.scale().max(b.scale());
    sum.rescale(scale);
    if sum.scale() != scale {
        return Err(UNSURE);
    }
    if sum.is_zero() {
        sum.set_sign_positive(true);
    }
    Ok(sum)
}

async fn all<T>(ctx: &Ctx, mut query: QueryBuilder<Postgres>) -> Result<Vec<T>, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)
}

async fn found<T>(ctx: &Ctx, sql: &'static str, id: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    sqlx::query_as(sql).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?.ok_or_else(missing)
}

/// A country code of two characters, as stored: in capitals. An empty one is Python's to refuse.
fn country(ctx: &Ctx) -> Result<Option<String>, Stop> {
    Ok(ask::text(ctx, "country_code", 2, 2)?.map(str::to_uppercase))
}

fn given<'a>(ctx: &'a Ctx, name: &str) -> Result<Option<&'a str>, Stop> {
    Ok(ask::text(ctx, name, 0, 24)?.filter(|text| !text.is_empty()))
}

macro_rules! select {
    ($columns:literal, $table:literal) => {
        concat!(
            "SELECT ",
            $columns,
            ", ",
            moment!("t.created_at"),
            " AS created, ",
            moment!("t.updated_at"),
            " AS updated FROM ",
            $table,
            " t "
        )
    };
}

macro_rules! regimes {
    () => {
        select!(
            "t.id, t.country_code, t.scheme_code, t.scheme_name, t.legal_reference, t.authority, t.currency_code, \
             t.bands::text AS bands, t.default_band_code, t.materials_excluded, t.vat_excluded, \
             t.verification_validity_months, t.threshold_amount, t.notes, t.is_active",
            "oe_tax_withholding_regime"
        )
    };
}

#[derive(Serialize)]
struct Band {
    code: String,
    label: String,
    rate_pct: Money,
    requires_verification: bool,
}

/// A stored band as `RateBand` reads it; anything it would turn or refuse is left to it.
fn band(stored: &Record) -> Result<Band, Stop> {
    let text = |name: &str| match stored.get(name) {
        None => Ok(None),
        Some(Value::String(text)) => Ok(Some(py_strip(text).to_owned())),
        Some(_) => Err(UNSURE),
    };
    let code = text("code")?.filter(|code| (1..=32).contains(&code.chars().count())).ok_or(UNSURE)?;
    let label = text("label")?.unwrap_or_default();
    let rate = match stored.get("rate_pct") {
        Some(Value::String(rate)) => rate.clone(),
        Some(Value::Number(rate)) if rate.is_i64() => rate.to_string(),
        _ => return Err(UNSURE),
    };
    let plain = rate.len() <= 12 && rate.bytes().all(|b| b.is_ascii_digit() || b == b'.');
    let rate = Decimal::from_str(&rate).ok().filter(|_| plain && !rate.ends_with('.') && !rate.starts_with('.'));
    let rate = rate.filter(|rate| *rate <= Decimal::ONE_HUNDRED).ok_or(UNSURE)?;
    let requires_verification = match stored.get("requires_verification") {
        None => false,
        Some(value) => value.as_bool().ok_or(UNSURE)?,
    };
    if label.chars().count() > 160 {
        return Err(UNSURE);
    }
    Ok(Band { code, label, rate_pct: Money(rate), requires_verification })
}

#[derive(FromRow)]
struct StoredRegime {
    id: Id,
    country_code: String,
    scheme_code: String,
    scheme_name: String,
    legal_reference: String,
    authority: String,
    currency_code: String,
    bands: Stored<Option<Vec<Record>>>,
    default_band_code: String,
    materials_excluded: bool,
    vat_excluded: bool,
    verification_validity_months: i32,
    threshold_amount: Option<Money>,
    notes: String,
    is_active: bool,
    created: String,
    updated: String,
}

#[derive(Serialize)]
struct Regime {
    id: Id,
    country_code: String,
    scheme_code: String,
    scheme_name: String,
    legal_reference: String,
    authority: String,
    currency_code: String,
    bands: Vec<Band>,
    default_band_code: String,
    materials_excluded: bool,
    vat_excluded: bool,
    verification_validity_months: i32,
    threshold_amount: Option<Money>,
    notes: String,
    is_active: bool,
    created_at: String,
    updated_at: String,
}

impl StoredRegime {
    fn answer(self) -> Result<Regime, Stop> {
        let bands = self.bands.0.ok_or(UNSURE)?.iter().map(band).collect::<Result<_, _>>()?;
        Ok(Regime {
            id: self.id,
            country_code: self.country_code,
            scheme_code: self.scheme_code,
            scheme_name: self.scheme_name,
            legal_reference: self.legal_reference,
            authority: self.authority,
            currency_code: self.currency_code,
            bands,
            default_band_code: self.default_band_code,
            materials_excluded: self.materials_excluded,
            vat_excluded: self.vat_excluded,
            verification_validity_months: self.verification_validity_months,
            threshold_amount: self.threshold_amount,
            notes: self.notes,
            is_active: self.is_active,
            created_at: self.created,
            updated_at: self.updated,
        })
    }
}

fn regimes_asked(ctx: &Ctx) -> Result<(Option<String>, bool), Stop> {
    Ok((country(ctx)?, ask::flag(ctx, "active_only")?.unwrap_or(false)))
}

async fn regimes(ctx: Ctx, _: Principal) -> Outcome {
    let (country, active) = regimes_asked(&ctx)?;
    let mut query = QueryBuilder::<Postgres>::new(concat!(regimes!(), "WHERE true"));
    if let Some(country) = country {
        query.push(" AND t.country_code = ").push_bind(country);
    }
    if active {
        query.push(" AND t.is_active");
    }
    query.push(" ORDER BY t.country_code, t.scheme_code");
    let rows: Vec<StoredRegime> = all(&ctx, query).await?;
    let answered: Vec<Regime> = rows.into_iter().map(StoredRegime::answer).collect::<Result<_, _>>()?;
    Reply::json(&answered)
}

async fn regime(ctx: Ctx, _: Principal) -> Outcome {
    let row: StoredRegime = found(&ctx, concat!(regimes!(), "WHERE t.id = $1"), ctx.id("regime_id")?).await?;
    Reply::json(&row.answer()?)
}

macro_rules! statuses {
    () => {
        select!(
            "t.id, t.party_id, t.party_type, t.party_name, t.regime_id, t.band_code, t.verification_reference, \
             t.verified_on::text AS verified_on, t.valid_from::text AS valid_from, t.valid_to::text AS valid_to, \
             t.valid_to AS last_day, t.evidence_document_id, t.evidence_reference, t.status, t.notes",
            "oe_tax_withholding_party"
        )
    };
}

mod write;

#[derive(Serialize, FromRow)]
struct PartyStatus {
    id: Id,
    party_id: Id,
    party_type: String,
    party_name: String,
    regime_id: Id,
    band_code: String,
    verification_reference: String,
    verified_on: Option<String>,
    valid_from: String,
    valid_to: Option<String>,
    evidence_document_id: Option<Id>,
    evidence_reference: String,
    status: String,
    notes: String,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
    #[sqlx(skip)]
    is_expired: bool,
    #[sqlx(skip)]
    days_to_expiry: Option<i64>,
    #[serde(skip)]
    last_day: Option<Date>,
}

impl PartyStatus {
    /// The calendar and the record each may say a standing is over; computed on read.
    fn seen_on(mut self, today: Date) -> Self {
        if self.status == "expired" {
            self.is_expired = true;
        } else if let Some(last) = self.last_day {
            let days = (last - today).whole_days();
            self.is_expired = days < 0;
            self.days_to_expiry = Some(days);
        }
        self
    }
}

fn today() -> Date {
    OffsetDateTime::now_utc().date()
}

async fn seen(ctx: &Ctx, query: QueryBuilder<Postgres>) -> Outcome {
    let today = today();
    let rows: Vec<PartyStatus> = all(ctx, query).await?;
    let answered: Vec<PartyStatus> = rows.into_iter().map(|row| row.seen_on(today)).collect();
    Reply::json(&answered)
}

async fn statuses(ctx: Ctx, _: Principal) -> Outcome {
    let party = ask::id(&ctx, "party_id")?;
    let scheme = ask::id(&ctx, "regime_id")?;
    let status = given(&ctx, "status")?;
    let mut query = QueryBuilder::<Postgres>::new(concat!(statuses!(), "WHERE true"));
    if let Some(party) = party {
        query.push(" AND t.party_id = ").push_bind(party.to_owned());
    }
    if let Some(scheme) = scheme {
        query.push(" AND t.regime_id = ").push_bind(scheme.to_owned());
    }
    if let Some(status) = status {
        query.push(" AND t.status = ").push_bind(status.to_owned());
    }
    query.push(" ORDER BY t.valid_from DESC, t.created_at DESC, t.id");
    seen(&ctx, query).await
}

async fn expiring(ctx: Ctx, _: Principal) -> Outcome {
    let within = ask::whole(&ctx, "within_days", 1, 730)?.unwrap_or(60);
    let from = today();
    let through = from.checked_add(Duration::days(within)).ok_or(UNSURE)?;
    let mut query = QueryBuilder::<Postgres>::new(concat!(statuses!(), "WHERE t.valid_to >= "));
    query.push_bind(from).push(" AND t.valid_to <= ").push_bind(through);
    query.push(" ORDER BY t.valid_to, t.id");
    seen(&ctx, query).await
}

async fn status(ctx: Ctx, _: Principal) -> Outcome {
    let row: PartyStatus = found(&ctx, concat!(statuses!(), "WHERE t.id = $1"), ctx.id("status_id")?).await?;
    Reply::json(&row.seen_on(today()))
}

macro_rules! deductions {
    () => {
        select!(
            "t.id, t.project_id, t.regime_id, t.party_status_id, t.party_id, t.party_name, t.payment_reference, \
             t.period_start::text AS period_start, t.period_end::text AS period_end, t.gross_amount, \
             t.qualifying_materials, t.vat_amount, t.taxable_base, t.rate_pct, t.band_code, t.tax_withheld, \
             t.currency_code, t.status, t.remitted_at::text AS remitted_at, t.return_reference, t.notes",
            "oe_tax_withholding_deduction"
        )
    };
}

#[derive(Serialize, FromRow)]
struct Deduction {
    id: Id,
    project_id: Id,
    regime_id: Id,
    party_status_id: Option<Id>,
    party_id: Option<Id>,
    party_name: String,
    payment_reference: String,
    period_start: String,
    period_end: String,
    gross_amount: Money,
    qualifying_materials: Money,
    vat_amount: Money,
    taxable_base: Money,
    rate_pct: Money,
    band_code: String,
    tax_withheld: Money,
    #[sqlx(skip)]
    net_payable: Option<Money>,
    currency_code: String,
    status: String,
    remitted_at: Option<String>,
    return_reference: String,
    notes: String,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
}

impl Deduction {
    /// Gross less tax. Python takes a zero of either side for a plain `0`.
    fn netted(mut self) -> Result<Self, Stop> {
        let or_zero = |money: Money| if money.0.is_zero() { Decimal::ZERO } else { money.0 };
        self.net_payable = Some(Money(add(or_zero(self.gross_amount), -or_zero(self.tax_withheld))?));
        Ok(self)
    }
}

struct Deductions<'a> {
    regime: Option<&'a str>,
    status: Option<&'a str>,
    from: Option<Date>,
    to: Option<Date>,
}

fn deductions_asked(ctx: &Ctx) -> Result<Deductions<'_>, Stop> {
    Ok(Deductions {
        regime: ask::id(ctx, "regime_id")?,
        status: given(ctx, "status")?,
        from: ask::day(ctx, "period_start")?,
        to: ask::day(ctx, "period_end")?,
    })
}

async fn deductions(ctx: Ctx, _: Principal) -> Outcome {
    let asked = deductions_asked(&ctx)?;
    let mut query = QueryBuilder::<Postgres>::new(concat!(deductions!(), "WHERE t.project_id = "));
    query.push_bind(ctx.project()?.to_owned());
    if let Some(regime) = asked.regime {
        query.push(" AND t.regime_id = ").push_bind(regime.to_owned());
    }
    if let Some(status) = asked.status {
        query.push(" AND t.status = ").push_bind(status.to_owned());
    }
    if let Some(from) = asked.from {
        query.push(" AND t.period_end >= ").push_bind(from);
    }
    if let Some(to) = asked.to {
        query.push(" AND t.period_start <= ").push_bind(to);
    }
    query.push(" ORDER BY t.period_end DESC, t.created_at DESC, t.id");
    let rows: Vec<Deduction> = all(&ctx, query).await?;
    let answered: Vec<Deduction> = rows.into_iter().map(Deduction::netted).collect::<Result<_, _>>()?;
    Reply::json(&answered)
}

async fn deduction(ctx: Ctx, user: Principal) -> Outcome {
    let row: Deduction = found(&ctx, concat!(deductions!(), "WHERE t.id = $1"), ctx.id("deduction_id")?).await?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row.netted()?)
}

async fn shipped_rules(ctx: Ctx, _: Principal) -> Outcome {
    let wanted = country(&ctx)?;
    let listed: Vec<&rules::Rule> =
        rules::RULES.iter().filter(|rule| wanted.as_deref().is_none_or(|code| rule.country_code == code)).collect();
    Reply::json(&listed)
}

macro_rules! determinations {
    () => {
        select!(
            "t.id, t.project_id, t.invoice_id, t.invoice_reference, t.country_code, t.rule_code, \
             t.buyer_accounts_for_vat, t.legal_reference, t.invoice_wording, t.net_amount, t.vat_amount, \
             t.currency_code, t.status, t.notes",
            "oe_tax_withholding_reverse_charge"
        )
    };
}

#[derive(Serialize, FromRow)]
struct Determination {
    id: Id,
    project_id: Id,
    invoice_id: Option<Id>,
    invoice_reference: String,
    country_code: String,
    rule_code: String,
    buyer_accounts_for_vat: bool,
    legal_reference: String,
    invoice_wording: String,
    net_amount: Money,
    vat_amount: Money,
    currency_code: String,
    status: String,
    notes: String,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
}

fn determinations_asked(ctx: &Ctx) -> Result<(Option<String>, Option<&str>), Stop> {
    Ok((country(ctx)?, given(ctx, "status")?))
}

async fn determinations(ctx: Ctx, _: Principal) -> Outcome {
    let (country, status) = determinations_asked(&ctx)?;
    let mut query = QueryBuilder::<Postgres>::new(concat!(determinations!(), "WHERE t.project_id = "));
    query.push_bind(ctx.project()?.to_owned());
    if let Some(country) = country {
        query.push(" AND t.country_code = ").push_bind(country);
    }
    if let Some(status) = status {
        query.push(" AND t.status = ").push_bind(status.to_owned());
    }
    query.push(" ORDER BY t.created_at DESC, t.id");
    let rows: Vec<Determination> = all(&ctx, query).await?;
    Reply::json(&rows)
}

async fn determination(ctx: Ctx, user: Principal) -> Outcome {
    let sql = concat!(determinations!(), "WHERE t.id = $1");
    let row: Determination = found(&ctx, sql, ctx.id("determination_id")?).await?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}
