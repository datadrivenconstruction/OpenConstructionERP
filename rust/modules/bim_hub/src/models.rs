//! The model list and one model, with what the storage holds for each: sizes, the original upload
//! and whether there is geometry to draw.

use std::{
    collections::HashSet,
    path::{Path, PathBuf},
};

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask, files, stored::failed};
use serde::Serialize;

use crate::{may_open, write};

const UNSEEN: Stop = Stop::Forward("a stored file that Python reads");
const MISSING: Stop = Stop::Forward("Python words this refusal");
const GEOMETRY: [&str; 3] = [".glb", ".dae", ".gltf"];
const MEGABYTE: f64 = 1_048_576.0;

/// The blobs of one model over every data root, by the path below the folder of the model.
struct Blobs(Vec<(String, u64)>);

/// `data_dir` first, so that its copy of a key wins, then the roots of earlier releases.
fn roots(ctx: &Ctx) -> Result<Vec<PathBuf>, Stop> {
    let storage = files::storage(ctx)?;
    if storage.backend != "local" {
        return Err(Stop::Forward("files that are not on this machine"));
    }
    Ok(std::iter::once(&storage.data_dir).chain(&storage.roots).map(PathBuf::from).collect())
}

fn walk(folder: &Path, below: &str, seen: &mut HashSet<String>, out: &mut Vec<(String, u64)>) -> Result<(), Stop> {
    for entry in std::fs::read_dir(folder).map_err(|_| UNSEEN)? {
        let entry = entry.map_err(|_| UNSEEN)?;
        let name = entry.file_name().into_string().map_err(|_| UNSEEN)?;
        let kind = entry.file_type().map_err(|_| UNSEEN)?;
        let key = if below.is_empty() { name } else { format!("{below}/{name}") };
        if kind.is_symlink() {
            return Err(Stop::Forward("a link in a stored path"));
        }
        if kind.is_dir() {
            walk(&entry.path(), &key, seen, out)?;
        } else if kind.is_file() && seen.insert(key.clone()) {
            out.push((key, entry.metadata().map_err(|_| UNSEEN)?.len()));
        }
    }
    Ok(())
}

impl Blobs {
    fn of(roots: &[PathBuf], project: &str, model: &str) -> Result<Self, Stop> {
        let mut seen = HashSet::new();
        let mut out = Vec::new();
        for root in roots {
            let folder = root.join("bim").join(project).join(model);
            if folder.is_dir() {
                walk(&folder, "", &mut seen, &mut out)?;
            }
        }
        Ok(Self(out))
    }
}

fn base(key: &str) -> String {
    key.rsplit('/').next().unwrap_or(key).to_lowercase()
}

/// `round(bytes / (1024 * 1024), 3)`.
fn megabytes(bytes: u64) -> Result<f64, Stop> {
    #[allow(clippy::cast_precision_loss)]
    let value = bytes as f64 / MEGABYTE;
    format!("{value:.3}").parse().map_err(|_| UNSEEN)
}

fn has_geometry_name(name: &str) -> bool {
    name.strip_prefix("geometry").is_some_and(|ext| GEOMETRY.contains(&ext))
}

#[derive(Serialize)]
struct Models {
    items: Vec<write::Model>,
    total: i64,
    offset: i64,
    limit: i64,
    total_artifact_size_mb: f64,
    total_original_size_mb: f64,
    storage_root_label: &'static str,
}

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(50);
    may_open(&ctx, &user, project).await?;
    let roots = roots(&ctx)?;
    let mut db = ctx.pool.acquire().await?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_bim_model WHERE project_id = $1")
        .bind(project)
        .fetch_one(&mut *db)
        .await
        .map_err(failed)?;
    let ids: Vec<String> = sqlx::query_scalar(
        "SELECT id::text FROM oe_bim_model WHERE project_id = $1 ORDER BY created_at DESC OFFSET $2 LIMIT $3",
    )
    .bind(project)
    .bind(offset)
    .bind(limit)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let mut items = Vec::new();
    let (mut artifacts, mut originals) = (0, 0);
    for id in ids {
        let mut model = write::model(&mut db, &id).await?;
        let blobs = Blobs::of(&roots, project, &id)?;
        let (mut size, mut original, mut geometry) = (0, None, false);
        for (key, bytes) in &blobs.0 {
            let lower = key.to_lowercase();
            if lower.starts_with("original.") {
                *original.get_or_insert(0) += bytes;
            } else {
                size += bytes;
                geometry |= has_geometry_name(&lower);
            }
        }
        model.conversion_artifact_size_mb = Some(megabytes(size)?);
        model.has_original = Some(original.is_some());
        model.has_geometry = model.canonical_file_path.as_deref().is_some_and(|path| !path.is_empty()) || geometry;
        model.read_error_code();
        artifacts += size;
        originals += original.unwrap_or(0);
        items.push(model);
    }
    Reply::json(&Models {
        items,
        total,
        offset,
        limit,
        total_artifact_size_mb: megabytes(artifacts)?,
        total_original_size_mb: megabytes(originals)?,
        storage_root_label: "data/bim/",
    })
}

pub(crate) async fn get(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("model_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id::text FROM oe_bim_model WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let project = project.ok_or(MISSING)?;
    may_open(&ctx, &user, &project).await?;
    let blobs = Blobs::of(&roots(&ctx)?, &project, id)?;
    let mut db = ctx.pool.acquire().await?;
    let mut model = write::model(&mut db, id).await?;
    let size = blobs.0.iter().filter(|(key, _)| !base(key).starts_with("original.")).map(|(_, bytes)| bytes).sum();
    model.conversion_artifact_size_mb = Some(megabytes(size)?);
    let ext = model.model_format.as_deref().unwrap_or_default().trim_start_matches('.');
    if !ext.is_empty() {
        if ext.contains(['/', '\\']) {
            return Err(UNSEEN);
        }
        let upload = format!("original.{ext}");
        model.has_original = Some(blobs.0.iter().any(|(key, _)| *key == upload));
    }
    model.has_geometry = model.canonical_file_path.as_deref().is_some_and(|path| !path.is_empty())
        || blobs.0.iter().any(|(key, _)| has_geometry_name(&base(key)));
    model.read_error_code();
    Reply::json(&model)
}
