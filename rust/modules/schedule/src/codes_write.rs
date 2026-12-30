//! Activity code dictionaries, their values and user-defined fields: written and changed.
//!
//! None of these leaves a history row or an event. Python says which name is taken with its own
//! spelling of the text, so every such conflict is left to it.

use std::collections::HashMap;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Fields, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{flag, id, list, one_of, text, whole},
    json, new_id, projects,
    stored::{Id, failed},
};
use serde_json::Value;

use crate::{
    SILENT,
    codes::{CodeValue, Dictionary, Udf, UdfRow, dictionaries, udf},
};

const DICTIONARY_TABLE: &str = "oe_schedule_code_dictionary";
const VALUE_TABLE: &str = "oe_schedule_code_value";
const UDF_TABLE: &str = "oe_schedule_udf";
const TAKEN: Stop = Stop::Forward("a name that is taken, which Python says");
/// No list of texts in these schemas has a bound that a request could reach.
const ANY: usize = usize::MAX;

fn not_found(detail: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

fn order(value: &Value) -> Option<i32> {
    whole(0, 100_000)(value).and_then(|number| i32::try_from(number).ok())
}

/// A field that may be left out, but not sent as `null`: the column takes none.
fn kept<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        sent => Ok(sent.flatten()),
    }
}

pub struct NewDictionary {
    name: String,
    description: String,
    color_band: bool,
    sort_order: i32,
}

impl Input for NewDictionary {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["name", "description", "color_band", "sort_order"])?;
        Ok(Self {
            name: fields.get("name", text(1, 255))?.required()?,
            description: fields.get("description", text(0, 4000))?.or(String::new())?,
            color_band: fields.get("color_band", flag)?.or(true)?,
            sort_order: fields.get("sort_order", order)?.or(0)?,
        })
    }
}

async fn name_taken(change: &mut Change, project: &str, name: &str) -> Result<bool, Stop> {
    let found: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_schedule_code_dictionary WHERE project_id = $1 AND name = $2 LIMIT 1")
            .bind(project)
            .bind(name)
            .fetch_optional(change.db())
            .await?;
    Ok(found.is_some())
}

async fn add_dictionary(change: &mut Change, dictionary: &Dictionary) -> Result<(), Stop> {
    sqlx::query(
        "INSERT INTO oe_schedule_code_dictionary (id, created_at, updated_at, project_id, is_library, name, \
         description, color_band, sort_order, metadata) \
         SELECT $1, t, t, $2, false, $3, $4, $5, $6, '{}'::json FROM clock_timestamp() t",
    )
    .bind(&dictionary.id.0)
    .bind(dictionary.project_id.as_ref().map(|id| id.0.as_str()))
    .bind(&dictionary.name)
    .bind(&dictionary.description)
    .bind(dictionary.color_band)
    .bind(dictionary.sort_order)
    .execute(change.db())
    .await?;
    Ok(())
}

pub async fn create_code_dictionary(
    ctx: Ctx,
    _: Principal,
    new: NewDictionary,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?;
    if name_taken(&mut change, project, &new.name).await? {
        return Err(TAKEN);
    }
    let dictionary = Dictionary {
        id: Id(new_id()),
        project_id: Some(Id(project.to_owned())),
        is_library: false,
        name: new.name,
        description: new.description,
        color_band: new.color_band,
        sort_order: new.sort_order,
    };
    add_dictionary(&mut change, &dictionary).await?;
    let reply = Reply::json(&dictionary)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub struct DictionaryPatch {
    name: Option<Option<String>>,
    description: Option<Option<String>>,
    color_band: Option<Option<bool>>,
    sort_order: Option<Option<i32>>,
}

impl Input for DictionaryPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["name", "description", "color_band", "sort_order"])?;
        Ok(Self {
            name: fields.get("name", text(1, 255))?.sent(),
            description: fields.get("description", text(0, 4000))?.sent(),
            color_band: fields.get("color_band", flag)?.sent(),
            sort_order: fields.get("sort_order", order)?.sent(),
        })
    }
}

/// The dictionary, if it is one of a project the user may open. It stays locked until the change is done.
pub(crate) async fn writable(ctx: &Ctx, user: &Principal, change: &mut Change, id: &str) -> Result<Dictionary, Stop> {
    let found: Option<Dictionary> = sqlx::query_as(dictionaries!("WHERE d.id = $1 FOR UPDATE"))
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let missing = || not_found("Code dictionary not found");
    let dictionary = found.ok_or_else(missing)?;
    let project = dictionary.project_id.as_ref().ok_or_else(missing)?;
    projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    Ok(dictionary)
}

pub async fn patch_code_dictionary(
    ctx: Ctx,
    user: Principal,
    patch: DictionaryPatch,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut dictionary = writable(&ctx, &user, &mut change, ctx.id("dict_id")?).await?;
    let mut update = Update::new(DICTIONARY_TABLE);
    if let Some(name) = kept(patch.name)? {
        if name != dictionary.name {
            let project = dictionary.project_id.as_ref().map_or("", |id| id.0.as_str());
            if name_taken(&mut change, project, &name).await? {
                return Err(TAKEN);
            }
            update.put("name", name.clone(), "");
            dictionary.name = name;
        }
    }
    if let Some(description) = kept(patch.description)? {
        update.set("description", &dictionary.description, description.clone());
        dictionary.description = description;
    }
    if let Some(color_band) = kept(patch.color_band)? {
        update.set("color_band", &dictionary.color_band, color_band);
        dictionary.color_band = color_band;
    }
    if let Some(sort_order) = kept(patch.sort_order)? {
        update.set("sort_order", &dictionary.sort_order, sort_order);
        dictionary.sort_order = sort_order;
    }
    update.run(&dictionary.id.0, change.db()).await?;
    let reply = Reply::json(&dictionary)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub struct Import {
    library: String,
}

impl Input for Import {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["library_dictionary_id"])?;
        Ok(Self { library: fields.get("library_dictionary_id", id)?.required()? })
    }
}

async fn add_value(change: &mut Change, value: &CodeValue) -> Result<(), Stop> {
    sqlx::query(
        "INSERT INTO oe_schedule_code_value (id, created_at, updated_at, dictionary_id, parent_id, code, label, \
         color, depth, sort_order) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8 FROM clock_timestamp() t",
    )
    .bind(&value.id.0)
    .bind(&value.dictionary_id.0)
    .bind(value.parent_id.as_ref().map(|id| id.0.as_str()))
    .bind(&value.code)
    .bind(&value.label)
    .bind(&value.color)
    .bind(value.depth)
    .bind(value.sort_order)
    .execute(change.db())
    .await?;
    Ok(())
}

macro_rules! values {
    ($rest:literal) => {
        concat!(
            "SELECT v.id, v.dictionary_id, v.parent_id, v.code, v.label, v.color, v.depth, v.sort_order \
             FROM oe_schedule_code_value v ",
            $rest
        )
    };
}

pub async fn import_library_dictionary(
    ctx: Ctx,
    _: Principal,
    import: Import,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let library: Option<Dictionary> = sqlx::query_as(dictionaries!("WHERE d.id = $1"))
        .bind(&import.library)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let library = library.filter(|found| found.is_library).ok_or_else(|| not_found("Library dictionary not found"))?;
    if name_taken(&mut change, project, &library.name).await? {
        return Err(TAKEN);
    }
    let dictionary =
        Dictionary { id: Id(new_id()), project_id: Some(Id(project.to_owned())), is_library: false, ..library };
    add_dictionary(&mut change, &dictionary).await?;
    // By depth, so that a parent has its new id before its children are copied.
    let old: Vec<CodeValue> =
        sqlx::query_as(values!("WHERE v.dictionary_id = $1 ORDER BY v.depth, v.sort_order, v.id"))
            .bind(&import.library)
            .fetch_all(change.db())
            .await
            .map_err(failed)?;
    let mut ids: HashMap<String, String> = HashMap::new();
    for value in old {
        let new = CodeValue {
            id: Id(new_id()),
            dictionary_id: Id(dictionary.id.0.clone()),
            parent_id: value.parent_id.as_ref().and_then(|old| ids.get(&old.0)).map(|new| Id(new.clone())),
            ..value
        };
        add_value(&mut change, &new).await?;
        ids.insert(value.id.0, new.id.0);
    }
    let reply = Reply::json(&dictionary)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub struct NewValue {
    code: String,
    label: String,
    color: String,
    parent_id: Option<String>,
    sort_order: i32,
}

impl Input for NewValue {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["code", "label", "color", "parent_id", "sort_order"])?;
        Ok(Self {
            code: fields.get("code", text(1, 100))?.required()?,
            label: fields.get("label", text(0, 255))?.or(String::new())?,
            color: fields.get("color", text(0, 20))?.or(String::new())?,
            parent_id: fields.get("parent_id", id)?.optional(),
            sort_order: fields.get("sort_order", order)?.or(0)?,
        })
    }
}

/// Whether a value beside this one, under the same parent, has the code.
async fn code_taken(
    change: &mut Change,
    dictionary: &str,
    parent: Option<&str>,
    code: &str,
    but: Option<&str>,
) -> Result<bool, Stop> {
    let found: Option<String> = sqlx::query_scalar(
        "SELECT id FROM oe_schedule_code_value WHERE dictionary_id = $1 AND parent_id IS NOT DISTINCT FROM $2 \
         AND code = $3 AND id IS DISTINCT FROM $4 LIMIT 1",
    )
    .bind(dictionary)
    .bind(parent)
    .bind(code)
    .bind(but)
    .fetch_optional(change.db())
    .await?;
    Ok(found.is_some())
}

pub async fn add_code_value(ctx: Ctx, user: Principal, new: NewValue, mut change: Change) -> Result<Written, Stop> {
    let dictionary = writable(&ctx, &user, &mut change, ctx.id("dict_id")?).await?;
    let mut depth = 0;
    if let Some(parent) = &new.parent_id {
        let found: Option<(String, i32)> =
            sqlx::query_as("SELECT dictionary_id, depth FROM oe_schedule_code_value WHERE id = $1")
                .bind(parent)
                .fetch_optional(change.db())
                .await?;
        let Some((_, above)) = found.filter(|(of, _)| *of == dictionary.id.0) else {
            let detail = "parent value does not belong to this dictionary";
            return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
        };
        depth = above + 1;
    }
    if code_taken(&mut change, &dictionary.id.0, new.parent_id.as_deref(), &new.code, None).await? {
        return Err(TAKEN);
    }
    let value = CodeValue {
        id: Id(new_id()),
        dictionary_id: dictionary.id,
        parent_id: new.parent_id.map(Id),
        code: new.code,
        label: new.label,
        color: new.color,
        depth,
        sort_order: new.sort_order,
    };
    add_value(&mut change, &value).await?;
    let reply = Reply::json(&value)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub struct ValuePatch {
    code: Option<Option<String>>,
    label: Option<Option<String>>,
    color: Option<Option<String>>,
    sort_order: Option<Option<i32>>,
}

impl Input for ValuePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["code", "label", "color", "sort_order"])?;
        Ok(Self {
            code: fields.get("code", text(1, 100))?.sent(),
            label: fields.get("label", text(0, 255))?.sent(),
            color: fields.get("color", text(0, 20))?.sent(),
            sort_order: fields.get("sort_order", order)?.sent(),
        })
    }
}

pub async fn patch_code_value(
    ctx: Ctx,
    user: Principal,
    patch: ValuePatch,
    mut change: Change,
) -> Result<Written, Stop> {
    let found: Option<CodeValue> = sqlx::query_as(values!("WHERE v.id = $1 FOR UPDATE"))
        .bind(ctx.id("value_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let missing = || not_found("Code value not found");
    let mut value = found.ok_or_else(missing)?;
    let project: Option<Option<String>> =
        sqlx::query_scalar("SELECT project_id FROM oe_schedule_code_dictionary WHERE id = $1")
            .bind(&value.dictionary_id.0)
            .fetch_optional(change.db())
            .await?;
    projects::check(&ctx.pool, &project.flatten().ok_or_else(missing)?, &user, Rule::Shared).await?;
    let mut update = Update::new(VALUE_TABLE);
    if let Some(code) = kept(patch.code)? {
        if code != value.code {
            let parent = value.parent_id.as_ref().map(|id| id.0.as_str());
            if code_taken(&mut change, &value.dictionary_id.0, parent, &code, Some(&value.id.0)).await? {
                return Err(TAKEN);
            }
            update.put("code", code.clone(), "");
            value.code = code;
        }
    }
    if let Some(label) = kept(patch.label)? {
        update.set("label", &value.label, label.clone());
        value.label = label;
    }
    if let Some(color) = kept(patch.color)? {
        update.set("color", &value.color, color.clone());
        value.color = color;
    }
    if let Some(sort_order) = kept(patch.sort_order)? {
        update.set("sort_order", &value.sort_order, sort_order);
        value.sort_order = sort_order;
    }
    update.run(&value.id.0, change.db()).await?;
    let reply = Reply::json(&value)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

fn texts(value: &Value, most: usize) -> Option<Vec<String>> {
    list(0, most, text(0, ANY))(value)
}

fn stored_list(values: &[String]) -> String {
    json::dumps(&Value::from(values.to_vec()))
}

/// `^[a-z][a-z0-9_]*$` with at most 64 characters.
fn key(value: &Value) -> Option<String> {
    let key = value.as_str()?;
    let fine = key.len() <= 64
        && key.starts_with(|c: char| c.is_ascii_lowercase())
        && key.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_');
    fine.then(|| key.to_owned())
}

pub struct NewUdf {
    key: String,
    label: String,
    value_type: String,
    enum_values: Vec<String>,
    sort_order: i32,
}

impl Input for NewUdf {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["key", "label", "value_type", "enum_values", "sort_order"])?;
        Ok(Self {
            key: fields.get("key", key)?.required()?,
            label: fields.get("label", text(0, 255))?.or(String::new())?,
            value_type: fields
                .get("value_type", one_of(&["text", "number", "date", "bool", "enum"]))?
                .or("text".to_owned())?,
            enum_values: fields.get("enum_values", |value| texts(value, 500))?.or(Vec::new())?,
            sort_order: fields.get("sort_order", order)?.or(0)?,
        })
    }
}

pub async fn create_udf(ctx: Ctx, _: Principal, new: NewUdf, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let found: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_schedule_udf WHERE project_id = $1 AND key = $2 LIMIT 1")
            .bind(project)
            .bind(&new.key)
            .fetch_optional(change.db())
            .await?;
    if found.is_some() {
        return Err(TAKEN);
    }
    let field = Udf {
        id: Id(new_id()),
        project_id: Id(project.to_owned()),
        key: new.key,
        label: new.label,
        value_type: new.value_type,
        enum_values: new.enum_values,
        sort_order: new.sort_order,
    };
    sqlx::query(
        "INSERT INTO oe_schedule_udf (id, created_at, updated_at, project_id, key, label, value_type, enum_values, \
         sort_order, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json, $7, '{}'::json FROM clock_timestamp() t",
    )
    .bind(&field.id.0)
    .bind(&field.project_id.0)
    .bind(&field.key)
    .bind(&field.label)
    .bind(&field.value_type)
    .bind(stored_list(&field.enum_values))
    .bind(field.sort_order)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&field)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub struct UdfPatch {
    label: Option<Option<String>>,
    enum_values: Option<Option<Vec<String>>>,
    sort_order: Option<Option<i32>>,
}

impl Input for UdfPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["label", "enum_values", "sort_order"])?;
        Ok(Self {
            label: fields.get("label", text(0, 255))?.sent(),
            enum_values: fields.get("enum_values", |value| texts(value, ANY))?.sent(),
            sort_order: fields.get("sort_order", order)?.sent(),
        })
    }
}

pub async fn patch_udf(ctx: Ctx, user: Principal, patch: UdfPatch, mut change: Change) -> Result<Written, Stop> {
    let row: Option<UdfRow> = sqlx::query_as(
        "SELECT u.id, u.project_id, u.key, u.label, u.value_type, u.enum_values::text AS enum_values, u.sort_order \
         FROM oe_schedule_udf u WHERE u.id = $1 FOR UPDATE",
    )
    .bind(ctx.id("udf_id")?)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let row = row.ok_or_else(|| not_found("UDF not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    let mut field = udf(row)?;
    let mut update = Update::new(UDF_TABLE);
    if let Some(label) = kept(patch.label)? {
        update.set("label", &field.label, label.clone());
        field.label = label;
    }
    if let Some(values) = kept(patch.enum_values)? {
        if values != field.enum_values {
            update.put("enum_values", stored_list(&values), "::text::json");
            field.enum_values = values;
        }
    }
    if let Some(sort_order) = kept(patch.sort_order)? {
        update.set("sort_order", &field.sort_order, sort_order);
        field.sort_order = sort_order;
    }
    update.run(&field.id.0, change.db()).await?;
    let reply = Reply::json(&field)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}
