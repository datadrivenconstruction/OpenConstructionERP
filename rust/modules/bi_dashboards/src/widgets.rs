//! A widget is stored with the config its type accepts. A type another module brings is Python's.

use http::{Method, StatusCode};
use oe_core::{
    Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{id, record, text, whole},
    moment, new_id,
    stored::{Id, Record, Stored, alike, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::write::{Born, LONG, answer, by, missing, object, owned, refusal, written};

pub(crate) fn routes(module: Module) -> Module {
    let dashboard = by("bi.dashboard.write");
    module
        .write_body("create_widget", Method::POST, "/api/v1/bi-dashboards/widgets", dashboard, State::On, create_widget)
        .write_body(
            "update_widget",
            Method::PATCH,
            "/api/v1/bi-dashboards/widgets/{widget_id}",
            dashboard,
            State::On,
            update_widget,
        )
}

const CONFIG: Stop = Stop::Forward("a widget config Python refuses or changes");

/// The types of this module. All of them need an indicator.
const PLAIN: [&str; 7] = ["kpi_card", "line_chart", "bar_chart", "pie", "table", "heatmap", "timeline"];

/// `^[a-z][a-z0-9_]{0,most - 1}$`
fn is_key(text: &str, most: usize) -> bool {
    text.len() <= most
        && text.starts_with(|c: char| c.is_ascii_lowercase())
        && text.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
}

/// The named fields of a config, then the others. A `null` is left out.
struct Config {
    sent: Record,
    kept: Record,
}

impl Config {
    fn take(&mut self, name: &str, read: impl Fn(&str) -> Option<Option<String>>) -> Result<(), Stop> {
        match self.sent.shift_remove(name) {
            None | Some(Value::Null) => {}
            Some(Value::String(text)) => {
                if let Some(text) = read(&text).ok_or(CONFIG)? {
                    self.kept.insert(name.to_owned(), Value::String(text));
                }
            }
            Some(_) => return Err(CONFIG),
        }
        Ok(())
    }

    fn rest(mut self) -> Result<Record, Stop> {
        for (name, value) in self.sent {
            if !value.is_null() {
                self.kept.insert(name, value);
            }
        }
        if self.kept.values().all(alike) { Ok(self.kept) } else { Err(CONFIG) }
    }
}

/// Only a route of this app, without blanks around it.
fn inside(link: &str) -> Option<Option<String>> {
    let link = py_strip(link);
    if link.is_empty() {
        return Some(None);
    }
    let fine = link.starts_with('/') && !link.starts_with("//") && !link.contains('\\') && link.chars().count() <= 500;
    fine.then(|| Some(link.to_owned()))
}

/// `validate_widget`: the config as it is stored.
fn checked(kind: &str, indicator: Option<&str>, config: Record) -> Result<Record, Stop> {
    if !PLAIN.contains(&kind) && !["gauge", "breakdown_bar"].contains(&kind) {
        return Err(Stop::Forward("a widget type of another module, or none"));
    }
    if indicator.is_none_or(str::is_empty) {
        let detail = json!({
            "error": "invalid_widget",
            "path": "kpi_code",
            "allowed": [],
            "message": format!("kpi_code: widget type '{kind}' needs a KPI"),
        });
        return Err(refusal(StatusCode::UNPROCESSABLE_ENTITY, detail));
    }
    let any = |text: &str| Some(Some(text.to_owned()));
    let key = |most: usize| move |text: &str| is_key(text, most).then(|| Some(text.to_owned()));
    let mut config = Config { sent: config, kept: Map::new() };
    config.take("title", |title| (title.chars().count() <= 120).then(|| Some(title.to_owned())))?;
    config.take("project_id", any)?;
    config.take("boq_id", any)?;
    config.take("drill_link", inside)?;
    if kind == "gauge" {
        match config.sent.shift_remove("threshold") {
            None | Some(Value::Null) => {}
            Some(Value::Number(number)) => {
                let number = number.as_f64().filter(|number| number.abs() < 1e15).ok_or(CONFIG)?;
                config.kept.insert("threshold".to_owned(), json!(number));
            }
            Some(_) => return Err(CONFIG),
        }
    }
    if kind == "breakdown_bar" {
        config.take("group_key", key(64))?;
        config.take("value_key", key(64))?;
        let bars = config.sent.shift_remove("max_bars").unwrap_or(json!(12));
        config.kept.insert("max_bars".to_owned(), json!(whole(1, 50)(&bars).ok_or(CONFIG)?));
        config.take("drill_param", key(40))?;
    }
    config.rest()
}

fn place(value: &Value) -> Option<i32> {
    whole(i32::MIN.into(), i32::MAX.into())(value).and_then(|number| i32::try_from(number).ok())
}

fn size(value: &Value) -> Option<i32> {
    place(value).filter(|size| (1..=12).contains(size))
}

#[derive(Serialize, FromRow)]
struct Widget {
    id: Id,
    dashboard_id: Id,
    widget_type: String,
    kpi_code: Option<String>,
    config_json: Stored<Record>,
    position_x: i32,
    position_y: i32,
    width: i32,
    height: i32,
    order_seq: i32,
    drill_path: Stored<Option<Record>>,
    created_at: String,
    updated_at: String,
}

pub struct NewWidget {
    dashboard: String,
    kind: String,
    indicator: Option<String>,
    config: Record,
    x: i32,
    y: i32,
    width: i32,
    height: i32,
    order: i32,
    path: Option<Record>,
}

impl Input for NewWidget {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            dashboard: fields.get("dashboard_id", id)?.required()?,
            kind: fields.get("widget_type", text(0, LONG))?.or("kpi_card".to_owned())?,
            indicator: fields.get("kpi_code", text(0, LONG))?.optional(),
            config: fields.get("config_json", record)?.or(Record::new())?,
            x: fields.get("position_x", place)?.or(0)?,
            y: fields.get("position_y", place)?.or(0)?,
            width: fields.get("width", size)?.or(3)?,
            height: fields.get("height", size)?.or(2)?,
            order: fields.get("order_seq", place)?.or(0)?,
            path: fields.get("drill_path", object)?.optional(),
        })
    }
}

async fn create_widget(_: Ctx, user: Principal, new: NewWidget, mut change: Change) -> Result<Written, Stop> {
    owned(&mut change, &new.dashboard, &user, "Dashboard not found").await?;
    let config = checked(&new.kind, new.indicator.as_deref(), new.config)?;
    let id = new_id();
    // A path that was not sent is stored as the JSON value `null`.
    let born: Born = sqlx::query_as(concat!(
        "INSERT INTO oe_bi_dashboards_widget (id, created_at, updated_at, dashboard_id, widget_type, kpi_code, \
         config_json, position_x, position_y, width, height, order_seq, drill_path) \
         SELECT $1, now, now, $2, $3, $4, $5::text::json, $6, $7, $8, $9, $10, $11::text::json \
         FROM clock_timestamp() now RETURNING ",
        moment!("created_at"),
        " AS created_at, ",
        moment!("updated_at"),
        " AS updated_at"
    ))
    .bind(&id)
    .bind(&new.dashboard)
    .bind(&new.kind)
    .bind(new.indicator.as_deref())
    .bind(written(&config))
    .bind(new.x)
    .bind(new.y)
    .bind(new.width)
    .bind(new.height)
    .bind(new.order)
    .bind(new.path.as_ref().map_or_else(|| "null".to_owned(), written))
    .fetch_one(change.db())
    .await?;
    let row = Widget {
        id: Id(id),
        dashboard_id: Id(new.dashboard),
        widget_type: new.kind,
        kpi_code: new.indicator,
        config_json: Stored(config),
        position_x: new.x,
        position_y: new.y,
        width: new.width,
        height: new.height,
        order_seq: new.order,
        drill_path: Stored(new.path),
        created_at: born.created_at,
        updated_at: born.updated_at,
    };
    let reply = Reply::json(&row)?.created();
    Ok(answer(change, reply))
}

/// Every field as `exclude_unset` sends it; a `null` changes nothing, yet no widget goes without an indicator.
pub struct WidgetChange {
    kind: Option<String>,
    indicator: Option<Option<String>>,
    config: Option<Option<Record>>,
    x: Option<i32>,
    y: Option<i32>,
    width: Option<i32>,
    height: Option<i32>,
    order: Option<i32>,
    path: Option<Record>,
}

impl Input for WidgetChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            kind: fields.get("widget_type", text(1, LONG))?.optional(),
            indicator: fields.get("kpi_code", text(0, LONG))?.sent(),
            config: fields.get("config_json", record)?.sent(),
            x: fields.get("position_x", place)?.optional(),
            y: fields.get("position_y", place)?.optional(),
            width: fields.get("width", size)?.optional(),
            height: fields.get("height", size)?.optional(),
            order: fields.get("order_seq", place)?.optional(),
            path: fields.get("drill_path", object)?.optional(),
        })
    }
}

const WIDGET: &str = concat!(
    "SELECT w.id, w.dashboard_id, w.widget_type, w.kpi_code, w.config_json::text AS config_json, w.position_x, ",
    "w.position_y, w.width, w.height, w.order_seq, coalesce(w.drill_path::text, 'null') AS drill_path, ",
    moment!("w.created_at"),
    " AS created_at, ",
    moment!("w.updated_at"),
    " AS updated_at FROM oe_bi_dashboards_widget w WHERE w.id = $1 FOR UPDATE"
);

async fn update_widget(ctx: Ctx, user: Principal, sent: WidgetChange, mut change: Change) -> Result<Written, Stop> {
    let widget = ctx.id("widget_id")?;
    let row: Option<Widget> = sqlx::query_as(WIDGET).bind(widget).fetch_optional(change.db()).await.map_err(failed)?;
    let mut row = row.ok_or_else(|| missing("Widget not found"))?;
    owned(&mut change, &row.dashboard_id.0, &user, "Dashboard not found").await?;
    let mut update = Update::new("oe_bi_dashboards_widget");
    if sent.kind.is_some() || sent.indicator.is_some() || sent.config.is_some() {
        let config = checked(
            sent.kind.as_deref().unwrap_or(&row.widget_type),
            sent.indicator.as_ref().map_or(row.kpi_code.as_deref(), Option::as_deref),
            sent.config.flatten().unwrap_or_else(|| row.config_json.0.clone()),
        )?;
        if row.config_json.0 != config {
            update.put("config_json", written(&config), "::text::json");
        }
        row.config_json = Stored(config);
    }
    if let Some(kind) = sent.kind {
        update.set("widget_type", &row.widget_type, kind.clone());
        row.widget_type = kind;
    }
    if let Some(indicator) = sent.indicator.flatten() {
        if row.kpi_code.as_ref() != Some(&indicator) {
            update.put("kpi_code", indicator.clone(), "");
        }
        row.kpi_code = Some(indicator);
    }
    for (column, old, new) in [
        ("position_x", &mut row.position_x, sent.x),
        ("position_y", &mut row.position_y, sent.y),
        ("width", &mut row.width, sent.width),
        ("height", &mut row.height, sent.height),
        ("order_seq", &mut row.order_seq, sent.order),
    ] {
        if let Some(new) = new {
            update.set(column, &*old, new);
            *old = new;
        }
    }
    if let Some(path) = sent.path {
        if row.drill_path.0.as_ref() != Some(&path) {
            update.put("drill_path", written(&path), "::text::json");
        }
        row.drill_path = Stored(Some(path));
    }
    if let Some(at) = update.run(widget, change.db()).await? {
        row.updated_at = at;
    }
    let reply = Reply::json(&row)?;
    Ok(answer(change, reply))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn config(kind: &str, sent: &Value) -> Option<String> {
        let sent = sent.as_object().cloned().unwrap();
        checked(kind, Some("cpi"), sent).ok().map(|config| Value::Object(config).to_string())
    }

    #[test]
    fn a_config_is_put_in_order() {
        let sent = json!({"z": 1, "drill_link": " /risks?x=1 ", "y": null, "title": "T", "threshold": 5});
        let card = r#"{"title":"T","drill_link":"/risks?x=1","z":1,"threshold":5}"#;
        assert_eq!(config("kpi_card", &sent).unwrap(), card);
        let gauge = r#"{"title":"T","drill_link":"/risks?x=1","threshold":5.0,"z":1}"#;
        assert_eq!(config("gauge", &sent).unwrap(), gauge);
        assert_eq!(config("breakdown_bar", &json!({"drill_link": " "})).unwrap(), r#"{"max_bars":12}"#);
    }

    #[test]
    fn what_python_refuses_is_left_to_it() {
        for (kind, sent) in [
            ("kpi_card", json!({"drill_link": "//elsewhere.example"})),
            ("kpi_card", json!({"drill_link": "https://elsewhere.example"})),
            ("kpi_card", json!({"title": 5})),
            ("gauge", json!({"threshold": "5"})),
            ("breakdown_bar", json!({"max_bars": 51})),
            ("breakdown_bar", json!({"max_bars": null})),
            ("breakdown_bar", json!({"group_key": "By"})),
            ("holders", json!({})),
        ] {
            assert!(config(kind, &sent).is_none(), "{kind} {sent}");
        }
    }
}
