//! The contact book, as other modules write to it: `contacts/bridge.py`.

use serde_json::Value;

use crate::{
    Change, Stop, Update, json, new_id,
    stored::{Id, failed},
    text::py_strip,
};

/// The address as contacts are matched by it. Beyond ASCII the database may fold it otherwise.
pub fn address(email: &str) -> Result<String, Stop> {
    let bare = py_strip(email);
    if bare.is_ascii() { Ok(bare.to_ascii_lowercase()) } else { Err(Stop::Forward("an address beyond ASCII")) }
}

/// The first names and the last one: `_split_full_name` of the contacts bridge.
pub fn split_name(full: &str) -> (Option<String>, Option<String>) {
    let parts: Vec<&str> = full.split_whitespace().collect();
    match parts.split_last() {
        None => (None, None),
        Some((only, [])) => (Some((*only).to_owned()), None),
        Some((last, rest)) => (Some(rest.join(" ")), Some((*last).to_owned())),
    }
}

#[derive(sqlx::FromRow)]
pub struct Contact {
    pub primary_email: Option<String>,
    pub primary_phone: Option<String>,
    pub first_name: Option<String>,
    pub last_name: Option<String>,
    module_tags: String,
}

const CONTACT: &str = "SELECT primary_email, primary_phone, first_name, last_name, \
     module_tags::text AS module_tags FROM oe_contacts_contact WHERE id = $1 FOR UPDATE";

/// The row, locked.
pub async fn contact_at(change: &mut Change, id: &str) -> Result<Option<Contact>, Stop> {
    sqlx::query_as(CONTACT).bind(id).fetch_optional(change.db()).await.map_err(failed)
}

fn blank(value: Option<&String>) -> bool {
    value.is_none_or(String::is_empty)
}

/// `ensure_contact_for_person`: the contact of this address among those of the caller, or a new one.
pub async fn contact_for(
    change: &mut Change,
    name: &str,
    email: &str,
    phone: Option<&str>,
    caller: &str,
    (kind, tag, party): (&'static str, &'static str, Option<&'static str>),
) -> Result<String, Stop> {
    let email = address(email)?;
    let phone = phone.filter(|phone| !phone.is_empty());
    let found: Option<Id> = if email.is_empty() {
        None
    } else {
        sqlx::query_scalar(
            "SELECT id FROM oe_contacts_contact WHERE lower(primary_email) = $1 AND is_active \
             AND (tenant_id = $2 OR created_by = $2) ORDER BY created_at DESC LIMIT 1",
        )
        .bind(&email)
        .bind(caller)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
    };
    let (first, last) = split_name(name);
    let Some(found) = found else {
        let id = new_id();
        let tags = json::dumps(&Value::Array(vec![Value::String(tag.to_owned())]));
        sqlx::query(
            "INSERT INTO oe_contacts_contact (id, created_at, updated_at, contact_type, is_platform_user, \
             first_name, last_name, primary_email, primary_phone, certifications, insurance, is_active, \
             module_tags, custom_properties, tenant_id, created_by, metadata) \
             SELECT $1, t, t, $8, FALSE, $2, $3, $4, $5, '[]'::json, '[]'::json, TRUE, $6::text::json, \
             '{}'::json, $7, $7, '{}'::json FROM clock_timestamp() t",
        )
        .bind(&id)
        .bind(first)
        .bind(last)
        .bind((!email.is_empty()).then_some(email))
        .bind(phone)
        .bind(tags)
        .bind(caller)
        .bind(kind)
        .execute(change.db())
        .await?;
        // Python writes the kind after the row itself.
        if let Some(party) = party {
            let mut update = Update::new("oe_contacts_contact");
            update.put("party_kind", party.to_owned(), "");
            update.run(&id, change.db()).await?;
        }
        return Ok(id);
    };
    let contact = contact_at(change, &found.0).await?.ok_or(Stop::Forward("a contact that was just removed"))?;
    let mut update = Update::new("oe_contacts_contact");
    let tags: Option<Vec<String>> =
        serde_json::from_str(&contact.module_tags).map_err(|_| Stop::Forward("tags that are no list of texts"))?;
    let mut tags = tags.unwrap_or_default();
    if !tags.iter().any(|known| known == tag) {
        tags.push(tag.to_owned());
        let tags = Value::Array(tags.into_iter().map(Value::String).collect());
        update.put("module_tags", json::dumps(&tags), "::text::json");
    }
    if blank(contact.first_name.as_ref()) && blank(contact.last_name.as_ref()) && !name.is_empty() {
        update.set("first_name", &contact.first_name, first);
        update.set("last_name", &contact.last_name, last);
    }
    if let Some(phone) = phone.filter(|_| blank(contact.primary_phone.as_ref())) {
        update.put("primary_phone", phone.to_owned(), "");
    }
    update.run(&found.0, change.db()).await?;
    Ok(found.0)
}
