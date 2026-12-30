//! The answers of Python's schemas and the columns they come from.

use oe_core::stored::{Id, Record, Stored};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ScanDatasetRead {
    pub id: Id,
    pub project_id: Id,
    pub tenant_id: Id,
    pub source_type: String,
    pub original_format: String,
    pub accuracy_tier: String,
    pub registration_status: String,
    pub crs_epsg: Option<i32>,
    pub crs_confidence: Option<String>,
    pub point_count: i64,
    pub bbox_json: Stored<Record>,
    pub bbox_min_lat: Option<String>,
    pub bbox_min_lon: Option<String>,
    pub bbox_max_lat: Option<String>,
    pub bbox_max_lon: Option<String>,
    pub upload_key: String,
    pub copc_uri: Option<String>,
    pub tileset_uri: Option<String>,
    pub dtm_uri: Option<String>,
    pub classification_stats: Stored<Record>,
    pub scan_metadata: Stored<Record>,
    pub status: String,
    pub generation_job_id: Option<Id>,
    pub retention_policy: String,
    pub created_by: Option<Id>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ScanDatasetRead`], from `oe_pointcloud_scan_dataset t`.
macro_rules! scan_dataset_read {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.tenant_id, ",
            "t.source_type, ",
            "t.original_format, ",
            "t.accuracy_tier, ",
            "t.registration_status, ",
            "t.crs_epsg, ",
            "t.crs_confidence::text AS crs_confidence, ",
            "t.point_count::bigint AS point_count, ",
            "t.bbox_json::text AS bbox_json, ",
            "t.bbox_min_lat::text AS bbox_min_lat, ",
            "t.bbox_min_lon::text AS bbox_min_lon, ",
            "t.bbox_max_lat::text AS bbox_max_lat, ",
            "t.bbox_max_lon::text AS bbox_max_lon, ",
            "t.upload_key, ",
            "t.copc_uri, ",
            "t.tileset_uri, ",
            "t.dtm_uri, ",
            "t.classification_stats::text AS classification_stats, ",
            "t.scan_metadata::text AS scan_metadata, ",
            "t.status, ",
            "t.generation_job_id, ",
            "t.retention_policy, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use scan_dataset_read;
