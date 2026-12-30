//! The contacts of an account and the hierarchy of accounts.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    stored::{Id, failed},
    text,
};
use serde::Serialize;
use sqlx::FromRow;

#[derive(FromRow)]
struct Linked {
    contact_id: Id,
    role: String,
    is_primary: bool,
    first_name: Option<String>,
    last_name: Option<String>,
    company_name: Option<String>,
    email: Option<String>,
    phone: Option<String>,
}

#[derive(Serialize)]
pub(crate) struct Contact {
    account_id: String,
    contact_id: Id,
    role: String,
    is_primary: bool,
    display_name: String,
    email: Option<String>,
    phone: Option<String>,
}

#[derive(Serialize)]
struct Contacts {
    items: Vec<Contact>,
    total: usize,
    offset: i64,
    limit: i64,
}

fn contact(account: &str, row: Linked) -> Contact {
    let parts = [row.first_name, row.last_name];
    let joined: Vec<String> = parts.into_iter().flatten().filter(|part| !part.is_empty()).collect();
    let name = text::py_strip(&joined.join(" ")).to_owned();
    let display_name = [Some(name), row.company_name, row.email.clone()]
        .into_iter()
        .flatten()
        .find(|name| !name.is_empty())
        .unwrap_or_default();
    Contact {
        account_id: account.to_owned(),
        contact_id: row.contact_id,
        role: row.role,
        is_primary: row.is_primary,
        display_name,
        email: row.email,
        phone: row.phone,
    }
}

/// The contacts linked to an account, the primary one first.
pub(crate) async fn linked<'e>(
    db: impl sqlx::Executor<'e, Database = sqlx::Postgres>,
    account: &str,
) -> Result<Vec<Contact>, Stop> {
    let rows: Vec<Linked> = sqlx::query_as(
        "SELECT l.contact_id, l.role, l.is_primary, c.first_name, c.last_name, c.company_name, \
         c.primary_email AS email, c.primary_phone AS phone \
         FROM oe_crm_account_contact l JOIN oe_contacts_contact c ON c.id = l.contact_id \
         WHERE l.account_id = $1 ORDER BY l.is_primary DESC, l.created_at",
    )
    .bind(account)
    .fetch_all(db)
    .await
    .map_err(failed)?;
    Ok(rows.into_iter().map(|row| contact(account, row)).collect())
}

pub(crate) async fn account_contacts(ctx: Ctx, _: Principal) -> Outcome {
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(50);
    let account = ctx.id("account_id")?;
    let known: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_crm_account WHERE id = $1")
        .bind(account)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    if known.is_none() {
        return Err(Stop::Forward("no such account"));
    }
    let rows = linked(&ctx.pool, account).await?;
    let total = rows.len();
    let skipped = usize::try_from(offset).unwrap_or(usize::MAX);
    let taken = usize::try_from(limit).unwrap_or(usize::MAX);
    let items = rows.into_iter().skip(skipped).take(taken).collect();
    Reply::json(&Contacts { items, total, offset, limit })
}

#[derive(FromRow)]
struct Account {
    id: Id,
    parent_account_id: Option<Id>,
    name: String,
    role: String,
    status: String,
    industry: Option<String>,
    country: Option<String>,
}

#[derive(Serialize)]
struct Node<'a> {
    id: &'a str,
    name: &'a str,
    role: &'a str,
    status: &'a str,
    industry: Option<&'a str>,
    country: Option<&'a str>,
    children: Vec<Node<'a>>,
}

type Children<'a> = HashMap<&'a str, Vec<&'a Account>>;

/// A hierarchy deeper than this is a loop reached from the account asked for.
fn node<'a>(account: &'a Account, children: &Children<'a>, depth: u32) -> Result<Node<'a>, Stop> {
    if depth > 100 {
        return Err(Stop::Forward("a hierarchy too deep to follow"));
    }
    let below = children.get(account.id.0.as_str()).map_or(&[][..], Vec::as_slice);
    Ok(Node {
        id: &account.id.0,
        name: &account.name,
        role: &account.role,
        status: &account.status,
        industry: account.industry.as_deref(),
        country: account.country.as_deref(),
        children: below.iter().map(|child| node(child, children, depth + 1)).collect::<Result<_, _>>()?,
    })
}

pub(crate) async fn account_tree(ctx: Ctx, _: Principal) -> Outcome {
    let root = ask::id(&ctx, "root_id")?;
    let rows: Vec<Account> = sqlx::query_as(
        "SELECT t.id, t.parent_account_id, t.name, t.role, t.status, t.industry, t.country \
         FROM oe_crm_account t ORDER BY t.name LIMIT 10000",
    )
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut children = Children::new();
    for account in &rows {
        if let Some(parent) = &account.parent_account_id {
            children.entry(parent.0.as_str()).or_default().push(account);
        }
    }
    let known: HashSet<&str> = rows.iter().map(|account| account.id.0.as_str()).collect();
    let tree: Vec<Node> = rows
        .iter()
        .filter(|account| match root {
            Some(root) => account.id.0 == root,
            None => account.parent_account_id.as_ref().is_none_or(|parent| !known.contains(parent.0.as_str())),
        })
        .map(|account| node(account, &children, 0))
        .collect::<Result<_, _>>()?;
    Reply::json(&tree)
}
