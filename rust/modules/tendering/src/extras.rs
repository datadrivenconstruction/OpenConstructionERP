//! Adding a firm to the distribution list and replacing the drawing excerpts.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Field, Principal, Reply, Stop, Written,
    body::{self, Fields, Input},
    json::dumps,
    new_id,
    text::{is_id, py_strip},
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::{
    addenda::records,
    bill_reads::declared,
    lifecycle::is_email,
    mirror,
    packages::{self, object},
    write::{done, held, refused},
};

// ── A firm for the distribution list ──

pub(crate) struct Firm {
    company: String,
    email: String,
    subcontractor: Option<String>,
    contact: Option<String>,
}

impl Input for Firm {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let email = fields.get("email", body::stripped(1, 255))?.required()?;
        if !is_email(&email) {
            return Err(Stop::Forward("an address Python refuses"));
        }
        Ok(Self {
            company: fields.get("company_name", body::stripped(1, 255))?.required()?,
            email,
            subcontractor: fields.get("subcontractor_id", body::stripped(0, 64))?.optional(),
            contact: fields.get("contact_id", body::id)?.optional(),
        })
    }
}

pub(crate) async fn add_recipient(ctx: Ctx, user: Principal, new: Firm, mut change: Change) -> Result<Written, Stop> {
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    let mut meta = object(&package.metadata)?;
    let mut listed = records(&meta, "recipients");
    let wanted = new.email.to_lowercase();
    for entry in &listed {
        let kept = packages::recipient(entry)?;
        if py_strip(&kept.email).to_lowercase() == wanted {
            let reply = Reply::json(&kept)?.created();
            return Ok(done(change, reply));
        }
    }
    let contact: Option<String> = if let Some(contact) = &new.contact {
        let found: Option<String> = sqlx::query_scalar(
            "SELECT id FROM oe_contacts_contact WHERE id = $1 AND (tenant_id = $2 OR created_by = $2)",
        )
        .bind(contact)
        .bind(&user.id)
        .fetch_optional(change.db())
        .await?;
        Some(found.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Contact not found"))?)
    } else {
        sqlx::query_scalar(
            "SELECT id FROM oe_contacts_contact WHERE lower(primary_email) = $1 AND is_active \
             AND (tenant_id = $2 OR created_by = $2) ORDER BY created_at DESC LIMIT 1",
        )
        .bind(&wanted)
        .bind(&user.id)
        .fetch_optional(change.db())
        .await?
    };
    // A firm the directory holds is judged by Python, which may refuse to invite it.
    let subcontractor = new.subcontractor.as_deref().filter(|id| !id.is_empty());
    if subcontractor.is_some_and(|id| !is_id(id)) {
        return Err(Stop::Forward("a directory id in another form"));
    }
    let known: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_subcontractors_subcontractor \
          WHERE id::text = $1 OR (contact_id::text = $2 AND is_active))",
    )
    .bind(subcontractor)
    .bind(&contact)
    .fetch_one(change.db())
    .await?;
    if known {
        return Err(Stop::Forward("a firm of the subcontractor directory"));
    }
    let now = change.now().await?.replace('Z', "+00:00");
    let entry = json!({
        "id": new_id(),
        "company_name": new.company,
        "email": new.email,
        "subcontractor_id": new.subcontractor,
        "contact_id": contact,
        "status": "pending",
        "sent_at": null,
        "last_error": null,
        "created_at": now,
    });
    let entry = entry.as_object().cloned().unwrap_or_default();
    let reply = Reply::json(&packages::recipient(&entry)?)?.created();
    listed.push(entry);
    meta.insert("recipients".into(), listed.into_iter().map(Value::Object).collect());
    keep_metadata(&mut change, &package.id, meta).await?;
    Ok(done(change, reply))
}

async fn keep_metadata(change: &mut Change, package: &str, meta: Map<String, Value>) -> Result<(), Stop> {
    sqlx::query(
        "UPDATE oe_tendering_package SET metadata = $2::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(package)
    .bind(dumps(&Value::Object(meta)))
    .execute(change.db())
    .await?;
    mirror::refresh(change.db(), package).await
}

// ── Drawing excerpts ──

#[derive(Serialize)]
struct Excerpt {
    document_id: String,
    page: Option<i64>,
    label: String,
    position_ids: Vec<String>,
}

pub(crate) struct Excerpts(Vec<Excerpt>);

fn excerpt(value: &Value) -> Option<Excerpt> {
    let fields = Fields::of(value)?;
    let label = fields.get("label", body::stripped(0, 200)).ok()?.or(String::new()).ok()?;
    let positions = fields.get("position_ids", body::list(0, 5000, body::id)).ok()?.or(Vec::new()).ok()?;
    let page = match fields.get("page", body::whole(1, 100_000)).ok()? {
        Field::Is(page) => Some(page),
        Field::Absent | Field::Null => None,
    };
    let document_id = fields.get("document_id", body::id).ok()?.required().ok()?;
    Some(Excerpt { document_id, page, label, position_ids: positions })
}

impl Input for Excerpts {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("items", body::list(0, 200, excerpt))?.or(Vec::new())?))
    }
}

/// One entry for each document, page and label, and each line once.
fn normalised(items: Vec<Excerpt>) -> Vec<Excerpt> {
    let mut out: Vec<Excerpt> = Vec::new();
    for item in items {
        let same =
            |one: &Excerpt| one.document_id == item.document_id && one.page == item.page && one.label == item.label;
        let at = out.iter().position(same).unwrap_or_else(|| {
            out.push(Excerpt {
                document_id: item.document_id.clone(),
                page: item.page,
                label: item.label.clone(),
                position_ids: Vec::new(),
            });
            out.len() - 1
        });
        for id in item.position_ids {
            if !out[at].position_ids.contains(&id) {
                out[at].position_ids.push(id);
            }
        }
    }
    out
}

#[derive(Serialize)]
struct Replaced<'a> {
    items: &'a [Excerpt],
    total: usize,
}

pub(crate) async fn set_excerpts(
    ctx: Ctx,
    user: Principal,
    new: Excerpts,
    mut change: Change,
) -> Result<Written, Stop> {
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    let entries = normalised(new.0);
    let mut meta = object(&package.metadata)?;
    {
        let scope = declared(&meta)?;
        let mut named = entries.iter().flat_map(|one| &one.position_ids);
        if !scope.is_empty() && named.any(|id| !scope.contains(id.as_str())) {
            return Err(Stop::Forward("excerpt lines out of scope, which the rules word"));
        }
    }
    let mut documents: Vec<&str> = Vec::new();
    for entry in &entries {
        if !documents.contains(&entry.document_id.as_str()) {
            documents.push(&entry.document_id);
        }
    }
    let found: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_documents_document WHERE id = ANY($1) AND project_id = $2")
            .bind(&documents)
            .bind(&package.project_id)
            .fetch_one(change.db())
            .await?;
    if usize::try_from(found).ok() != Some(documents.len()) {
        return Err(refused(StatusCode::NOT_FOUND, "document_not_found"));
    }
    for document in &documents {
        sqlx::query(
            "INSERT INTO oe_tendering_package_document (id, created_at, updated_at, package_id, document_id, added_by) \
             SELECT $1, t, t, $2, $3, $4 FROM clock_timestamp() t \
              WHERE NOT EXISTS (SELECT 1 FROM oe_tendering_package_document \
                                 WHERE package_id = $2 AND document_id = $3)",
        )
        .bind(new_id())
        .bind(&package.id)
        .bind(document)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    }
    let reply = Reply::json(&Replaced { items: &entries, total: entries.len() })?;
    let stored = serde_json::to_value(&entries).map_err(|_| Stop::Forward("excerpts that cannot be written"))?;
    meta.insert("drawing_excerpts".into(), stored);
    keep_metadata(&mut change, &package.id, meta).await?;
    Ok(done(change, reply))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn excerpts_of_one_page() {
        let item = |ids: &[&str]| Excerpt {
            document_id: "d".into(),
            page: Some(1),
            label: String::new(),
            position_ids: ids.iter().map(|id| (*id).to_owned()).collect(),
        };
        let merged = normalised(vec![item(&["a", "b"]), item(&["b", "c"])]);
        assert_eq!(merged.len(), 1);
        assert_eq!(merged[0].position_ids, ["a", "b", "c"]);
    }
}
