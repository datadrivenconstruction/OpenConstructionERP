//! Changes of the terrain catalogue and of the geocode cache. Removing overlays also removes files,
//! which stays with Python.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Update, Written, ask,
    body::{flag, one_of, record, stripped},
    json::dumps,
    new_id,
};
use serde_json::{Map, Value, json};

use crate::{TERRAIN, Terrain};

const ADMIN: &str = "geo_hub.admin";
const PROVIDERS: [&str; 3] = ["cesium_world", "quantized_mesh", "ellipsoid"];
const UNKNOWN: Stop = Stop::Forward("no such terrain source, which Python says");
const NULL: Stop = Stop::Forward("a null that Python answers itself");
/// A token is a key of an outside service; storing one stays with Python.
const TOKEN: Stop = Stop::Forward("a token");

pub(crate) fn routes(module: Module) -> Module {
    let admin = Access::Permission(ADMIN);
    let of = Access::NoProject { permission: Some(ADMIN), reason: "the terrain catalogue belongs to no project" };
    let sources = "/api/v1/geo-hub/terrain-sources/";
    let source = "/api/v1/geo-hub/terrain-sources/{src_id}";
    let cache = "/api/v1/geo-hub/geocode/cache";
    module
        .write_body("create_terrain_source", Method::POST, sources, admin, State::On, create)
        .write_body("update_terrain_source", Method::PATCH, source, of, State::On, update)
        .write("delete_terrain_source", Method::DELETE, source, of, State::On, delete)
        .write("geocode_cache_purge", Method::DELETE, cache, admin, State::On, purge)
        .reading(|ctx| ask::whole(ctx, "older_than_days", 0, 3650).map(drop))
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("the map keeps no history of this");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

fn valued<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(NULL),
        sent => Ok(sent.flatten()),
    }
}

async fn shown(id: &str, change: &mut Change) -> Result<Terrain, Stop> {
    let query = format!("{TERRAIN}WHERE t.id = $1");
    Ok(sqlx::query_as(sqlx::AssertSqlSafe(query)).bind(id).fetch_one(change.db()).await?)
}

async fn clear_default(change: &mut Change) -> Result<(), Stop> {
    sqlx::query(
        "UPDATE oe_geo_hub_terrain_source SET is_default = false, updated_at = clock_timestamp() WHERE is_default",
    )
    .execute(change.db())
    .await?;
    Ok(())
}

struct New {
    name: String,
    provider: String,
    endpoint: Option<String>,
    is_default: bool,
    metadata: Map<String, Value>,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("ion_token", stripped(0, 500))?.optional().is_some() {
            return Err(TOKEN);
        }
        Ok(Self {
            name: fields.get("name", stripped(1, 120))?.required()?,
            provider: fields.get("provider", one_of(&PROVIDERS))?.or("ellipsoid".to_owned())?,
            endpoint: fields.get("endpoint", stripped(0, 2000))?.optional(),
            is_default: fields.get("is_default", flag)?.or(false)?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create(_: Ctx, _: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let taken: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_geo_hub_terrain_source WHERE name = $1)")
        .bind(&new.name)
        .fetch_one(change.db())
        .await?;
    if taken {
        return Err(Stop::Forward("a name that is taken"));
    }
    if new.is_default {
        clear_default(&mut change).await?;
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_geo_hub_terrain_source (id, created_at, updated_at, name, provider, endpoint, is_default, \
         metadata) SELECT $1, t, t, $2, $3, $4, $5, $6::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.name)
    .bind(&new.provider)
    .bind(&new.endpoint)
    .bind(new.is_default)
    .bind(dumps(&Value::Object(new.metadata)))
    .execute(change.db())
    .await?;
    let source = shown(&id, &mut change).await?;
    let reply = Reply::json(&source)?;
    done(change, reply.created())
}

struct Changed {
    provider: Option<String>,
    endpoint: Option<Option<String>>,
    clear_token: bool,
    is_default: Option<bool>,
    metadata: Option<Map<String, Value>>,
}

impl Input for Changed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let token = fields.get("ion_token", stripped(0, 500))?.sent();
        if matches!(token, Some(Some(_))) {
            return Err(TOKEN);
        }
        Ok(Self {
            provider: valued(fields.get("provider", one_of(&PROVIDERS))?.sent())?,
            endpoint: fields.get("endpoint", stripped(0, 2000))?.sent(),
            clear_token: token.is_some(),
            is_default: valued(fields.get("is_default", flag)?.sent())?,
            metadata: valued(fields.get("metadata", record)?.sent())?,
        })
    }
}

async fn update(ctx: Ctx, _: Principal, new: Changed, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("src_id")?;
    let held: Option<String> =
        sqlx::query_scalar("SELECT metadata::text FROM oe_geo_hub_terrain_source WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let held = held.ok_or(UNKNOWN)?;
    if new.is_default == Some(true) {
        clear_default(&mut change).await?;
    }
    // Every field that was sent is written, changed or not.
    let mut update = Update::new("oe_geo_hub_terrain_source");
    if let Some(provider) = new.provider {
        update.put("provider", provider, "");
    }
    if let Some(endpoint) = new.endpoint {
        update.put("endpoint", endpoint, "");
    }
    if new.clear_token {
        update.put("ion_token", None::<String>, "");
    }
    if let Some(default) = new.is_default {
        update.put("is_default", default, "");
    }
    let mut written = Value::Null;
    if let Some(incoming) = new.metadata {
        let Ok(Value::Object(mut merged)) = serde_json::from_str(&held) else {
            return Err(Stop::Forward("stored metadata that is no object"));
        };
        merged.extend(incoming);
        written = Value::Object(merged);
        update.put("metadata", dumps(&written), "::text::json");
    }
    update.run(id, change.db()).await?;
    let source = shown(id, &mut change).await?;
    let reply = Reply::json(&source)?.ordered_as(&written)?;
    done(change, reply)
}

async fn delete(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let removed = sqlx::query("DELETE FROM oe_geo_hub_terrain_source WHERE id = $1")
        .bind(ctx.id("src_id")?)
        .execute(change.db())
        .await?;
    if removed.rows_affected() == 0 {
        return Err(UNKNOWN);
    }
    done(change, Reply::empty())
}

async fn purge(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let days = ask::whole(&ctx, "older_than_days", 0, 3650)?.unwrap_or(30);
    let removed = sqlx::query(
        "DELETE FROM oe_geo_hub_geocode_cache WHERE cached_at < clock_timestamp() - make_interval(days => $1)",
    )
    .bind(i32::try_from(days).map_err(|_| NULL)?)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({"deleted": removed.rows_affected(), "older_than_days": days}))?;
    done(change, reply)
}
