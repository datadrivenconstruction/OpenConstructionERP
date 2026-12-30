//! Reservations, contracts and what is owed under them, brokers with their commissions, and escrow.

use oe_core::{
    Access, Ctx, Module, Money, Outcome, PageQuery, Principal, Reply, State, Stop,
    ask::{self, Select},
    stored::failed,
};
use serde::Serialize;
use sqlx::{FromRow, postgres::PgRow};

use crate::{READ, allowed, fetch, listed, of, one, record, records::*, registers::all, text, under, wanted};

pub(crate) const RESERVATION: &str = all!(reservation_response, "oe_property_dev_reservation", "WHERE t.id = $1");
const RESERVATIONS: &str = all!(reservation_response, "oe_property_dev_reservation", "");
pub(crate) const CONTRACT: &str = all!(sales_contract_response, "oe_property_dev_sales_contract", "WHERE t.id = $1");
const CONTRACTS: &str = all!(sales_contract_response, "oe_property_dev_sales_contract", "");
const CONTRACTS_OF_A_DEVELOPMENT: &str =
    all!(sales_contract_response, "oe_property_dev_sales_contract", "JOIN oe_property_dev_plot l ON l.id = t.plot_id");
pub(crate) const SCHEDULE: &str =
    all!(payment_schedule_response, "oe_property_dev_payment_schedule", "WHERE t.id = $1");
const SCHEDULES: &str = all!(payment_schedule_response, "oe_property_dev_payment_schedule", "");
const SCHEDULES_OF_A_DEVELOPMENT: &str = all!(
    payment_schedule_response,
    "oe_property_dev_payment_schedule",
    "JOIN oe_property_dev_sales_contract s ON s.id = t.sales_contract_id \
     JOIN oe_property_dev_plot l ON l.id = s.plot_id"
);
pub(crate) const INSTALMENT: &str = all!(instalment_response, "oe_property_dev_instalment", "WHERE t.id = $1");
const INSTALMENTS: &str = all!(instalment_response, "oe_property_dev_instalment", "");
const INSTALMENTS_OF_A_CONTRACT: &str = all!(
    instalment_response,
    "oe_property_dev_instalment",
    "JOIN oe_property_dev_payment_schedule i ON i.id = t.schedule_id"
);
const PARTIES: &str = all!(
    contract_party_response,
    "oe_property_dev_contract_party",
    "WHERE t.sales_contract_id = $1 ORDER BY t.signing_order, t.created_at, t.id"
);
// A broker filed under a tenant is read against a claim that only Python sees.
pub(crate) const BROKER: &str =
    all!(broker_response, "oe_property_dev_broker", "WHERE t.id = $1 AND t.tenant_id IS NULL");
const BROKER_IS_OPEN: &str = "SELECT EXISTS (SELECT 1 FROM oe_property_dev_broker WHERE id = $1 AND tenant_id IS NULL)";
const LICENCES_OF_A_BROKER: &str = all!(
    broker_licence_response,
    "oe_property_dev_broker_licence",
    "WHERE t.broker_id = $1 ORDER BY t.valid_to DESC NULLS FIRST, t.licence_number, t.id"
);
const LICENCES: &str = all!(
    broker_licence_response,
    "oe_property_dev_broker_licence",
    "JOIN oe_property_dev_broker b ON b.id = t.broker_id WHERE b.tenant_id IS NULL \
     ORDER BY t.broker_id, t.valid_to DESC NULLS FIRST, t.id"
);
pub(crate) const AGREEMENT: &str =
    all!(commission_agreement_response, "oe_property_dev_commission_agreement", "WHERE t.id = $1");
const AGREEMENTS_OF_A_BROKER: &str = all!(
    commission_agreement_response,
    "oe_property_dev_commission_agreement",
    "WHERE t.broker_id = $1 ORDER BY t.created_at DESC, t.id"
);
const AGREEMENTS_ON_A_DAY: &str = all!(
    commission_agreement_response,
    "oe_property_dev_commission_agreement",
    "WHERE t.broker_id = $1 AND t.status = 'active' AND t.effective_from <= $2 \
     AND (t.effective_to IS NULL OR t.effective_to >= $2) ORDER BY t.created_at, t.id"
);
const ACCRUALS: &str = all!(commission_accrual_response, "oe_property_dev_commission_accrual", "");
pub(crate) const ACCOUNT: &str = all!(escrow_account_response, "oe_property_dev_escrow_account", "WHERE t.id = $1");
const ACCOUNTS: &str = all!(
    escrow_account_response,
    "oe_property_dev_escrow_account",
    "WHERE t.development_id = $1 ORDER BY t.currency, t.regulator_ref, t.id"
);
pub(crate) const TRANSACTION: &str =
    all!(escrow_transaction_response, "oe_property_dev_escrow_transaction", "WHERE t.id = $1");
const TRANSACTIONS: &str = all!(
    escrow_transaction_response,
    "oe_property_dev_escrow_transaction",
    "WHERE t.escrow_account_id = $1 ORDER BY t.transaction_date DESC, t.id LIMIT $2 OFFSET $3"
);
const UNRECONCILED: &str = all!(
    escrow_transaction_response,
    "oe_property_dev_escrow_transaction",
    "WHERE t.escrow_account_id = $1 AND t.reconciliation_state = 'unreconciled' \
     ORDER BY t.transaction_date, t.id"
);
// The database subtracts, so that the balance keeps the scale Python's subtraction gives it.
const BALANCE: &str = "SELECT a.currency, \
     COALESCE(SUM(x.amount) FILTER (WHERE x.direction = 'credit'), 0) AS credit_total, \
     COALESCE(SUM(x.amount) FILTER (WHERE x.direction = 'debit'), 0) AS debit_total, \
     COALESCE(SUM(x.amount) FILTER (WHERE x.direction = 'credit'), 0) \
     - COALESCE(SUM(x.amount) FILTER (WHERE x.direction = 'debit'), 0) AS balance, \
     COUNT(x.id) AS transaction_count, \
     COUNT(x.id) FILTER (WHERE x.reconciliation_state = 'unreconciled') AS unreconciled_count \
     FROM oe_property_dev_escrow_account a LEFT JOIN oe_property_dev_escrow_transaction x \
     ON x.escrow_account_id = a.id AND ($2::text IS NULL OR x.transaction_date <= $2) \
     WHERE a.id = $1 GROUP BY a.currency";

pub fn declare(module: Module) -> Module {
    let reservation = "property_dev.reservation.read";
    let list = Access::Permission(READ);
    module
        .get(
            "list_reservations",
            "/api/v1/property-dev/reservations/",
            Access::Permission(reservation),
            State::On,
            list_reservations,
        )
        .get("get_reservation", "/api/v1/property-dev/reservations/{r_id}", record(reservation), State::On, |c, u| {
            one::<ReservationResponse>(c, u, "r_id", of::RESERVATION, RESERVATION)
        })
        .get("list_sales_contracts", "/api/v1/property-dev/sales-contracts/", list, State::On, list_contracts)
        .get("get_sales_contract", "/api/v1/property-dev/sales-contracts/{spa_id}", record(READ), State::On, |c, u| {
            one::<SalesContractResponse>(c, u, "spa_id", of::CONTRACT, CONTRACT)
        })
        .get("list_payment_schedules", "/api/v1/property-dev/payment-schedules/", list, State::On, list_schedules)
        .get(
            "get_payment_schedule",
            "/api/v1/property-dev/payment-schedules/{schedule_id}",
            record(READ),
            State::On,
            |c, u| one::<PaymentScheduleResponse>(c, u, "schedule_id", of::SCHEDULE, SCHEDULE),
        )
        .get("list_instalments", "/api/v1/property-dev/instalments/", list, State::On, list_instalments)
        .get("get_instalment", "/api/v1/property-dev/instalments/{ins_id}", record(READ), State::On, |c, u| {
            one::<InstalmentResponse>(c, u, "ins_id", of::INSTALMENT, INSTALMENT)
        })
        .get("list_contract_parties", "/api/v1/property-dev/contract-parties/", list, State::On, |c, u| {
            listed::<ContractPartyResponse>(c, u, "sales_contract_id", of::CONTRACT, PARTIES)
        })
        .get("get_broker", "/api/v1/property-dev/brokers/{broker_id}", record(READ), State::On, get_broker)
        .get(
            "list_broker_licences",
            "/api/v1/property-dev/brokers/{broker_id}/licences/",
            record(READ),
            State::On,
            list_licences_of_a_broker,
        )
        .get("list_all_broker_licences", "/api/v1/property-dev/broker-licences/", list, State::On, list_licences)
        .get(
            "list_commission_agreements",
            "/api/v1/property-dev/commission-agreements/",
            list,
            State::On,
            list_agreements,
        )
        .get(
            "get_commission_agreement",
            "/api/v1/property-dev/commission-agreements/{agreement_id}",
            record(READ),
            State::On,
            get_agreement,
        )
        .get("list_commission_accruals", "/api/v1/property-dev/commission-accruals/", list, State::On, list_accruals)
        .get("list_escrow_accounts", "/api/v1/property-dev/escrow-accounts/", list, State::On, |c, u| {
            listed::<EscrowAccountResponse>(c, u, "development_id", of::DEVELOPMENT, ACCOUNTS)
        })
        .get(
            "get_escrow_account",
            "/api/v1/property-dev/escrow-accounts/{account_id}",
            record(READ),
            State::On,
            |c, u| one::<EscrowAccountResponse>(c, u, "account_id", of::ESCROW_ACCOUNT, ACCOUNT),
        )
        .get(
            "escrow_account_balance",
            "/api/v1/property-dev/escrow-accounts/{account_id}/balance",
            record(READ),
            State::On,
            balance,
        )
        .get(
            "list_escrow_transactions",
            "/api/v1/property-dev/escrow-transactions/",
            list,
            State::On,
            list_transactions,
        )
        .get(
            "get_escrow_transaction",
            "/api/v1/property-dev/escrow-transactions/{tx_id}",
            record(READ),
            State::On,
            |c, u| one::<EscrowTransactionResponse>(c, u, "tx_id", of::ESCROW_TRANSACTION, TRANSACTION),
        )
}

/// Every row of a narrowed query, up to `limit`.
async fn answer<T>(ctx: &Ctx, query: Select, order: &str, limit: i64, offset: i64) -> Outcome
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    let rows: Vec<T> = query.page(order, limit, offset).build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

/// Without a plot or a development Python answers.
async fn list_reservations(ctx: Ctx, user: Principal) -> Outcome {
    let plot = ask::id(&ctx, "plot_id")?;
    let development = ask::id(&ctx, "development_id")?;
    let status = text(&ctx, "status")?;
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 100, 500)?;
    let query = if let Some(plot) = plot {
        allowed(&ctx, &user, of::PLOT, plot).await?;
        if development.is_some() {
            return Err(Stop::Forward("both filters, which Python joins"));
        }
        Select::new(RESERVATIONS).only("t.plot_id =", Some(plot))
    } else {
        let development = ask::required(development)?;
        allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
        Select::new(concat!(
            "SELECT ",
            reservation_response!(),
            "FROM oe_property_dev_reservation t JOIN oe_property_dev_plot l ON l.id = t.plot_id"
        ))
        .only("l.development_id =", Some(development))
    };
    let query = query.only("t.status =", status);
    answer::<ReservationResponse>(&ctx, query, "t.created_at DESC, t.id", page.limit, page.offset).await
}

async fn list_contracts(ctx: Ctx, user: Principal) -> Outcome {
    let plot = ask::id(&ctx, "plot_id")?;
    let development = ask::id(&ctx, "development_id")?;
    let reservation = ask::id(&ctx, "reservation_id")?;
    let status = text(&ctx, "status")?;
    let (query, limit) = if let Some(plot) = plot {
        allowed(&ctx, &user, of::PLOT, plot).await?;
        (Select::new(CONTRACTS).only("t.plot_id =", Some(plot)), i64::MAX)
    } else if let Some(development) = development {
        allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
        (Select::new(CONTRACTS_OF_A_DEVELOPMENT).only("l.development_id =", Some(development)), 500)
    } else {
        let reservation = ask::required(reservation)?;
        allowed(&ctx, &user, of::RESERVATION, reservation).await?;
        (Select::new(CONTRACTS).only("t.reservation_id =", Some(reservation)), i64::MAX)
    };
    let query = query.only("t.status =", status);
    answer::<SalesContractResponse>(&ctx, query, "t.created_at DESC, t.id", limit, 0).await
}

async fn list_schedules(ctx: Ctx, user: Principal) -> Outcome {
    let contract = ask::id(&ctx, "sales_contract_id")?;
    let development = ask::id(&ctx, "development_id")?;
    let status = text(&ctx, "status")?;
    let (query, limit) = if let Some(contract) = contract {
        allowed(&ctx, &user, of::CONTRACT, contract).await?;
        (Select::new(SCHEDULES).only("t.sales_contract_id =", Some(contract)), i64::MAX)
    } else {
        let development = ask::required(development)?;
        allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
        (Select::new(SCHEDULES_OF_A_DEVELOPMENT).only("l.development_id =", Some(development)), 500)
    };
    let query = query.only("t.status =", status);
    answer::<PaymentScheduleResponse>(&ctx, query, "t.created_at DESC, t.id", limit, 0).await
}

async fn list_instalments(ctx: Ctx, user: Principal) -> Outcome {
    let schedule = ask::id(&ctx, "schedule_id")?;
    let contract = ask::id(&ctx, "sales_contract_id")?;
    let status = text(&ctx, "status")?;
    let query = if let Some(schedule) = schedule {
        allowed(&ctx, &user, of::SCHEDULE, schedule).await?;
        Select::new(INSTALMENTS).only("t.schedule_id =", Some(schedule)).only("t.status =", status)
    } else {
        let contract = ask::required(contract)?;
        allowed(&ctx, &user, of::CONTRACT, contract).await?;
        Select::new(INSTALMENTS_OF_A_CONTRACT)
            .only("i.sales_contract_id =", Some(contract))
            .only("t.status =", status.filter(|status| !status.is_empty()))
    };
    answer::<InstalmentResponse>(&ctx, query, "t.sequence, t.id", i64::MAX, 0).await
}

async fn open_broker(ctx: &Ctx, broker: &str) -> Result<(), Stop> {
    let open: bool = sqlx::query_scalar(BROKER_IS_OPEN).bind(broker).fetch_one(&ctx.pool).await?;
    if open { Ok(()) } else { Err(Stop::Forward("Python checks the tenant of this broker")) }
}

async fn get_broker(ctx: Ctx, _: Principal) -> Outcome {
    let broker = ctx.id("broker_id")?;
    Reply::json(&fetch::<BrokerResponse>(&ctx, BROKER, broker).await?)
}

async fn list_licences_of_a_broker(ctx: Ctx, _: Principal) -> Outcome {
    let broker = ctx.id("broker_id")?;
    open_broker(&ctx, broker).await?;
    Reply::json(&under::<BrokerLicenceResponse>(&ctx, LICENCES_OF_A_BROKER, broker).await?)
}

async fn list_licences(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<BrokerLicenceResponse> = sqlx::query_as(LICENCES).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

/// The agreements of one broker, or of one broker as they stand on a day.
async fn list_agreements(ctx: Ctx, user: Principal) -> Outcome {
    let broker = ask::id(&ctx, "broker_id")?;
    let development = ask::id(&ctx, "development_id")?;
    let day = ask::day(&ctx, "on_date")?.and(ctx.query("on_date"));
    if let Some(broker) = broker {
        open_broker(&ctx, broker).await?;
    }
    if let Some(development) = development {
        allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
    }
    // A development on a day also brings in what is agreed for every development, which Python picks.
    if day.is_some() && development.is_some() {
        return Err(Stop::Forward("Python matches agreements to a development"));
    }
    let rows: Vec<CommissionAgreementResponse> = match (broker, day) {
        (Some(broker), Some(day)) => {
            sqlx::query_as(AGREEMENTS_ON_A_DAY).bind(broker).bind(day).fetch_all(&ctx.pool).await.map_err(failed)?
        }
        (Some(broker), None) => under(&ctx, AGREEMENTS_OF_A_BROKER, broker).await?,
        (None, _) => Vec::new(),
    };
    Reply::json(&rows)
}

async fn get_agreement(ctx: Ctx, _: Principal) -> Outcome {
    let agreement = ctx.id("agreement_id")?;
    let row: CommissionAgreementResponse = fetch(&ctx, AGREEMENT, agreement).await?;
    open_broker(&ctx, &row.broker_id.0).await?;
    Reply::json(&row)
}

async fn list_accruals(ctx: Ctx, _: Principal) -> Outcome {
    let broker = wanted(&ctx, "broker_id")?;
    let state = text(&ctx, "state")?.filter(|state| !state.is_empty());
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 100, 500)?;
    open_broker(&ctx, broker).await?;
    let query = Select::new(ACCRUALS).only("t.broker_id =", Some(broker)).only("t.state =", state);
    answer::<CommissionAccrualResponse>(&ctx, query, "t.created_at DESC, t.id", page.limit, page.offset).await
}

#[derive(FromRow)]
struct Totals {
    currency: String,
    credit_total: Money,
    debit_total: Money,
    balance: Money,
    transaction_count: i64,
    unreconciled_count: i64,
}

#[derive(Serialize)]
struct Balance<'a> {
    escrow_account_id: &'a str,
    currency: String,
    as_of_date: Option<&'a str>,
    credit_total: Money,
    debit_total: Money,
    balance: Money,
    transaction_count: i64,
    unreconciled_count: i64,
}

async fn balance(ctx: Ctx, user: Principal) -> Outcome {
    let account = ctx.id("account_id")?;
    let day = ask::day(&ctx, "as_of_date")?.and(ctx.query("as_of_date"));
    allowed(&ctx, &user, of::ESCROW_ACCOUNT, account).await?;
    let totals: Totals = sqlx::query_as(BALANCE).bind(account).bind(day).fetch_one(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Balance {
        escrow_account_id: account,
        currency: totals.currency,
        as_of_date: day,
        credit_total: totals.credit_total,
        debit_total: totals.debit_total,
        balance: totals.balance,
        transaction_count: totals.transaction_count,
        unreconciled_count: totals.unreconciled_count,
    })
}

async fn list_transactions(ctx: Ctx, user: Principal) -> Outcome {
    let account = wanted(&ctx, "escrow_account_id")?;
    let unreconciled = ask::flag(&ctx, "unreconciled_only")?.unwrap_or(false);
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 200, 500)?;
    allowed(&ctx, &user, of::ESCROW_ACCOUNT, account).await?;
    let rows: Vec<EscrowTransactionResponse> = if unreconciled {
        under(&ctx, UNRECONCILED, account).await?
    } else {
        sqlx::query_as(TRANSACTIONS)
            .bind(account)
            .bind(page.limit)
            .bind(page.offset)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?
    };
    Reply::json(&rows)
}
