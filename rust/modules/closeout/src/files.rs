//! The archive of a package that has been built. A dossier stays in Python: its download is logged as a delivery.

use http::{StatusCode, header};
use oe_core::{Ctx, Download, Principal, Refusal, Rule, Stop, files, projects, stored::failed};

pub(crate) async fn package(ctx: Ctx, user: Principal) -> Result<Download, Stop> {
    let row: Option<(String, Option<String>)> =
        sqlx::query_as("SELECT project_id, package_key FROM oe_closeout_package WHERE id = $1")
            .bind(ctx.id("package_id")?)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let (project, key) = row.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let key = key.filter(|key| !key.is_empty()).ok_or_else(|| {
        Refusal::new(StatusCode::CONFLICT, "Closeout package has not been built yet - run Build first")
    })?;
    let path = files::storage(&ctx)?.blob(&key)?;
    let name = files::disposition(&format!("closeout_{project}.zip"), false);
    Download::blob(path, "application/zip").header(header::CONTENT_DISPOSITION, &name)
}
