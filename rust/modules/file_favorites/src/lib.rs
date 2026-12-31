//! Starring and unstarring a file.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    ask,
    body::{flag, id, one_of, stripped},
    moment, new_id, projects,
    stored::{Id, failed},
};
use serde::Serialize;

/// `FavoriteKindLiteral`.
const KINDS: [&str; 8] = ["document", "photo", "sheet", "bim_model", "dwg_drawing", "takeoff", "report", "markup"];
const SILENT: (History, Events) = (History::Silent("stars have no history"), Events::Silent("and publish no event"));

#[must_use]
pub fn module() -> Module {
    let toggle = Access::NoProject {
        permission: Some("file_favorites.toggle"),
        reason: "the handler checks the project it is sent",
    };
    let path = "/api/v1/file-favorites/";
    Module::new("file_favorites").write_body("star_file", Method::POST, path, toggle, State::On, star).write(
        "unstar_file",
        Method::DELETE,
        path,
        toggle,
        State::On,
        unstar,
    )
}

struct Star {
    project: String,
    kind: String,
    file: String,
    pinned: bool,
}

impl Input for Star {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            kind: fields.get("file_kind", one_of(&KINDS))?.required()?,
            file: fields.get("file_id", stripped(1, 64))?.required()?,
            pinned: fields.get("pinned", flag)?.or(false)?,
        })
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct Favorite {
    id: Id,
    user_id: Id,
    project_id: Id,
    file_kind: String,
    file_id: String,
    pinned: bool,
    created_at: String,
    updated_at: String,
}

macro_rules! favorite {
    ($head:literal, $tail:literal) => {
        concat!(
            $head,
            " id, user_id, project_id, file_kind, file_id, pinned, ",
            moment!("created_at"),
            " AS created_at, ",
            moment!("updated_at"),
            " AS updated_at ",
            $tail
        )
    };
}

async fn star(ctx: Ctx, user: Principal, new: Star, mut change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &new.project, &user, Rule::Shared).await?;
    // The key of the table decides which of two requests at once is the first.
    let added: Option<Favorite> = sqlx::query_as(favorite!(
        "INSERT INTO oe_file_favorite (id, created_at, updated_at, user_id, project_id, file_kind, file_id, pinned) \
         SELECT $1, now, now, $2, $3, $4, $5, $6 FROM clock_timestamp() now \
         ON CONFLICT (user_id, file_kind, file_id) DO NOTHING RETURNING",
        ""
    ))
    .bind(new_id())
    .bind(&user.id)
    .bind(&new.project)
    .bind(&new.kind)
    .bind(&new.file)
    .bind(new.pinned)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    if let Some(favorite) = added {
        let reply = Reply::json(&favorite)?.created();
        return Ok(change.done(reply, SILENT.0, SILENT.1));
    }
    // A star of the same file under another project makes Python fail.
    let mut favorite: Favorite = sqlx::query_as(favorite!(
        "SELECT",
        "FROM oe_file_favorite WHERE user_id = $1 AND project_id = $2 AND file_kind = $3 AND file_id = $4 FOR UPDATE"
    ))
    .bind(&user.id)
    .bind(&new.project)
    .bind(&new.kind)
    .bind(&new.file)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?
    .ok_or(Stop::Forward("a star under another project"))?;
    let mut update = Update::new("oe_file_favorite");
    update.set("pinned", &favorite.pinned, new.pinned);
    favorite.pinned = new.pinned;
    if let Some(at) = update.run(&favorite.id.0, change.db()).await? {
        favorite.updated_at = at;
    }
    let reply = Reply::json(&favorite)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

async fn unstar(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    let kind = ask::required(ask::text(&ctx, "file_kind", 1, 32)?)?;
    let file = ask::required(ask::text(&ctx, "file_id", 1, 64)?)?;
    if !KINDS.contains(&kind) {
        return Err(Stop::Forward("a kind of file Python refuses by name"));
    }
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    sqlx::query(
        "DELETE FROM oe_file_favorite WHERE user_id = $1 AND project_id = $2 AND file_kind = $3 AND file_id = $4",
    )
    .bind(&user.id)
    .bind(project)
    .bind(kind)
    .bind(file)
    .execute(change.db())
    .await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}
