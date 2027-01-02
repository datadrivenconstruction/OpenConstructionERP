//! A line is moved in its bill, the details of the estimate PDF are set and a rate card is drafted.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Change, Ctx, Fields, Input, Outcome, Principal, Reply, Stop, Written,
    body::{day, id, list, one_of, stripped, text, whole},
    json::dumps,
    new_id, stored,
};
use serde::Serialize;
use serde_json::{Map, Value};
use time::Date;

use crate::{access, guard::writable, write::done};

const MAX_NESTING: usize = 8;

pub(crate) struct Move {
    position: String,
    parent: Option<String>,
    index: usize,
}

impl Input for Move {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let index = fields.get("index", whole(0, i64::MAX))?.or(0)?;
        Ok(Self {
            position: fields.get("position_id", id)?.required()?,
            parent: fields.get("parent_id", id)?.optional(),
            index: usize::try_from(index).unwrap_or(usize::MAX),
        })
    }
}

/// A row of the bill and the row it is under.
type Line = (String, Option<String>);

/// `root` and everything under it, in the order of the bill.
fn subtree<'a>(rows: &[&'a Line], root: &'a str) -> Vec<&'a str> {
    let mut children: HashMap<Option<&str>, Vec<&str>> = HashMap::new();
    for (row, parent) in rows.iter().copied() {
        children.entry(parent.as_deref()).or_default().push(row);
    }
    let (mut out, mut seen, mut stack) = (Vec::new(), HashSet::new(), vec![root]);
    while let Some(current) = stack.pop() {
        if seen.insert(current) {
            out.push(current);
            stack.extend(children.get(&Some(current)).into_iter().flatten().rev());
        }
    }
    out
}

/// How many levels lie under `root`.
fn height(rows: &[Line], root: &str) -> usize {
    let (mut height, mut seen, mut stack) = (0, HashSet::new(), vec![(root, 0)]);
    while let Some((current, level)) = stack.pop() {
        if seen.insert(current) && level <= MAX_NESTING + 4 {
            height = height.max(level);
            let under = rows.iter().filter(|(_, parent)| parent.as_deref() == Some(current));
            stack.extend(under.map(|(row, _)| (row.as_str(), level + 1)));
        }
    }
    height
}

/// The level of `row`, one for the top, if all rows above it are in this bill.
fn level(rows: &[Line], row: &str) -> Option<usize> {
    let parents: HashMap<&str, Option<&str>> =
        rows.iter().map(|(row, parent)| (row.as_str(), parent.as_deref())).collect();
    let (mut level, mut seen, mut current) = (0, HashSet::new(), Some(row));
    while let Some(row) = current.filter(|row| seen.insert(*row) && level <= MAX_NESTING + 4) {
        level += 1;
        current = *parents.get(row)?;
    }
    Some(level)
}

/// The order of the bill once `moving` stands at `index` among the other rows under `parent`.
/// Nothing when the row or the parent is unknown, or the parent is inside what moves.
fn moved<'a>(rows: &'a [Line], moving: &'a str, parent: Option<&str>, index: usize) -> Option<Vec<&'a str>> {
    let known = |wanted: &str| rows.iter().any(|(row, _)| row == wanted);
    let all: Vec<&Line> = rows.iter().collect();
    let block = subtree(&all, moving);
    let inside: HashSet<&str> = block.iter().copied().collect();
    if !known(moving) || parent.is_some_and(|parent| inside.contains(parent) || !known(parent)) {
        return None;
    }
    let rest: Vec<&Line> = rows.iter().filter(|(row, _)| !inside.contains(row.as_str())).collect();
    let siblings: Vec<&str> =
        rest.iter().filter(|(_, other)| other.as_deref() == parent).map(|(row, _)| row.as_str()).collect();
    let ids: Vec<&str> = rest.iter().map(|(row, _)| row.as_str()).collect();
    let at = |wanted: &str| ids.iter().position(|row| *row == wanted);
    let at = match (siblings.get(index), siblings.last(), parent) {
        (Some(before), _, _) => at(before)?,
        (None, Some(last), _) => at(last)? + subtree(&rest, last).len(),
        (None, None, None) => ids.len(),
        (None, None, Some(parent)) => at(parent)? + 1,
    };
    Some([&ids[..at], &block, &ids[at..]].concat())
}

#[derive(Serialize)]
struct Order<'a> {
    ok: bool,
    order: &'a [&'a str],
}

pub(crate) async fn move_position(ctx: Ctx, user: Principal, new: Move, mut change: Change) -> Result<Written, Stop> {
    // Python words every refusal of a move itself.
    const REFUSED: Stop = Stop::Forward("a move that Python refuses");
    let bill = access::bill(&ctx, &user).await?;
    writable(&mut change, bill).await?;
    let rows: Vec<Line> = sqlx::query_as(
        "SELECT id, parent_id FROM oe_boq_position WHERE boq_id = $1 ORDER BY sort_order, ordinal FOR NO KEY UPDATE",
    )
    .bind(bill)
    .fetch_all(change.db())
    .await?;
    let old = rows.iter().find(|(row, _)| *row == new.position).ok_or(REFUSED)?.1.clone();
    let parent = new.parent.as_deref();
    let order = moved(&rows, &new.position, parent, new.index).ok_or(REFUSED)?;
    if parent != old.as_deref() {
        if let Some(parent) = parent {
            let deepest = level(&rows, parent).ok_or(REFUSED)? + 1 + height(&rows, &new.position);
            if deepest > MAX_NESTING {
                return Err(REFUSED);
            }
        }
        sqlx::query("UPDATE oe_boq_position SET parent_id = $2, updated_at = clock_timestamp() WHERE id = $1")
            .bind(&new.position)
            .bind(parent)
            .execute(change.db())
            .await?;
    }
    sqlx::query(
        "UPDATE oe_boq_position p SET sort_order = o.at - 1, updated_at = clock_timestamp() \
         FROM unnest($1::text[]) WITH ORDINALITY AS o(id, at) WHERE p.id = o.id AND p.boq_id = $2",
    )
    .bind(&order)
    .bind(bill)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&Order { ok: true, order: &order })?;
    done(change, reply)
}

#[derive(Serialize)]
pub(crate) struct PdfDetails {
    client_name: String,
    client_address: String,
    client_tax_id: String,
    project_number: String,
    site_address: String,
    payment_terms: String,
    footer_note: String,
    hidden_columns: Vec<String>,
}

/// What Python keeps of a text: no control characters, at most `most` of them.
fn clean(value: &str, most: usize, lines: bool) -> String {
    let value = value.replace("\r\n", "\n").replace('\r', "\n");
    let kept: String = value.chars().filter(|&c| c == '\n' || (c >= ' ' && c != '\u{7f}')).collect();
    let kept = if lines {
        let kept: Vec<&str> = kept.split('\n').map(str::trim_end).collect();
        kept.join("\n").trim_matches('\n').to_owned()
    } else {
        kept.split_whitespace().collect::<Vec<_>>().join(" ")
    };
    kept.trim().chars().take(most).collect()
}

fn columns(value: &Value) -> Option<Vec<String>> {
    let mut seen: Vec<String> = Vec::new();
    for item in value.as_array().into_iter().flatten().filter_map(Value::as_str) {
        if ["qty_unit", "rate"].contains(&item) && !seen.iter().any(|known| known == item) {
            seen.push(item.to_owned());
        }
    }
    Some(seen)
}

impl Input for PdfDetails {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let line = |name, most, lines| -> Result<String, Stop> {
            let sent = fields.get(name, text(0, usize::MAX))?.optional();
            Ok(clean(sent.as_deref().unwrap_or_default(), most, lines))
        };
        Ok(Self {
            client_name: line("client_name", 200, false)?,
            client_address: line("client_address", 500, true)?,
            client_tax_id: line("client_tax_id", 60, false)?,
            project_number: line("project_number", 60, false)?,
            site_address: line("site_address", 500, true)?,
            payment_terms: line("payment_terms", 2000, true)?,
            footer_note: line("footer_note", 300, false)?,
            hidden_columns: fields.get("hidden_columns", columns)?.optional().unwrap_or_default(),
        })
    }
}

/// `read_details`: the defaults where nothing is stored.
pub(crate) async fn read_pdf_details(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let held: Option<Option<String>> =
        sqlx::query_scalar("SELECT (metadata -> 'boq_pdf')::text FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await?;
    let held = held.ok_or(Stop::Forward("no such project"))?;
    let held: Value = serde_json::from_str(held.as_deref().unwrap_or("null"))
        .map_err(|_| Stop::Forward("stored details that Python may read otherwise"))?;
    let stored = held.as_object().cloned().unwrap_or_default();
    let line = |name: &str, most, lines| match stored.get(name) {
        None | Some(Value::Null) => Ok(String::new()),
        Some(Value::String(sent)) => Ok(clean(sent, most, lines)),
        Some(_) => Err(Stop::Forward("a stored value that Python writes as text")),
    };
    Reply::json(&PdfDetails {
        client_name: line("client_name", 200, false)?,
        client_address: line("client_address", 500, true)?,
        client_tax_id: line("client_tax_id", 60, false)?,
        project_number: line("project_number", 60, false)?,
        site_address: line("site_address", 500, true)?,
        payment_terms: line("payment_terms", 2000, true)?,
        footer_note: line("footer_note", 300, false)?,
        hidden_columns: stored.get("hidden_columns").and_then(columns).unwrap_or_default(),
    })
}

/// The details live in the metadata of the project, which Python writes even when nothing differs.
pub(crate) async fn pdf_details(ctx: Ctx, _: Principal, new: PdfDetails, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let held: Option<String> = sqlx::query_scalar(
        "SELECT COALESCE(metadata::text, '{}') FROM oe_projects_project WHERE id = $1 FOR NO KEY UPDATE",
    )
    .bind(project)
    .fetch_optional(change.db())
    .await?;
    let held = held.ok_or(Stop::Forward("no such project"))?;
    let mut metadata: Map<String, Value> = serde_json::from_str::<Value>(&held)
        .ok()
        .filter(stored::alike)
        .and_then(|value| value.as_object().cloned())
        .ok_or(Stop::Forward("stored metadata that Python may read otherwise"))?;
    let details = serde_json::to_value(&new).map_err(|_| Stop::Forward("details that are not written"))?;
    metadata.insert("boq_pdf".to_owned(), details);
    sqlx::query(
        "UPDATE oe_projects_project SET metadata = $2::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(project)
    .bind(dumps(&Value::Object(metadata)))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&new)?;
    done(change, reply)
}

/// A number of a card as Python writes it: plain, without zeros that say nothing. Signs, exponents
/// and fractions sent as JSON numbers are Python's.
fn plain(value: &Value) -> Option<String> {
    let text = match value {
        Value::String(text) => text.clone(),
        Value::Number(number) => number.as_u64()?.to_string(),
        _ => return None,
    };
    let (whole, part) = text.split_once('.').map_or((text.as_str(), None), |(whole, part)| (whole, Some(part)));
    let digits = |text: &str, most| (1..=most).contains(&text.len()) && text.bytes().all(|b| b.is_ascii_digit());
    if !digits(whole, 15) || part.is_some_and(|part| !digits(part, 10)) {
        return None;
    }
    let whole = whole.trim_start_matches('0');
    let whole = if whole.is_empty() { "0" } else { whole };
    let part = part.unwrap_or_default().trim_end_matches('0');
    Some(if part.is_empty() { whole.to_owned() } else { format!("{whole}.{part}") })
}

/// A limit or an amount, which Python wants above zero.
fn positive(value: &Value) -> Option<String> {
    plain(value).filter(|text| text != "0")
}

#[derive(Serialize)]
pub(crate) struct Band {
    up_to: Option<String>,
    percentage: String,
}

fn band(value: &Value) -> Option<Band> {
    let band = value.as_object()?;
    let up_to = match band.get("up_to") {
        None | Some(Value::Null) => None,
        Some(limit) => Some(positive(limit)?),
    };
    let percentage = plain(band.get("percentage")?)?;
    let under_hundred = percentage.split('.').next().is_some_and(|whole| whole.len() <= 2);
    under_hundred.then_some(Band { up_to, percentage })
}

/// Only the last tier may be open, and the limits rise.
fn rising(bands: &[Band]) -> bool {
    let key = |limit: &String| {
        let (whole, part) = limit.split_once('.').unwrap_or((limit, ""));
        format!("{whole:0>15}.{part:0<10}")
    };
    let open_early = bands.iter().rev().skip(1).any(|band| band.up_to.is_none());
    let closed: Vec<String> = bands.iter().filter_map(|band| band.up_to.as_ref()).map(key).collect();
    !open_early && closed.windows(2).all(|pair| pair[0] < pair[1])
}

pub(crate) struct Card {
    pub(crate) name: String,
    pub(crate) issuer: String,
    pub(crate) source: String,
    pub(crate) category: String,
    pub(crate) currency: String,
    pub(crate) valid_from: Date,
    pub(crate) valid_to: Option<Date>,
    pub(crate) bands: Vec<Band>,
    pub(crate) rounding_step: String,
    pub(crate) minimum_amount: String,
    pub(crate) notes: String,
}

impl Input for Card {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let words = |name, most| fields.get(name, stripped(0, most))?.or(String::new());
        let above_nothing = |name| -> Result<String, Stop> {
            let sent = fields.get(name, positive)?.optional();
            Ok(sent.unwrap_or_default())
        };
        let categories = one_of(&["bond", "insurance", "overhead", "other"]);
        let card = Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            issuer: words("issuer", 255)?,
            source: words("source", 500)?,
            category: fields.get("category", categories)?.or("bond".to_owned())?,
            currency: fields.get("currency", stripped(3, 3))?.required()?.to_ascii_uppercase(),
            valid_from: fields.get("valid_from", day)?.required()?,
            valid_to: fields.get("valid_to", day)?.optional(),
            bands: fields.get("bands", list(1, 50, band))?.required()?,
            rounding_step: above_nothing("rounding_step")?,
            minimum_amount: above_nothing("minimum_amount")?,
            notes: words("notes", 5000)?,
        };
        let coded = card.currency.len() == 3 && card.currency.bytes().all(|b| b.is_ascii_uppercase());
        if !coded || !rising(&card.bands) || card.valid_to.is_some_and(|to| to < card.valid_from) {
            return Err(Stop::Forward("a card that Python refuses"));
        }
        Ok(card)
    }
}

#[derive(Serialize)]
struct Drafted {
    id: String,
    family_id: String,
    version: u8,
    name: String,
    issuer: String,
    source: String,
    category: String,
    currency: String,
    valid_from: String,
    valid_to: Option<String>,
    bands: Vec<Band>,
    rounding_step: String,
    minimum_amount: String,
    notes: String,
    status: &'static str,
    reviewed_at: Option<String>,
    in_force: bool,
}

/// The first version of a new family of cards. It is a draft until somebody reviews it.
pub(crate) async fn create_rate_card(_: Ctx, user: Principal, new: Card, mut change: Change) -> Result<Written, Stop> {
    let (id, family) = (new_id(), new_id());
    let bands = serde_json::to_value(&new.bands).map_err(|_| Stop::Forward("tiers that are not written"))?;
    sqlx::query(
        "INSERT INTO oe_boq_rate_card (id, family_id, version, name, issuer, source, category, currency, \
         valid_from, valid_to, bands, rounding_step, minimum_amount, notes, status, created_by, created_at, \
         updated_at) VALUES ($1, $2, 1, $3, $4, $5, $6, $7, $8, $9, $10::text::json, $11, $12, $13, 'draft', $14, \
         clock_timestamp(), clock_timestamp())",
    )
    .bind(&id)
    .bind(&family)
    .bind(&new.name)
    .bind(&new.issuer)
    .bind(&new.source)
    .bind(&new.category)
    .bind(&new.currency)
    .bind(new.valid_from)
    .bind(new.valid_to)
    .bind(dumps(&bands))
    .bind(&new.rounding_step)
    .bind(&new.minimum_amount)
    .bind(&new.notes)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&Drafted {
        id,
        family_id: family,
        version: 1,
        name: new.name,
        issuer: new.issuer,
        source: new.source,
        category: new.category,
        currency: new.currency,
        valid_from: new.valid_from.to_string(),
        valid_to: new.valid_to.map(|to| to.to_string()),
        bands: new.bands,
        rounding_step: new.rounding_step,
        minimum_amount: new.minimum_amount,
        notes: new.notes,
        status: "draft",
        reviewed_at: None,
        in_force: false,
    })?;
    done(change, reply.created())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_line_moves_with_what_is_under_it() {
        let rows: Vec<Line> = [("a", None), ("a1", Some("a")), ("b", None), ("b1", Some("b"))]
            .map(|(row, parent)| (row.to_owned(), parent.map(str::to_owned)))
            .into();
        assert_eq!(moved(&rows, "b", None, 0).unwrap(), ["b", "b1", "a", "a1"]);
        assert_eq!(moved(&rows, "b1", Some("a"), 9).unwrap(), ["a", "a1", "b1", "b"]);
        assert!(moved(&rows, "a", Some("a1"), 0).is_none());
        assert_eq!((height(&rows, "a"), level(&rows, "a1")), (1, Some(2)));
    }

    #[test]
    fn numbers_of_a_card() {
        assert_eq!(plain(&Value::from("007.500")).unwrap(), "7.5");
        assert_eq!(plain(&Value::from("0.0")).unwrap(), "0");
        assert!(plain(&Value::from("1e3")).is_none() && plain(&Value::from(1.5)).is_none());
    }
}
