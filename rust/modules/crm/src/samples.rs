//! How many of the seeded sample accounts a removal would take, and how many it would keep.
//!
//! A row is a sample only while every text the seed composed still reads as it wrote it.

use std::collections::{BTreeMap, BTreeSet};

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, stored::failed};
use serde::{Deserialize, Serialize};
use sqlx::FromRow;

/// What the seed composes its texts from.
#[derive(Deserialize)]
struct Words {
    industries: Vec<String>,
    roles: Vec<String>,
    countries: Vec<String>,
    scopes: Vec<String>,
    subjects: BTreeMap<String, String>,
}

#[derive(FromRow)]
struct Account {
    id: String,
    name: String,
    industry: Option<String>,
    country: Option<String>,
    website: Option<String>,
    description: String,
    linked: bool,
    parent: Option<String>,
}

#[derive(FromRow)]
struct Deal {
    id: String,
    account: String,
    title: String,
    description: String,
    touched: bool,
}

#[derive(FromRow)]
struct Lead {
    id: String,
    account: Option<String>,
    name: String,
    email: Option<String>,
    touched: bool,
    deal: Option<String>,
}

#[derive(FromRow)]
struct Touch {
    account: Option<String>,
    deal: Option<String>,
    lead: Option<String>,
    kind: String,
    subject: String,
    body: String,
}

const ACCOUNTS: &str = "\
    SELECT id::text AS id, name, industry, country, website, description, \
           primary_contact_id IS NOT NULL AS linked, parent_account_id::text AS parent \
      FROM oe_crm_account";
const DEALS: &str = "\
    SELECT id::text AS id, account_id::text AS account, title, description, \
           (project_id IS NOT NULL OR primary_contact_id IS NOT NULL OR notes <> '') AS touched \
      FROM oe_crm_opportunity";
const LEADS: &str = "\
    SELECT id::text AS id, account_id::text AS account, contact_name AS name, contact_email AS email, \
           (qualification_notes <> '' OR converted_opportunity_id IS NOT NULL) AS touched, \
           converted_opportunity_id::text AS deal \
      FROM oe_crm_lead";
const TOUCHES: &str = "\
    SELECT account_id::text AS account, opportunity_id::text AS deal, lead_id::text AS lead, kind, subject, body \
      FROM oe_crm_activity";
const CONTACTS: &str = "SELECT DISTINCT account_id::text FROM oe_crm_account_contact";

/// The number at the end, of exactly `count` digits. Python's pattern also takes the digits of other
/// scripts and a line break after them.
fn number(text: &str, count: usize) -> Result<Option<&str>, Stop> {
    if text.ends_with('\n') || text.chars().any(|sign| !sign.is_ascii() && sign.is_numeric()) {
        return Err(Stop::Forward("a sample name with digits or an end that only Python's pattern takes"));
    }
    Ok((text.len() == count && text.bytes().all(|sign| sign.is_ascii_digit())).then_some(text))
}

fn starts<'t>(text: &'t str, words: &[String], end: char) -> Option<(&'t str, &'t str)> {
    words.iter().find_map(|word| {
        let rest = text.strip_prefix(word.as_str())?.strip_prefix(end)?;
        Some((&text[..word.len()], rest))
    })
}

fn is_sample_account(account: &Account, words: &Words) -> Result<bool, Stop> {
    let named = starts(&account.name, &words.industries, ' ').and_then(|(industry, rest)| {
        let (_, rest) = starts(rest, &words.roles, ' ')?;
        let (country, rest) = starts(rest, &words.countries, '-')?;
        Some((industry, country, rest))
    });
    let Some((industry, country, rest)) = named else { return Ok(false) };
    let Some(number) = number(rest, 3)? else { return Ok(false) };
    Ok(account.website == Some(format!("https://example-{number}.test"))
        && account.description == format!("{} client account, {country}", industry.to_lowercase())
        && account.industry.as_deref() == Some(industry)
        && account.country.as_deref() == Some(country))
}

fn is_sample_lead(lead: &Lead) -> Result<bool, Stop> {
    let Some(rest) = lead.name.strip_prefix("Lead Contact ") else { return Ok(false) };
    let Some(number) = number(rest, 3)? else { return Ok(false) };
    Ok(!lead.touched && lead.email == Some(format!("lead{number}@example.test")))
}

fn is_sample_deal(deal: &Deal, account: &Account, words: &Words) -> Result<bool, Stop> {
    // A sample account has both.
    let (Some(industry), Some(country)) = (&account.industry, &account.country) else { return Ok(false) };
    let named = deal.title.strip_prefix(industry.as_str()).and_then(|rest| rest.strip_prefix(' '));
    let Some((scope, rest)) = named.and_then(|rest| starts(rest, &words.scopes, ' ')) else { return Ok(false) };
    if number(rest, 4)?.is_none() {
        return Ok(false);
    }
    Ok(!deal.touched && deal.description == format!("{industry} {scope} for {} ({country}).", account.name))
}

fn is_sample_touch(touch: &Touch, scopes: &BTreeSet<&str>, words: &Words) -> bool {
    let Some(template) = words.subjects.get(&touch.kind) else { return false };
    // The kinds of the seed are lower case letters.
    let kind = touch.kind[..1].to_uppercase() + &touch.kind[1..];
    let scope = touch
        .body
        .strip_prefix(kind.as_str())
        .and_then(|rest| rest.strip_prefix(" logged against "))
        .and_then(|rest| rest.strip_suffix('.'));
    scope.is_some_and(|scope| scopes.contains(scope) && touch.subject == template.replace("{scope}", scope))
}

#[derive(Debug, Serialize, PartialEq, Eq)]
struct Found {
    accounts: usize,
    kept: usize,
}

struct Rows {
    accounts: Vec<Account>,
    deals: Vec<Deal>,
    leads: Vec<Lead>,
    touches: Vec<Touch>,
    with_contacts: Vec<String>,
}

fn counted(rows: &Rows, words: &Words) -> Result<Found, Stop> {
    let mut samples: BTreeMap<&str, &Account> = BTreeMap::new();
    for account in &rows.accounts {
        if is_sample_account(account, words)? {
            samples.insert(&account.id, account);
        }
    }
    let mut scopes: BTreeSet<&str> = words.scopes.iter().map(String::as_str).collect();
    scopes.extend(samples.values().map(|account| account.name.as_str()));
    let mut deals: BTreeSet<&str> = BTreeSet::new();
    for deal in &rows.deals {
        if let Some(account) = samples.get(deal.account.as_str())
            && is_sample_deal(deal, account, words)?
        {
            deals.insert(&deal.id);
            scopes.insert(&deal.title);
        }
    }
    let mut leads: BTreeSet<&str> = BTreeSet::new();
    for lead in &rows.leads {
        if is_sample_lead(lead)? {
            leads.insert(&lead.id);
        }
    }

    // What a person added keeps the row it hangs on, and through it the account.
    let mut used: BTreeSet<&str> = rows.with_contacts.iter().map(String::as_str).collect();
    for touch in rows.touches.iter().filter(|touch| !is_sample_touch(touch, &scopes, words)) {
        if let Some(deal) = &touch.deal {
            deals.remove(deal.as_str());
        }
        if let Some(lead) = &touch.lead {
            leads.remove(lead.as_str());
        }
        used.extend(touch.account.as_deref());
    }
    for lead in rows.leads.iter().filter(|lead| !leads.contains(lead.id.as_str())) {
        if let Some(deal) = &lead.deal {
            deals.remove(deal.as_str());
        }
        used.extend(lead.account.as_deref());
    }
    used.extend(rows.deals.iter().filter(|deal| !deals.contains(deal.id.as_str())).map(|deal| deal.account.as_str()));
    used.extend(samples.values().filter(|account| account.linked).map(|account| account.id.as_str()));

    // An account that stays keeps its parent, and that one its own.
    loop {
        let before = used.len();
        for account in &rows.accounts {
            if let Some(parent) = &account.parent
                && (used.contains(account.id.as_str()) || !samples.contains_key(account.id.as_str()))
            {
                used.insert(parent);
            }
        }
        if used.len() == before {
            break;
        }
    }
    let kept = samples.keys().filter(|id| used.contains(*id)).count();
    Ok(Found { accounts: samples.len() - kept, kept })
}

pub async fn count(ctx: Ctx, _: Principal) -> Outcome {
    let words = ctx.registry::<Words>("tables/crm_sample_words.json")?;
    let accounts: Vec<Account> = sqlx::query_as(ACCOUNTS).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut any = false;
    for account in &accounts {
        any |= is_sample_account(account, &words)?;
    }
    if !any {
        return Reply::json(&Found { accounts: 0, kept: 0 });
    }
    let rows = Rows {
        accounts,
        deals: sqlx::query_as(DEALS).fetch_all(&ctx.pool).await.map_err(failed)?,
        leads: sqlx::query_as(LEADS).fetch_all(&ctx.pool).await.map_err(failed)?,
        touches: sqlx::query_as(TOUCHES).fetch_all(&ctx.pool).await.map_err(failed)?,
        with_contacts: sqlx::query_scalar(CONTACTS).fetch_all(&ctx.pool).await.map_err(failed)?,
    };
    Reply::json(&counted(&rows, &words)?)
}
