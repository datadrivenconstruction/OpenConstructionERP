//! The account and tax mappings of a connection: saved row by row, or filled from a chart.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, State, Stop, Written,
    body::{amount, list, one_of, text},
    new_id,
    stored::failed,
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;
use time::OffsetDateTime;

use crate::{CHARTS, TaxCode, Template, codes, usable};

pub fn routes(module: Module) -> Module {
    let admin = || Access::NoProject {
        permission: Some("accounting_sync.admin"),
        reason: "a connection belongs to the installation",
    };
    module
        .write_body(
            "put_mappings",
            Method::PUT,
            "/api/v1/accounting-sync/connections/{connection_id}/mappings",
            admin(),
            State::On,
            put_mappings,
        )
        .write_body(
            "apply_template",
            Method::POST,
            "/api/v1/accounting-sync/connections/{connection_id}/mappings/template",
            admin(),
            State::On,
            apply_template,
        )
}

#[derive(Serialize, sqlx::FromRow)]
struct Account {
    category: String,
    account_code: String,
    account_name: String,
}

#[derive(Serialize, sqlx::FromRow)]
struct Tax {
    tax_code: String,
    direction: String,
    external_code: String,
    rate_pct: Option<String>,
}

#[derive(Serialize)]
struct Mappings<'a> {
    chart_template: String,
    templates: Vec<Template<'a>>,
    tax_codes: Vec<TaxCode>,
    accounts: Vec<Account>,
    taxes: Vec<Tax>,
}

struct Connection {
    id: String,
    chart: String,
    country: Option<String>,
}

impl Connection {
    async fn locked(ctx: &Ctx, change: &mut Change) -> Result<Self, Stop> {
        let id = ctx.id("connection_id")?;
        let found: Option<(String, Option<String>)> = sqlx::query_as(
            "SELECT chart_template, country_code FROM oe_acctsync_connection WHERE id = $1 FOR NO KEY UPDATE",
        )
        .bind(id)
        .fetch_optional(change.db())
        .await?;
        let Some((chart, country)) = found else {
            return Err(Refusal::new(StatusCode::NOT_FOUND, "Connection not found").into());
        };
        if country.as_deref().is_some_and(|c| !c.is_ascii()) {
            return Err(Stop::Forward("capitals of another alphabet, which Python writes"));
        }
        Ok(Self { id: id.to_owned(), chart, country })
    }

    fn wanted(&self) -> String {
        self.country.as_deref().unwrap_or_default().to_ascii_uppercase()
    }

    fn codes(&self) -> Vec<TaxCode> {
        codes(&self.wanted(), &OffsetDateTime::now_utc().date().to_string())
    }

    async fn answer(self, mut change: Change) -> Result<Written, Stop> {
        let accounts: Vec<Account> = sqlx::query_as(
            "SELECT category, account_code, account_name FROM oe_acctsync_account_map WHERE connection_id = $1 \
             ORDER BY category",
        )
        .bind(&self.id)
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
        let taxes: Vec<Tax> = sqlx::query_as(
            "SELECT tax_code, direction, external_code, rate_pct::text AS rate_pct FROM oe_acctsync_tax_map \
             WHERE connection_id = $1 ORDER BY direction, tax_code",
        )
        .bind(&self.id)
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
        let wanted = self.wanted();
        let tax_codes = self.codes();
        let reply = Reply::json(&Mappings {
            chart_template: self.chart,
            templates: usable(&wanted)?,
            tax_codes,
            accounts,
            taxes,
        })?;
        let history = History::Silent("Python keeps no history of this");
        Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
    }
}

fn categories() -> Result<Vec<&'static str>, Stop> {
    let shape = Stop::Forward("the chart file has another shape");
    let all = CHARTS["categories"].as_array().ok_or(shape)?;
    all.iter().map(|c| c.as_str().ok_or(Stop::Forward("the chart file has another shape"))).collect()
}

struct AccountRow {
    category: String,
    code: String,
    name: String,
}

struct TaxRow {
    tax_code: String,
    direction: String,
    external: String,
}

struct Sent {
    accounts: Vec<AccountRow>,
    taxes: Vec<TaxRow>,
}

/// A row of the lists, with its texts as they will be stored.
fn account(value: &Value) -> Option<AccountRow> {
    let row = value.as_object()?;
    let given = |name: &str, most| match row.get(name) {
        None => Some(String::new()),
        Some(sent) => text(0, most)(sent).map(|sent| py_strip(&sent).to_owned()),
    };
    Some(AccountRow {
        category: text(0, 60)(row.get("category")?)?,
        code: given("account_code", 40)?,
        name: given("account_name", 255)?,
    })
}

fn tax(value: &Value) -> Option<TaxRow> {
    let row = value.as_object()?;
    // The rate is read and then set from the country's table.
    if row.get("rate_pct").is_some_and(|rate| !rate.is_null() && amount(rate).is_none()) {
        return None;
    }
    let external = match row.get("external_code") {
        None => String::new(),
        Some(sent) => py_strip(&text(0, 40)(sent)?).to_owned(),
    };
    Some(TaxRow {
        tax_code: text(0, 40)(row.get("tax_code")?)?,
        direction: one_of(&["sales", "purchase"])(row.get("direction")?)?,
        external,
    })
}

impl Input for Sent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let accounts = fields.get("accounts", list(0, 500, account))?.or(Vec::new())?;
        let taxes = fields.get("taxes", list(0, 500, tax))?.or(Vec::new())?;
        let twice = accounts.iter().enumerate().any(|(at, a)| accounts[..at].iter().any(|b| a.category == b.category))
            || taxes
                .iter()
                .enumerate()
                .any(|(at, a)| taxes[..at].iter().any(|b| a.tax_code == b.tax_code && a.direction == b.direction));
        if twice {
            return Err(Stop::Forward("a row sent twice"));
        }
        Ok(Self { accounts, taxes })
    }
}

async fn put_mappings(ctx: Ctx, _: Principal, sent: Sent, mut change: Change) -> Result<Written, Stop> {
    let connection = Connection::locked(&ctx, &mut change).await?;
    let known = categories()?;
    let bad: Vec<&str> = sent.accounts.iter().map(|a| a.category.as_str()).filter(|c| !known.contains(c)).collect();
    if !bad.is_empty() {
        let detail = format!("Unknown categories: {}", bad.join(", "));
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    for row in &sent.accounts {
        sqlx::query(
            "INSERT INTO oe_acctsync_account_map AS m (id, created_at, updated_at, connection_id, category, \
             account_code, account_name) SELECT $1, t, t, $2, $3, $4, $5 FROM clock_timestamp() t \
             ON CONFLICT (connection_id, category) DO UPDATE SET account_code = excluded.account_code, \
             account_name = excluded.account_name, updated_at = excluded.updated_at \
             WHERE (m.account_code, m.account_name) IS DISTINCT FROM (excluded.account_code, excluded.account_name)",
        )
        .bind(new_id())
        .bind(&connection.id)
        .bind(&row.category)
        .bind(&row.code)
        .bind(&row.name)
        .execute(change.db())
        .await?;
    }
    let codes = connection.codes();
    for row in &sent.taxes {
        let rate = codes.iter().find(|code| code.tax_code == row.tax_code).map(|code| code.rate_pct.as_str());
        sqlx::query(
            "INSERT INTO oe_acctsync_tax_map AS m (id, created_at, updated_at, connection_id, tax_code, direction, \
             external_code, rate_pct) SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric FROM clock_timestamp() t \
             ON CONFLICT (connection_id, tax_code, direction) DO UPDATE SET external_code = excluded.external_code, \
             rate_pct = excluded.rate_pct, updated_at = excluded.updated_at \
             WHERE (m.external_code, m.rate_pct) IS DISTINCT FROM (excluded.external_code, excluded.rate_pct)",
        )
        .bind(new_id())
        .bind(&connection.id)
        .bind(&row.tax_code)
        .bind(&row.direction)
        .bind(&row.external)
        .bind(rate)
        .execute(change.db())
        .await?;
    }
    connection.answer(change).await
}

struct Chosen {
    key: String,
}

impl Input for Chosen {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { key: fields.get("chart_template", text(0, 40))?.required()? })
    }
}

async fn apply_template(ctx: Ctx, _: Principal, chosen: Chosen, mut change: Change) -> Result<Written, Stop> {
    let mut connection = Connection::locked(&ctx, &mut change).await?;
    if !usable(&connection.wanted())?.iter().any(|template| template.key == chosen.key) {
        let detail = "Unknown chart template for this country";
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    let template = &CHARTS["templates"][chosen.key.as_str()];
    let several = template["country_codes"].as_array().is_some_and(|all| !all.is_empty());
    let own = template["country_code"].as_str().filter(|c| !c.is_empty() && !several);
    if connection.country.as_deref().unwrap_or_default().is_empty() && own.is_some() {
        connection.country = own.map(str::to_owned);
    }
    connection.chart = chosen.key;
    sqlx::query(
        "UPDATE oe_acctsync_connection SET chart_template = $2, country_code = $3, updated_at = clock_timestamp() \
         WHERE id = $1 AND (chart_template, country_code) IS DISTINCT FROM ($2, $3)",
    )
    .bind(&connection.id)
    .bind(&connection.chart)
    .bind(&connection.country)
    .execute(change.db())
    .await?;
    for table in [
        "DELETE FROM oe_acctsync_account_map WHERE connection_id = $1",
        "DELETE FROM oe_acctsync_tax_map WHERE connection_id = $1",
    ] {
        sqlx::query(table).bind(&connection.id).execute(change.db()).await?;
    }
    for category in categories()? {
        let pair = &template["accounts"][category];
        sqlx::query(
            "INSERT INTO oe_acctsync_account_map (id, created_at, updated_at, connection_id, category, \
             account_code, account_name) SELECT $1, t, t, $2, $3, $4, $5 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&connection.id)
        .bind(category)
        .bind(pair[0].as_str().unwrap_or_default())
        .bind(pair[1].as_str().unwrap_or_default())
        .execute(change.db())
        .await?;
    }
    for code in connection.codes() {
        for direction in ["sales", "purchase"] {
            let Some(key) = template["tax_keys"][direction][code.tax_code.as_str()].as_str() else { continue };
            sqlx::query(
                "INSERT INTO oe_acctsync_tax_map (id, created_at, updated_at, connection_id, tax_code, direction, \
                 external_code, rate_pct) SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric \
                 FROM clock_timestamp() t",
            )
            .bind(new_id())
            .bind(&connection.id)
            .bind(&code.tax_code)
            .bind(direction)
            .bind(key)
            .bind(&code.rate_pct)
            .execute(change.db())
            .await?;
        }
    }
    connection.answer(change).await
}
