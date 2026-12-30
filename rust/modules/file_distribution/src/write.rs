//! Changes of the caller's distribution lists, their members and subscriptions.
//!
//! Python keeps no history of these and publishes no event. Every refusal is left to Python.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Update, Written,
    body::text,
    moment, new_id, projects,
    stored::{Id, failed},
};
use serde_json::Value;

use crate::{List, MEMBERS, Member};

const MISSING: Stop = Stop::Forward("Python words this refusal");

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python logs no activity for these"), Events::Silent("and publishes no event"))
}

/// An `EmailStr` that the validator of Python surely takes as it is. Anything else is left to it.
fn email(value: &Value) -> Option<String> {
    let address = value.as_str()?;
    let (name, domain) = address.split_once('@')?;
    let dotted = |part: &str, more: &[u8]| {
        part.split('.').all(|word| {
            !word.is_empty() && word.bytes().all(|byte| byte.is_ascii_alphanumeric() || more.contains(&byte))
        })
    };
    let (_, top) = domain.rsplit_once('.')?;
    // Names reserved for special use are refused.
    let reserved = ["arpa", "invalid", "local", "localhost", "onion", "test"];
    let plain = name.len() <= 64
        && address.len() <= 254
        && dotted(name, b"_%+-")
        && dotted(domain, b"-")
        && domain.split('.').all(|label| {
            label.len() <= 63 && !label.starts_with('-') && !label.ends_with('-') && label.get(2..4) != Some("--")
        })
        && top.bytes().all(|byte| byte.is_ascii_alphabetic())
        && !reserved.contains(&top.to_ascii_lowercase().as_str());
    plain.then(|| address.to_ascii_lowercase())
}

/// The list in the path, locked, when the caller owns it.
async fn own_list(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<String, Stop> {
    let list_id = ctx.id("list_id")?.to_owned();
    let found: Option<Id> =
        sqlx::query_scalar("SELECT id FROM oe_file_distribution_list WHERE id = $1 AND owner_id = $2 FOR UPDATE")
            .bind(&list_id)
            .bind(&user.id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    found.ok_or(MISSING)?;
    Ok(list_id)
}

/// `DistributionListUpdate`. A `null` name or `is_shared` breaks a constraint, which Python answers.
pub(crate) struct ListChange {
    name: Option<String>,
    description: Option<Option<String>>,
    is_shared: Option<bool>,
}

impl Input for ListChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let name = fields.get("name", text(1, 128))?.sent();
        let is_shared = fields.get("is_shared", oe_core::body::flag)?.sent();
        if name == Some(None) || is_shared == Some(None) {
            return Err(MISSING);
        }
        Ok(Self {
            name: name.flatten(),
            description: fields.get("description", text(0, 2000))?.sent(),
            is_shared: is_shared.flatten(),
        })
    }
}

const ONE_LIST: &str = concat!(
    "SELECT t.id, t.owner_id, t.project_id, t.name, t.description, t.is_shared, ",
    moment!("t.created_at"),
    " AS created_at, ",
    moment!("t.updated_at"),
    " AS updated_at, t.owner_id = $2 AS is_own FROM oe_file_distribution_list t WHERE t.id = $1"
);

async fn shown(change: &mut Change, list_id: &str, user: &Principal) -> Result<List, Stop> {
    let mut list: List =
        sqlx::query_as(ONE_LIST).bind(list_id).bind(&user.id).fetch_one(change.db()).await.map_err(failed)?;
    list.members = sqlx::query_as(MEMBERS).bind(vec![list_id]).fetch_all(change.db()).await.map_err(failed)?;
    Ok(list)
}

pub(crate) async fn update_distribution_list(
    ctx: Ctx,
    user: Principal,
    new: ListChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let list_id = own_list(&ctx, &user, &mut change).await?;
    let old = shown(&mut change, &list_id, &user).await?;
    let mut update = Update::new("oe_file_distribution_list");
    if let Some(name) = new.name {
        update.set("name", &old.name, name);
    }
    if let Some(description) = new.description {
        if old.description != description {
            update.put("description", description, "");
        }
    }
    if let Some(is_shared) = new.is_shared {
        update.set("is_shared", &old.is_shared, is_shared);
    }
    update.run(&list_id, change.db()).await?;
    let reply = Reply::json(&shown(&mut change, &list_id, &user).await?)?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_distribution_list(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let list_id = own_list(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_file_distribution_member WHERE list_id = $1")
        .bind(&list_id)
        .execute(change.db())
        .await?;
    sqlx::query("DELETE FROM oe_file_distribution_list WHERE id = $1").bind(&list_id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

/// `DistributionMemberCreate`.
pub(crate) struct NewMember {
    email: String,
    display_name: Option<String>,
    role: Option<String>,
}

impl Input for NewMember {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            email: fields.get("email", email)?.required()?,
            display_name: fields.get("display_name", text(0, 128))?.optional(),
            role: fields.get("role", text(0, 32))?.optional(),
        })
    }
}

const ADD_MEMBER: &str = concat!(
    "INSERT INTO oe_file_distribution_member AS m (id, list_id, email, display_name, role, created_at, updated_at) \
     SELECT $1, $2, $3, $4, $5, t, t FROM clock_timestamp() t ON CONFLICT DO NOTHING RETURNING m.id, m.list_id, \
     m.email, m.display_name, m.role, ",
    moment!("m.created_at"),
    " AS created_at"
);

pub(crate) async fn add_distribution_member(
    ctx: Ctx,
    user: Principal,
    new: NewMember,
    mut change: Change,
) -> Result<Written, Stop> {
    let list_id = own_list(&ctx, &user, &mut change).await?;
    let member: Option<Member> = sqlx::query_as(ADD_MEMBER)
        .bind(new_id())
        .bind(&list_id)
        .bind(&new.email)
        .bind(&new.display_name)
        .bind(&new.role)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    // Nothing came back: the address is on the list already.
    let member = member.ok_or(MISSING)?;
    let reply = Reply::json(&member)?.created();
    Ok(done(change, reply))
}

pub(crate) async fn remove_distribution_member(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
) -> Result<Written, Stop> {
    let list_id = own_list(&ctx, &user, &mut change).await?;
    let gone = sqlx::query("DELETE FROM oe_file_distribution_member WHERE id = $1 AND list_id = $2")
        .bind(ctx.id("member_id")?)
        .bind(&list_id)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(MISSING);
    }
    Ok(done(change, Reply::nothing()))
}

pub(crate) async fn delete_subscription(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let subscription_id = ctx.id("subscription_id")?.to_owned();
    let found: Option<(Id, Option<Id>)> = sqlx::query_as(
        "SELECT project_id, subscriber_user_id FROM oe_file_distribution_subscription WHERE id = $1 FOR UPDATE",
    )
    .bind(&subscription_id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let (project, subscriber) = found.ok_or(MISSING)?;
    projects::check(&ctx.pool, &project.0, &user, Rule::Shared).await.map_err(|_| MISSING)?;
    if subscriber.is_some_and(|subscriber| subscriber.0 != user.id) {
        return Err(MISSING);
    }
    sqlx::query("DELETE FROM oe_file_distribution_subscription WHERE id = $1")
        .bind(&subscription_id)
        .execute(change.db())
        .await?;
    Ok(done(change, Reply::nothing()))
}
