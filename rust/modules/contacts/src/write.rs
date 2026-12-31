//! A new contact and a contact put away. Both are kept in the audit log, and Python publishes no
//! event.

use http::StatusCode;
use oe_core::{
    Audit, Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Written,
    body::{flag, id, list, one_of, record, stripped},
    json::dumps,
    new_id,
    stored::{self, failed},
};
use serde_json::{Map, Value};

use crate::{Contact, ONE};

const SILENT: (History, Events) =
    (History::Silent("the audit entry is its history"), Events::Silent("Python publishes none"));

/// `CONTACT_TYPES`.
const TYPES: [&str; 9] =
    ["client", "subcontractor", "contractor", "supplier", "consultant", "authority", "internal", "lead", "customer"];

/// The optional texts, each with its longest length.
const TEXTS: [(&str, usize); 14] = [
    ("first_name", 255),
    ("last_name", 255),
    ("company_name", 255),
    ("legal_name", 255),
    ("vat_number", 50),
    ("tax_office", 100),
    ("country_code", 2),
    ("primary_phone", 50),
    ("website", 500),
    ("qualified_until", 20),
    ("payment_terms_days", 10),
    ("currency_code", 10),
    ("notes", 5000),
    ("primary_email", 255),
];

pub struct New {
    contact_type: String,
    is_platform_user: bool,
    user_id: Option<String>,
    party_kind: Option<String>,
    prequalification_status: Option<String>,
    /// In the order of [`TEXTS`].
    texts: [Option<String>; 14],
    address: Option<Map<String, Value>>,
    billing_address: Option<Map<String, Value>>,
    name_translations: Option<Map<String, Value>>,
    certifications: Vec<Value>,
    insurance: Vec<Value>,
    metadata: Map<String, Value>,
}

fn item(value: &Value) -> Option<Value> {
    stored::alike(value).then(|| value.clone())
}

/// `^[^@\s]+@[^@\s]+\.[^@\s]+$`, for addresses both sides lower alike.
fn email(text: &str) -> bool {
    let Some((local, domain)) = text.split_once('@') else { return false };
    let dotted = domain.char_indices().any(|(at, c)| c == '.' && at > 0 && at + 1 < domain.len());
    text.is_ascii() && !text.chars().any(char::is_whitespace) && !local.is_empty() && !domain.contains('@') && dotted
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut texts: [Option<String>; 14] = Default::default();
        for (slot, (name, most)) in texts.iter_mut().zip(TEXTS) {
            *slot = fields.get(name, stripped(0, most))?.optional();
        }
        if let Some(address) = &mut texts[13] {
            if !email(address) {
                return Err(Stop::Forward("an address Python refuses or lowers its own way"));
            }
            address.make_ascii_lowercase();
        }
        // A pattern is matched against the stripped text.
        let contact_type = fields.get("contact_type", stripped(1, 50))?.required()?;
        let status = fields.get("prequalification_status", stripped(1, 50))?.optional();
        if !TYPES.contains(&contact_type.as_str())
            || status.as_deref().is_some_and(|s| !["pending", "approved", "rejected", "expired"].contains(&s))
        {
            return Err(Stop::Forward("a word Python refuses"));
        }
        Ok(Self {
            contact_type,
            is_platform_user: fields.get("is_platform_user", flag)?.or(false)?,
            user_id: fields.get("user_id", id)?.optional(),
            party_kind: fields.get("party_kind", one_of(&["natural_person", "legal_entity"]))?.optional(),
            prequalification_status: status,
            texts,
            address: fields.get("address", record)?.optional(),
            billing_address: fields.get("billing_address", record)?.optional(),
            name_translations: fields.get("name_translations", record)?.optional(),
            certifications: fields.get("certifications", list(0, usize::MAX, item))?.or(Vec::new())?,
            insurance: fields.get("insurance", list(0, usize::MAX, item))?.or(Vec::new())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

/// A JSON column that was given nothing holds the JSON `null`.
fn column(value: Option<Map<String, Value>>) -> String {
    value.map_or_else(|| "null".to_owned(), |fields| dumps(&Value::Object(fields)))
}

/// `_safe_label`: the company, or else the initials.
fn label(texts: &[Option<String>; 14]) -> String {
    if let Some(company) = texts[2].as_ref().filter(|name| !name.is_empty()) {
        return company.clone();
    }
    let initials: String = texts[..2].iter().flatten().filter_map(|name| name.chars().next()).collect();
    format!("<person:{}>", if initials.is_empty() { "?" } else { &initials })
}

pub async fn create(_: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    if let Some(address) = new.texts[13].as_ref().filter(|address| !address.is_empty()) {
        // The first active one, over the whole address book.
        let taken: Option<(String, bool)> = sqlx::query_as(
            "SELECT id::text, is_active FROM oe_contacts_contact WHERE primary_email = $1 \
             ORDER BY is_active DESC, created_at DESC LIMIT 1",
        )
        .bind(address)
        .fetch_optional(change.db())
        .await?;
        if let Some((other, true)) = taken {
            let detail = format!("A contact with email '{address}' already exists (id={other}).");
            return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
        }
    }
    let details = [
        ("label".to_owned(), Value::from(label(&new.texts))),
        ("contact_type".to_owned(), Value::from(new.contact_type.as_str())),
    ]
    .into_iter()
    .collect();
    let contact = new_id();
    let mut insert = sqlx::query(
        "INSERT INTO oe_contacts_contact (id, created_at, updated_at, first_name, last_name, company_name, \
         legal_name, vat_number, tax_office, country_code, primary_phone, website, qualified_until, \
         payment_terms_days, currency_code, notes, primary_email, contact_type, is_platform_user, user_id, \
         party_kind, prequalification_status, address, billing_address, name_translations, certifications, \
         insurance, metadata, tenant_id, created_by, is_active, module_tags, custom_properties) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18, $19, $20, \
         $21::text::json, $22::text::json, $23::text::json, $24::text::json, $25::text::json, $26::text::json, \
         $27, $27, true, '[]'::json, '{}'::json FROM clock_timestamp() t",
    )
    .bind(&contact);
    for text in &new.texts {
        insert = insert.bind(text);
    }
    insert
        .bind(&new.contact_type)
        .bind(new.is_platform_user)
        .bind(&new.user_id)
        .bind(&new.party_kind)
        .bind(&new.prequalification_status)
        .bind(column(new.address.clone()))
        .bind(column(new.billing_address.clone()))
        .bind(column(new.name_translations.clone()))
        .bind(dumps(&Value::Array(new.certifications.clone())))
        .bind(dumps(&Value::Array(new.insurance.clone())))
        .bind(dumps(&Value::Object(new.metadata.clone())))
        .bind(&user.id)
        .execute(change.db())
        .await?;
    change
        .audit(&Audit {
            action: "create",
            entity_type: "contact",
            entity_id: Some(contact.clone()),
            user_id: Some(user.id.clone()),
            ip_address: None,
            details,
        })
        .await?;
    let row: Contact = sqlx::query_as(ONE).bind(&contact).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?
        .ordered_as(&new.address)?
        .ordered_as(&new.billing_address)?
        .ordered_as(&new.certifications)?
        .ordered_as(&new.insurance)?
        .ordered_as(&new.metadata)?
        .ordered_as(&new.name_translations)?
        .created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let contact = ctx.id("contact_id")?;
    let found: Option<(Option<String>, Option<String>)> =
        sqlx::query_as("SELECT tenant_id::text, created_by::text FROM oe_contacts_contact WHERE id = $1 FOR UPDATE")
            .bind(contact)
            .fetch_optional(change.db())
            .await?;
    let Some((tenant, author)) = found else {
        let detail = format!("Contact {contact} not found");
        return Err(Refusal::new(StatusCode::NOT_FOUND, detail).into());
    };
    if !user.is_admin() && tenant.or(author).as_deref() != Some(user.id.as_str()) {
        return Err(Refusal::new(StatusCode::FORBIDDEN, "Access denied: you do not own this contact").into());
    }
    sqlx::query("UPDATE oe_contacts_contact SET is_active = false, updated_at = clock_timestamp() WHERE id = $1")
        .bind(contact)
        .execute(change.db())
        .await?;
    change
        .audit(&Audit {
            action: "delete",
            entity_type: "contact",
            entity_id: Some(contact.to_owned()),
            user_id: Some(user.id.clone()),
            ip_address: None,
            details: Map::new(),
        })
        .await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}
