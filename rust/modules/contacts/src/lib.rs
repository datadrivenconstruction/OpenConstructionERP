//! The address book: listing, search, one company's people, one contact, figures and tags, adding
//! a contact and putting one away.
//! Everybody but an admin sees their own contacts only.

mod parties;
mod write;

use std::collections::BTreeMap;

mod left;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::{Serialize, Serializer};
use serde_json::{Value, json};
use sqlx::{FromRow, Postgres, QueryBuilder};

const SEES: &str = "the handler narrows the answer to the caller and checks a project named in the query";

#[must_use]
pub fn module() -> Module {
    let read = Access::NoProject { permission: Some("contacts.read"), reason: SEES };
    let create = Access::Permission("contacts.create");
    let remove = Access::NoProject {
        permission: Some("contacts.delete"),
        reason: "the handler lets the owner of the contact and an admin in",
    };
    let deciding = Access::NoProject {
        permission: Some("contacts.update"),
        reason: "the handler narrows to the reviews of the caller's own contacts",
    };
    let module = Module::new("contacts")
        .write_body("create_contact", Method::POST, "/api/v1/contacts/", create, State::On, write::create)
        .write("delete_contact", Method::DELETE, "/api/v1/contacts/{contact_id}", remove, State::On, write::delete)
        .write(
            "reject_party_review",
            Method::POST,
            "/api/v1/contacts/parties/review/{review_id}/reject/",
            deciding,
            State::On,
            left::reject_review,
        )
        .get("list", "/api/v1/contacts/", read, State::On, list)
        .reading(|ctx| Asked::of_list(ctx).map(drop))
        .get("search", "/api/v1/contacts/search/", read, State::On, search)
        .reading(|ctx| Asked::of_search(ctx).map(drop))
        .get("by_company", "/api/v1/contacts/by-company/", read, State::On, by_company)
        .reading(|ctx| company(ctx).map(drop))
        .get("stats", "/api/v1/contacts/stats/", read, State::On, stats)
        .reading(|ctx| ask::id(ctx, "project_id").map(drop))
        .get("tags", "/api/v1/contacts/tags/", read, State::On, tags)
        .reading(|ctx| facet_limit(ctx).map(drop))
        .get("contact", "/api/v1/contacts/{contact_id}", read, State::On, contact);
    parties::declare(module, read)
}

#[derive(Serialize, FromRow)]
struct Contact {
    id: Id,
    contact_type: String,
    is_platform_user: bool,
    user_id: Option<Id>,
    first_name: Option<String>,
    last_name: Option<String>,
    company_name: Option<String>,
    legal_name: Option<String>,
    party_kind: Option<String>,
    vat_number: Option<String>,
    tax_office: Option<String>,
    country_code: Option<String>,
    address: Option<Stored<Option<Record>>>,
    billing_address: Option<Stored<Option<Record>>>,
    primary_email: Option<String>,
    primary_phone: Option<String>,
    website: Option<String>,
    certifications: Stored<Vec<Value>>,
    insurance: Stored<Vec<Value>>,
    prequalification_status: Option<String>,
    qualified_until: Option<String>,
    payment_terms_days: Option<String>,
    currency_code: Option<String>,
    name_translations: Option<Stored<Option<Record>>>,
    notes: Option<String>,
    is_active: bool,
    created_by: Option<String>,
    metadata: Stored<Record>,
    module_tags: Stored<Vec<String>>,
    custom_properties: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! contact_rows {
    ($rest:expr) => {
        concat!(
            "SELECT c.id, c.contact_type, c.is_platform_user, c.user_id, c.first_name, c.last_name, ",
            "c.company_name, c.legal_name, c.party_kind, c.vat_number, c.tax_office, c.country_code, ",
            "c.address::text AS address, c.billing_address::text AS billing_address, c.primary_email, ",
            "c.primary_phone, c.website, c.certifications::text AS certifications, c.insurance::text AS insurance, ",
            "c.prequalification_status, c.qualified_until, c.payment_terms_days, c.currency_code, ",
            "c.name_translations::text AS name_translations, c.notes, c.is_active, c.created_by, ",
            "c.metadata::text AS metadata, c.module_tags::text AS module_tags, ",
            "c.custom_properties::text AS custom_properties, ",
            moment!("c.created_at"),
            " AS created_at, ",
            moment!("c.updated_at"),
            " AS updated_at FROM oe_contacts_contact c",
            $rest
        )
    };
}

const ROWS: &str = contact_rows!("");
const ONE: &str = contact_rows!(" WHERE c.id = $1");
const COUNT: &str = "SELECT count(*) FROM oe_contacts_contact c";

/// Whose contacts the caller sees; an admin sees every one.
fn owner(user: &Principal) -> Option<&str> {
    (user.role != "admin").then_some(user.id.as_str())
}

/// The conditions a list is narrowed by.
#[derive(Default)]
struct Asked<'a> {
    active: bool,
    contact_type: Option<&'a str>,
    country: Option<&'a str>,
    project: Option<&'a str>,
    search: Option<String>,
    companies_only: bool,
    company: Option<String>,
    order: &'static str,
    limit: i64,
    offset: i64,
}

/// The order Python gives: an unknown field means newest first, whatever the direction.
fn order_of(field: Option<&str>, ascending: bool) -> Result<&'static str, Stop> {
    let pair = match field.unwrap_or("") {
        "" => return Ok("c.created_at DESC"),
        "name" | "company_name" => ("c.company_name ASC", "c.company_name DESC"),
        "email" | "primary_email" => ("c.primary_email ASC", "c.primary_email DESC"),
        "created_at" => ("c.created_at ASC", "c.created_at DESC"),
        "updated_at" => ("c.updated_at ASC", "c.updated_at DESC"),
        "first_name" => ("c.first_name ASC", "c.first_name DESC"),
        "last_name" => ("c.last_name ASC", "c.last_name DESC"),
        "country_code" => ("c.country_code ASC", "c.country_code DESC"),
        "contact_type" => ("c.contact_type ASC", "c.contact_type DESC"),
        _ => return Err(Stop::Forward("a sort field Python resolves on its model")),
    };
    Ok(if ascending { pair.0 } else { pair.1 })
}

impl<'a> Asked<'a> {
    fn of_list(ctx: &'a Ctx) -> Result<Self, Stop> {
        if ctx.query("cursor").is_some() || ctx.query("tag").is_some() {
            return Err(Stop::Forward("a cursor or a tag filter is Python's"));
        }
        let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 500)?;
        let ascending = ask::one_of(ctx, "sort_order", &["asc", "desc"])? == Some("asc");
        Ok(Self {
            active: ask::flag(ctx, "is_active")?.unwrap_or(true),
            contact_type: ctx.query("contact_type"),
            country: ctx.query("country_code"),
            project: ask::id(ctx, "project_id")?,
            order: order_of(ctx.query("sort_by"), ascending)?,
            limit: page.limit,
            offset: page.offset,
            ..Self::default()
        })
    }

    fn of_search(ctx: &'a Ctx) -> Result<Self, Stop> {
        let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?;
        let word = ask::required(ask::text(ctx, "q", 1, 200)?)?;
        Ok(Self {
            active: ask::flag(ctx, "is_active")?.unwrap_or(true),
            contact_type: ctx.query("contact_type"),
            search: Some(format!("%{word}%")),
            companies_only: ask::flag(ctx, "companies_only")?.unwrap_or(false),
            order: "c.created_at DESC",
            limit: page.limit,
            offset: page.offset,
            ..Self::default()
        })
    }

    fn narrow(&self, sql: &mut QueryBuilder<Postgres>, owner: Option<&str>) {
        sql.push(" WHERE c.is_active = ").push_bind(self.active);
        if let Some(project) = self.project {
            sql.push(" AND c.metadata->>'project_id' = ").push_bind(project.to_owned());
        }
        if let Some(kind) = self.contact_type {
            sql.push(" AND c.contact_type = ").push_bind(kind.to_owned());
        }
        if let Some(country) = self.country {
            sql.push(" AND c.country_code = ").push_bind(country.to_owned());
        }
        if let Some(owner) = owner {
            mine(sql, owner);
        }
        if let Some(term) = &self.search {
            sql.push(" AND (c.first_name ILIKE ").push_bind(term.clone());
            sql.push(" OR c.last_name ILIKE ").push_bind(term.clone());
            sql.push(" OR c.company_name ILIKE ").push_bind(term.clone());
            sql.push(" OR c.primary_email ILIKE ").push_bind(term.clone()).push(")");
        }
        if self.companies_only {
            sql.push(
                " AND trim(coalesce(c.company_name, '')) != '' \
                 AND (c.party_kind IS NULL OR c.party_kind != 'natural_person')",
            );
        }
        if let Some(company) = &self.company {
            sql.push(" AND lower(c.company_name) = ").push_bind(company.clone());
        }
    }
}

fn mine(sql: &mut QueryBuilder<Postgres>, owner: &str) {
    sql.push(" AND (c.tenant_id = ").push_bind(owner.to_owned());
    sql.push(" OR c.created_by = ").push_bind(owner.to_owned()).push(")");
}

#[derive(Serialize)]
struct Page {
    items: Vec<Contact>,
    total: i64,
    offset: i64,
    limit: i64,
    next_cursor: Option<String>,
}

async fn page(ctx: &Ctx, user: &Principal, asked: &Asked<'_>) -> Outcome {
    let owner = owner(user);
    let mut count = QueryBuilder::<Postgres>::new(COUNT);
    asked.narrow(&mut count, owner);
    let total: i64 = count.build_query_scalar().fetch_one(&ctx.pool).await.map_err(failed)?;
    let mut rows = QueryBuilder::<Postgres>::new(ROWS);
    asked.narrow(&mut rows, owner);
    rows.push(" ORDER BY ").push(asked.order);
    rows.push(" LIMIT ").push_bind(asked.limit).push(" OFFSET ").push_bind(asked.offset);
    let items: Vec<Contact> = rows.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Page { items, total, offset: asked.offset, limit: asked.limit, next_cursor: None })
}

async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let asked = Asked::of_list(&ctx)?;
    if let Some(project) = asked.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    page(&ctx, &user, &asked).await
}

async fn search(ctx: Ctx, user: Principal) -> Outcome {
    page(&ctx, &user, &Asked::of_search(&ctx)?).await
}

fn company(ctx: &Ctx) -> Result<Asked<'_>, Stop> {
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?;
    let name = ask::required(ask::text(ctx, "company_name", 1, 255)?)?;
    Ok(Asked {
        active: true,
        company: Some(name.to_lowercase()),
        order: "c.last_name ASC",
        limit: page.limit,
        offset: page.offset,
        ..Asked::default()
    })
}

async fn by_company(ctx: Ctx, user: Principal) -> Outcome {
    page(&ctx, &user, &company(&ctx)?).await
}

async fn contact(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Contact> =
        sqlx::query_as(ONE).bind(ctx.id("contact_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python words this refusal"))?;
    // Somebody else's contact is refused in Python's words.
    if let Some(caller) = owner(&user) {
        let tenant: Option<String> = sqlx::query_scalar("SELECT tenant_id FROM oe_contacts_contact WHERE id = $1")
            .bind(&row.id.0)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
        if tenant.as_deref().or(row.created_by.as_deref()) != Some(caller) {
            return Err(Stop::Forward("Python words this refusal"));
        }
    }
    Reply::json(&row)
}

/// Keys in the order the database gave them.
struct Counts(Vec<(String, i64)>);

impl Serialize for Counts {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_map(self.0.iter().map(|(name, count)| (name, count)))
    }
}

#[derive(Serialize)]
struct Stats {
    total: i64,
    by_type: Counts,
    by_country_top10: Counts,
    with_expiring_prequalification: i64,
}

async fn stats(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let owner = owner(&user);
    let scoped = |start: &str, more: &str| {
        let mut sql = QueryBuilder::<Postgres>::new(start);
        sql.push(" WHERE c.is_active").push(more);
        if let Some(owner) = owner {
            mine(&mut sql, owner);
        }
        if let Some(project) = project {
            sql.push(" AND c.metadata->>'project_id' = ").push_bind(project.to_owned());
        }
        sql
    };
    let total: i64 = scoped(COUNT, "").build_query_scalar().fetch_one(&ctx.pool).await.map_err(failed)?;
    let mut types = scoped("SELECT c.contact_type, count(*) FROM oe_contacts_contact c", "");
    types.push(" GROUP BY c.contact_type");
    let by_type: Vec<(String, i64)> = types.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut countries =
        scoped("SELECT c.country_code, count(*) FROM oe_contacts_contact c", " AND c.country_code IS NOT NULL");
    countries.push(" GROUP BY c.country_code ORDER BY count(*) DESC LIMIT 10");
    let by_country: Vec<(String, i64)> = countries.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    let expiring: i64 = scoped(COUNT, " AND c.prequalification_status = 'approved' AND c.qualified_until IS NOT NULL")
        .build_query_scalar()
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Stats {
        total,
        by_type: Counts(by_type),
        by_country_top10: Counts(by_country),
        with_expiring_prequalification: expiring,
    })
}

fn facet_limit(ctx: &Ctx) -> Result<usize, Stop> {
    let page = PageQuery::read(ctx.query("limit"), None, 60, 200)?;
    usize::try_from(page.limit).map_err(|_| Stop::Forward("a limit Python refuses"))
}

/// How often each tag is used, the most used first and then by name.
async fn tags(ctx: Ctx, user: Principal) -> Outcome {
    let limit = facet_limit(&ctx)?;
    let mut sql = QueryBuilder::<Postgres>::new(
        "SELECT (c.metadata->'tags')::text FROM oe_contacts_contact c WHERE c.is_active \
         AND json_typeof(c.metadata::json->'tags') = 'array'",
    );
    if let Some(owner) = owner(&user) {
        mine(&mut sql, owner);
    }
    let rows: Vec<String> = sql.build_query_scalar().fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut counts: BTreeMap<String, i64> = BTreeMap::new();
    for row in rows {
        let tags: Vec<Value> = serde_json::from_str(&row).map_err(|_| Stop::Forward("tags Python reads itself"))?;
        for tag in tags {
            if let Value::String(tag) = tag
                && !tag.is_empty()
            {
                *counts.entry(tag).or_default() += 1;
            }
        }
    }
    let mut facets: Vec<(String, i64)> = counts.into_iter().collect();
    facets.sort_by_key(|&(_, count)| std::cmp::Reverse(count));
    facets.truncate(limit);
    let items: Vec<Value> = facets.into_iter().map(|(tag, count)| json!({"tag": tag, "count": count})).collect();
    Reply::json(&json!({ "items": items }))
}
