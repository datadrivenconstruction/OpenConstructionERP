//! Escrow accounts and their transactions, price lists and their rules.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{decimal, flag, id, stripped},
    new_id,
    num::Num,
    stored::Record,
    text::py_strip,
};
use serde_json::Value;

use crate::{
    allowed,
    common::*,
    money::{ACCOUNT, TRANSACTION},
    of, record,
    records::*,
    write_people::iso_currency,
};

const REGULATORS: [&str; 8] =
    ["rera_dubai", "rera_abu_dhabi", "maharera", "214_FZ_RU", "cma_saudi", "rega_saudi", "section32_au", "other"];
const RULE_TYPES: [&str; 9] = [
    "early_bird",
    "view_premium",
    "floor_premium",
    "corner_premium",
    "size_premium",
    "promo_code",
    "friends_family",
    "loyalty",
    "bulk_buy",
];
const LIST: &str = concat!("SELECT ", price_list_response!(), "FROM oe_property_dev_price_list t WHERE t.id = $1");
const RULE: &str = concat!("SELECT ", pricing_rule_response!(), "FROM oe_property_dev_pricing_rule t WHERE t.id = $1");
/// A transaction that a bank statement was matched against.
const LEDGER: &str = "SELECT EXISTS (SELECT 1 FROM oe_property_dev_escrow_transaction \
     WHERE id = $1 AND reconciliation_state IN ('matched', 'disputed'))";
/// An account with such a transaction.
const KEPT: &str = "SELECT EXISTS (SELECT 1 FROM oe_property_dev_escrow_transaction \
     WHERE escrow_account_id = $1 AND reconciliation_state IN ('matched', 'disputed'))";

pub fn declare(module: Module) -> Module {
    let owned = "property_dev.owner_scoped_delete";
    let sell = "property_dev.contract_buyer";
    module
        .write_body(
            "create_escrow_account",
            Method::POST,
            "/api/v1/property-dev/escrow-accounts/",
            Access::Permission("property_dev.create"),
            State::On,
            create_account,
        )
        .write_body(
            "update_escrow_account",
            Method::PATCH,
            "/api/v1/property-dev/escrow-accounts/{account_id}",
            record("property_dev.update"),
            State::On,
            update_account,
        )
        .write(
            "delete_escrow_account",
            Method::DELETE,
            "/api/v1/property-dev/escrow-accounts/{account_id}",
            record(owned),
            State::On,
            delete_account,
        )
        .write_body(
            "update_escrow_transaction",
            Method::PATCH,
            "/api/v1/property-dev/escrow-transactions/{tx_id}",
            record("property_dev.update"),
            State::On,
            update_transaction,
        )
        .write(
            "delete_escrow_transaction",
            Method::DELETE,
            "/api/v1/property-dev/escrow-transactions/{tx_id}",
            record(owned),
            State::On,
            delete_transaction,
        )
        .write_body(
            "create_price_list",
            Method::POST,
            "/api/v1/property-dev/developments/{dev_id}/price-lists/",
            record(sell),
            State::On,
            create_list,
        )
        .write_body(
            "update_price_list",
            Method::PATCH,
            "/api/v1/property-dev/price-lists/{price_list_id}",
            record(sell),
            State::On,
            update_list,
        )
        .write_body(
            "create_pricing_rule",
            Method::POST,
            "/api/v1/property-dev/price-lists/{price_list_id}/rules/",
            record(sell),
            State::On,
            create_rule,
        )
        .write_body(
            "update_pricing_rule",
            Method::PATCH,
            "/api/v1/property-dev/price-lists/{price_list_id}/rules/{rule_id}",
            record(sell),
            State::On,
            update_rule,
        )
        .write(
            "delete_pricing_rule",
            Method::DELETE,
            "/api/v1/property-dev/price-lists/{price_list_id}/rules/{rule_id}",
            record(sell),
            State::On,
            delete_rule,
        )
}

// Escrow accounts.

/// `_validate_iban`: nothing, or the number without blanks and in capitals.
fn iban(value: &Value) -> Option<String> {
    let text = stripped(0, 40)(value)?;
    if text.is_empty() {
        return Some(text);
    }
    let number = text.replace(' ', "").to_ascii_uppercase();
    let bytes = number.as_bytes();
    let fits = (15..=34).contains(&bytes.len())
        && bytes[..2].iter().all(u8::is_ascii_uppercase)
        && bytes[2..4].iter().all(u8::is_ascii_digit)
        && bytes[4..].iter().all(|byte| byte.is_ascii_uppercase() || byte.is_ascii_digit());
    fits.then_some(number)
}

struct NewAccount {
    development: String,
    regulator: String,
    number: String,
    bank: String,
    iban: String,
    swift: String,
    currency: String,
    opened: String,
    active: bool,
    metadata: Record,
}

impl Input for NewAccount {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            development: fields.get("development_id", id)?.required()?,
            regulator: fields.get("regulator_ref", choice(&REGULATORS))?.required()?,
            number: fields.get("regulator_account_number", words(120))?.or(String::new())?,
            bank: fields.get("bank_name", words(255))?.or(String::new())?,
            iban: fields.get("iban", iban)?.or(String::new())?,
            swift: fields.get("swift_bic", words(16))?.or(String::new())?,
            currency: fields.get("currency", capitals(3, 8))?.required()?,
            opened: fields.get("opened_at", dated)?.required()?,
            active: fields.get("is_active", flag)?.or(true)?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_account(ctx: Ctx, user: Principal, new: NewAccount, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::DEVELOPMENT, &new.development).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_escrow_account (id, created_at, updated_at, development_id, regulator_ref, \
         regulator_account_number, bank_name, iban, swift_bic, currency, opened_at, is_active, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.development)
    .bind(&new.regulator)
    .bind(&new.number)
    .bind(&new.bank)
    .bind(&new.iban)
    .bind(&new.swift)
    .bind(&new.currency)
    .bind(&new.opened)
    .bind(new.active)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let row: EscrowAccountResponse = stored(&mut change, ACCOUNT, &id).await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

struct AccountChange {
    number: Option<String>,
    bank: Option<String>,
    iban: Option<String>,
    swift: Option<String>,
    closed: Option<Option<String>>,
    active: Option<bool>,
    metadata: Option<Record>,
}

impl Input for AccountChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            number: filled(fields.get("regulator_account_number", words(120))?)?,
            bank: filled(fields.get("bank_name", words(255))?)?,
            iban: filled(fields.get("iban", iban)?)?,
            swift: filled(fields.get("swift_bic", words(16))?)?,
            closed: fields.get("closed_at", dated)?.sent(),
            active: filled(fields.get("is_active", flag)?)?,
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_account(ctx: Ctx, user: Principal, sent: AccountChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "account_id", of::ESCROW_ACCOUNT).await?;
    hold(&mut change, lock!("oe_property_dev_escrow_account"), id).await?;
    let before: EscrowAccountResponse = stored(&mut change, ACCOUNT, id).await?;
    let mut update = Update::new("oe_property_dev_escrow_account");
    put(&mut update, "regulator_account_number", sent.number, "");
    put(&mut update, "bank_name", sent.bank, "");
    put(&mut update, "iban", sent.iban, "");
    put(&mut update, "swift_bic", sent.swift, "");
    put(&mut update, "closed_at", sent.closed, "");
    put(&mut update, "is_active", sent.active, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<EscrowAccountResponse>(change, update, ACCOUNT, id).await
}

async fn delete_account(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "account_id", of::ESCROW_ACCOUNT).await?;
    hold(&mut change, lock!("oe_property_dev_escrow_account"), id).await?;
    if says(&mut change, KEPT, id).await? {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_property_dev_escrow_account WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// Escrow transactions. Recording and reconciling one publish events and stay with Python.

struct TransactionChange {
    source: Option<String>,
    bank: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for TransactionChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            source: filled(fields.get("source_reference", words(255))?)?,
            bank: fields.get("bank_reference", words(255))?.sent(),
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_transaction(
    ctx: Ctx,
    user: Principal,
    sent: TransactionChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "tx_id", of::ESCROW_TRANSACTION).await?;
    hold(&mut change, lock!("oe_property_dev_escrow_transaction"), id).await?;
    let before: EscrowTransactionResponse = stored(&mut change, TRANSACTION, id).await?;
    let mut update = Update::new("oe_property_dev_escrow_transaction");
    put(&mut update, "source_reference", sent.source, "");
    put(&mut update, "bank_reference", sent.bank, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<EscrowTransactionResponse>(change, update, TRANSACTION, id).await
}

async fn delete_transaction(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "tx_id", of::ESCROW_TRANSACTION).await?;
    hold(&mut change, lock!("oe_property_dev_escrow_transaction"), id).await?;
    if says(&mut change, LEDGER, id).await? {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_property_dev_escrow_transaction WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// Price lists.

fn currency(value: &Value) -> Option<String> {
    let code = stripped(3, 3)(value)?;
    iso_currency(&Value::String(code)).filter(|code| !code.is_empty())
}

/// The plots of the entries and their base prices.
fn entries(value: &Value) -> Option<Vec<(String, Num)>> {
    value
        .as_array()?
        .iter()
        .map(|entry| Some((id(entry.get("plot_id")?)?, price(18, 2)(entry.get("base_price")?)?)))
        .collect()
}

struct NewList {
    name: String,
    from: String,
    to: Option<String>,
    currency: String,
    notes: Option<String>,
    entries: Vec<(String, Num)>,
}

impl Input for NewList {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let none = |value: &Value| value.as_array().filter(|rules| rules.is_empty()).map(|_| ());
        // A list that comes with rules is Python's: each rule has checks of its own.
        fields.get("rules", none)?.or(())?;
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            from: fields.get("effective_from", dated)?.required()?,
            to: fields.get("effective_to", dated)?.optional(),
            currency: fields.get("currency", currency)?.required()?,
            notes: fields.get("notes", words(usize::MAX))?.optional(),
            entries: fields.get("entries", entries)?.or(Vec::new())?,
        })
    }
}

async fn create_list(ctx: Ctx, user: Principal, new: NewList, mut change: Change) -> Result<Written, Stop> {
    let development = mine_at(&ctx, &user, "dev_id", of::DEVELOPMENT).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_price_list (id, created_at, updated_at, development_id, name, effective_from, \
         effective_to, currency, status, created_by, notes) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, 'draft', $7, $8 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(development)
    .bind(&new.name)
    .bind(&new.from)
    .bind(&new.to)
    .bind(&new.currency)
    .bind(&user.id)
    .bind(&new.notes)
    .execute(change.db())
    .await?;
    for (plot, base) in &new.entries {
        // No row where the plot is of another development. Two entries for a plot fail on the table.
        let added = sqlx::query(
            "INSERT INTO oe_property_dev_price_list_entry (id, created_at, updated_at, price_list_id, plot_id, \
             base_price) SELECT $1, t, t, $2, l.id, $4::text::numeric FROM clock_timestamp() t, \
             oe_property_dev_plot l WHERE l.id = $3 AND l.development_id = $5",
        )
        .bind(new_id())
        .bind(&id)
        .bind(plot)
        .bind(base.to_string())
        .bind(development)
        .execute(change.db())
        .await?;
        if added.rows_affected() == 0 {
            return Err(REFUSED);
        }
    }
    let row: PriceListResponse = stored(&mut change, LIST, &id).await?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

struct ListChange {
    name: Option<String>,
    from: Option<String>,
    to: Option<Option<String>>,
    currency: Option<String>,
    notes: Option<Option<String>>,
}

impl Input for ListChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", stripped(1, 255))?)?,
            from: filled(fields.get("effective_from", dated)?)?,
            to: fields.get("effective_to", dated)?.sent(),
            currency: filled(fields.get("currency", currency)?)?,
            notes: fields.get("notes", words(usize::MAX))?.sent(),
        })
    }
}

async fn update_list(ctx: Ctx, user: Principal, sent: ListChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "price_list_id", of::PRICE_LIST).await?;
    hold(&mut change, lock!("oe_property_dev_price_list"), id).await?;
    let before: PriceListResponse = stored(&mut change, LIST, id).await?;
    if before.status != "draft" {
        return Err(REFUSED);
    }
    let mut update = Update::new("oe_property_dev_price_list");
    put(&mut update, "name", sent.name, "");
    put(&mut update, "effective_from", sent.from, "");
    put(&mut update, "effective_to", sent.to, "");
    put(&mut update, "currency", sent.currency, "");
    put(&mut update, "notes", sent.notes, "");
    changed::<PriceListResponse>(change, update, LIST, id).await
}

// Pricing rules.

/// `isinstance(x, int)`, which a boolean passes.
fn whole_of(value: &Value) -> Option<i64> {
    match value {
        Value::Bool(yes) => Some(i64::from(*yes)),
        other => other.as_i64(),
    }
}

/// `_validate_condition_for_rule_type`. Where it is stricter than Python, Python answers.
fn condition_holds(kind: &str, condition: &Record) -> bool {
    let has = |key: &str| condition.contains_key(key);
    let at_least = |key: &str, default: i64, least: i64| {
        condition.get(key).map_or(Some(default), whole_of).is_some_and(|number| number >= least)
    };
    match kind {
        "early_bird" => condition
            .get("before")
            .and_then(Value::as_str)
            .is_some_and(|before| dated(&Value::String(before.to_owned())).is_some_and(|day| day == before)),
        "view_premium" => {
            let attribute = condition.get("plot_attribute");
            attribute.is_none_or(|name| name.as_str().is_some_and(|name| !name.is_empty()))
                && condition.get("values").and_then(Value::as_array).is_some_and(|values| !values.is_empty())
        }
        "floor_premium" => {
            (has("min_floor") || has("floor"))
                && ["min_floor", "floor"].iter().all(|key| condition.get(*key).is_none_or(|v| whole_of(v).is_some()))
        }
        "size_premium" => has("min_area_m2") || has("max_area_m2"),
        "promo_code" => condition.get("code").and_then(Value::as_str).is_some_and(|code| !py_strip(code).is_empty()),
        "loyalty" => at_least("prior_purchases_min", 1, 1),
        "bulk_buy" => at_least("min_plots", 2, 2),
        "corner_premium" | "friends_family" => true,
        _ => false,
    }
}

/// `^(\d{4}-\d{2}-\d{2})?$`
fn day_or_nothing(value: &Value) -> Option<String> {
    stripped(0, 0)(value).or_else(|| dated(value))
}

struct NewRule {
    name: String,
    kind: String,
    condition: Record,
    percent: Num,
    fixed: Option<Num>,
    priority: i32,
    active: bool,
    from: String,
    to: Option<String>,
    most: Option<i32>,
}

impl Input for NewRule {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            kind: fields.get("rule_type", choice(&RULE_TYPES))?.required()?,
            condition: fields.get("condition_json", meta)?.or(Record::new())?,
            percent: fields.get("adjustment_pct", decimal(6, 3))?.or(Num::ZERO)?,
            fixed: fields.get("adjustment_fixed", decimal(18, 2))?.optional(),
            priority: fields.get("priority", count(0, 10000))?.or(100)?,
            active: fields.get("active", flag)?.or(true)?,
            from: fields.get("effective_from", day_or_nothing)?.or(String::new())?,
            to: fields.get("effective_to", dated)?.optional(),
            most: fields.get("max_uses", count(1, i32::MAX))?.optional(),
        };
        if !condition_holds(&new.kind, &new.condition) {
            return Err(REFUSED);
        }
        Ok(new)
    }
}

async fn create_rule(ctx: Ctx, user: Principal, new: NewRule, mut change: Change) -> Result<Written, Stop> {
    let list = mine_at(&ctx, &user, "price_list_id", of::PRICE_LIST).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_pricing_rule (id, created_at, updated_at, price_list_id, name, rule_type, \
         condition_json, adjustment_pct, adjustment_fixed, priority, active, effective_from, effective_to, \
         max_uses, times_used) \
         SELECT $1, t, t, $2, $3, $4, $5::text::json, $6::text::numeric, $7::text::numeric, $8, $9, $10, $11, $12, \
         0 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(list)
    .bind(&new.name)
    .bind(&new.kind)
    .bind(dumped(new.condition.clone()))
    .bind(new.percent.to_string())
    .bind(text_of(new.fixed))
    .bind(new.priority)
    .bind(new.active)
    .bind(&new.from)
    .bind(&new.to)
    .bind(new.most)
    .execute(change.db())
    .await?;
    let mut row: PricingRuleResponse = stored(&mut change, RULE, &id).await?;
    row.adjustment_pct = amounted(new.percent)?;
    row.adjustment_fixed = shown(new.fixed)?;
    let reply = Reply::json(&row)?.ordered_as(&new.condition)?.created();
    Ok(done(change, reply))
}

struct RuleChange {
    name: Option<String>,
    kind: Option<String>,
    condition: Option<Record>,
    percent: Option<Num>,
    fixed: Option<Option<Num>>,
    priority: Option<i32>,
    active: Option<bool>,
    from: Option<String>,
    to: Option<Option<String>>,
    most: Option<Option<i32>>,
}

impl Input for RuleChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let sent = Self {
            name: filled(fields.get("name", stripped(1, 255))?)?,
            kind: filled(fields.get("rule_type", choice(&RULE_TYPES))?)?,
            condition: filled(fields.get("condition_json", meta)?)?,
            percent: filled(fields.get("adjustment_pct", decimal(6, 3))?)?,
            fixed: fields.get("adjustment_fixed", decimal(18, 2))?.sent(),
            priority: filled(fields.get("priority", count(0, 10000))?)?,
            active: filled(fields.get("active", flag)?)?,
            from: filled(fields.get("effective_from", day_or_nothing)?)?,
            to: fields.get("effective_to", dated)?.sent(),
            most: fields.get("max_uses", count(1, i32::MAX))?.sent(),
        };
        if let (Some(kind), Some(condition)) = (&sent.kind, &sent.condition)
            && !condition_holds(kind, condition)
        {
            return Err(REFUSED);
        }
        Ok(sent)
    }
}

/// The rule in the path. Python does not look at the price list named before it, and neither is it
/// looked at here: the project checked is that of the rule.
async fn own_rule<'a>(ctx: &'a Ctx, user: &Principal, change: &mut Change) -> Result<&'a str, Stop> {
    // Unused, but Python refuses one that is no id.
    ctx.id("price_list_id")?;
    let id = mine_at(ctx, user, "rule_id", of::PRICING_RULE).await?;
    hold(change, lock!("oe_property_dev_pricing_rule"), id).await?;
    Ok(id)
}

async fn update_rule(ctx: Ctx, user: Principal, sent: RuleChange, mut change: Change) -> Result<Written, Stop> {
    let id = own_rule(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_property_dev_pricing_rule");
    put(&mut update, "name", sent.name, "");
    put(&mut update, "rule_type", sent.kind, "");
    put(&mut update, "condition_json", sent.condition.map(dumped), "::text::json");
    put(&mut update, "adjustment_pct", text_of(sent.percent), "::text::numeric");
    put(&mut update, "adjustment_fixed", sent.fixed.map(text_of), "::text::numeric");
    put(&mut update, "priority", sent.priority, "");
    put(&mut update, "active", sent.active, "");
    put(&mut update, "effective_from", sent.from, "");
    put(&mut update, "effective_to", sent.to, "");
    put(&mut update, "max_uses", sent.most, "");
    changed::<PricingRuleResponse>(change, update, RULE, id).await
}

async fn delete_rule(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = own_rule(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_property_dev_pricing_rule WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}
